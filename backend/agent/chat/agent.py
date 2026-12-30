"""ChatAgent —— RAG 对话 Agent。

新工作流：
    START → router → parallel[meeting_retrieval, (knowledge_retrieval 按 knowledge_ids 非空)]
    → context_builder → llm_call → END

- 意图路由：百炼 decision-model /systemone（agent/chat/nodes/router.py）
- 检索：统一集合 meeting_segments（按意图选 doc_type）+ kb_chunks（small-to-big）
- 历史对话：MySQL ChatMessageDao.get_recent_turns（不再有内存字典 / Chroma 跨会话记忆）
- 模型：settings.get_llm_config()；enable_thinking 按请求开关（默认关闭）
"""

from langchain_core.messages import AIMessage, AIMessageChunk
from langgraph.graph import END, START, StateGraph
from loguru import logger

from agent.base import BaseAgent
from agent.chat.nodes.context_builder import _context_builder_node
from agent.chat.nodes.knowledge_retrieval import _knowledge_retrieval_node
from agent.chat.nodes.llm_generate import _make_llm_generate_node
from agent.chat.nodes.meeting_retrieval import _meeting_retrieval_node
from agent.chat.nodes.router import _make_router_node
from agent.chat.state import ChatState
from rag.retrieval import retrieval_service


def _initial_state(
    *,
    question: str,
    session_id: str,
    user_id: int,
    scope: str,
    meeting_id: str | None,
    meeting_ids: list[str] | None,
    knowledge_ids: list[str] | None,
    enable_thinking: bool,
    template: str | None,
    participant_names: list[str] | None,
    recent_transcript: list[dict] | None,
    minutes_text: str | None,
    recent_history: list[dict] | None,
    turn_index: int,
) -> dict:
    """归一化初始状态：按 scope 推导检索范围（单会议场景 meeting_ids=[meeting_id]）。"""
    scope = scope or "global"
    meeting_ids = [m for m in (meeting_ids or []) if m]
    if meeting_id and meeting_id not in meeting_ids:
        meeting_ids = [meeting_id] + meeting_ids
    if scope in ("meeting_live", "meeting_minutes") and meeting_id:
        meeting_ids = [meeting_id]
    knowledge_ids = [k for k in (knowledge_ids or []) if k]

    base: dict = {
        "messages": [],
        "question": question,
        "session_id": session_id,
        "user_id": user_id,
        "turn_index": turn_index,
        "scope": scope,
        "meeting_id": meeting_id,
        "enable_thinking": bool(enable_thinking),
        "template": template,
        "meeting_ids": meeting_ids,
        "knowledge_ids": knowledge_ids,
        "participant_names": list(participant_names or []),
        "recent_transcript": list(recent_transcript or []),
        "minutes_text": minutes_text or "",
        "recent_history": recent_history,
        "router_result": None,
        "query_type": "细节性",
        "meeting_sources": [],
        "kb_sources": [],
        "sources": [],
        "context_blocks": [],
        "context_messages": [],
        "system_prompt": "",
        "fallback_level": 0,
        "user_notice": "",
    }
    return base


def _load_recent_history_for_agent(session_id: str, turn_index: int, turns: int = 10) -> list[dict[str, str]]:
    """读取当前提问之前的历史对话（排除本次已落库的 user 消息）。"""
    if not session_id:
        return []
    try:
        from core.database.models.chatmessage import ChatMessageDao

        rows = ChatMessageDao.get_recent_turns(session_id, turns=turns)
    except Exception as e:
        logger.warning(f"[ChatAgent] 读取会话历史失败 session={session_id}: {e}")
        return []
    filtered: list[dict[str, str]] = []
    for row in rows or []:
        turn = getattr(row, "turn_index", None)
        if turn is not None and int(turn) >= int(turn_index):
            continue
        role = getattr(row, "role", None)
        content = getattr(row, "content", None)
        if role in ("user", "assistant") and content:
            filtered.append({"role": role, "content": str(content)})
    return filtered


class ChatAgent(BaseAgent):
    def __init__(self, retrieval=None, router_participants_provider=None, llm_model=None):
        """
        :param retrieval: 检索服务（默认 rag.retrieval.retrieval_service），可注入 fake
        :param router_participants_provider: 可选 async callable(state) -> list[str]，注入参会者姓名
        :param llm_model: 固定 LLM 实例（测试注入用）；为 None 时按 enable_thinking 惰性初始化
        """
        self._retrieval = retrieval or retrieval_service
        self._router_participants_provider = router_participants_provider
        self._llm_model = llm_model
        self._agent = None

    def _build_graph(self) -> StateGraph:
        builder = StateGraph(ChatState)

        async def _meeting_retrieval_wrapper(state: ChatState) -> dict:
            return await _meeting_retrieval_node(state, self._retrieval)

        async def _knowledge_retrieval_wrapper(state: ChatState) -> dict:
            return await _knowledge_retrieval_node(state, self._retrieval)

        builder.add_node(
            "router",
            _make_router_node(self._router_participants_provider),
        )
        builder.add_node("meeting_retrieval", _meeting_retrieval_wrapper)
        builder.add_node("knowledge_retrieval", _knowledge_retrieval_wrapper)
        builder.add_node("context_builder", _context_builder_node)
        builder.add_node("llm_call", _make_llm_generate_node(self._llm_model))

        builder.add_edge(START, "router")

        def _route_from_router(state: ChatState) -> list[str]:
            # 知识库按 knowledge_ids 是否非空决定（不再需要 need_kb）
            targets: list[str] = ["meeting_retrieval"]
            if state.get("knowledge_ids"):
                targets.append("knowledge_retrieval")
            return targets

        builder.add_conditional_edges("router", _route_from_router)

        builder.add_edge("meeting_retrieval", "context_builder")
        builder.add_edge("knowledge_retrieval", "context_builder")

        builder.add_edge("context_builder", "llm_call")
        builder.add_edge("llm_call", END)

        return builder.compile()

    async def get_agent(self):
        if self._agent is None:
            self._agent = self._build_graph()
        return self._agent

    async def stream_run(
        self,
        question: str,
        session_id: str,
        user_id: int = 0,
        scope: str = "global",
        meeting_id: str | None = None,
        meeting_ids: list[str] | None = None,
        knowledge_ids: list[str] | None = None,
        enable_thinking: bool = False,
        template: str | None = None,
        participant_names: list[str] | None = None,
        recent_transcript: list[dict] | None = None,
        minutes_text: str | None = None,
        recent_history: list[dict] | None = None,
        turn_index: int = 0,
        on_complete=None,
    ):
        """流式执行对话工作流，逐 token 产出大模型回答。

        :param on_complete: 可选回调 on_complete(state_values: dict)，在流结束后收到最终状态
                            （含 sources/router_result 等）；chat_service 据此在 done 事件携带 sources
        """
        agent = await self.get_agent()
        # 未显式传入历史时读库（排除当前提问 turn_index），router 与 context_builder 共用
        if recent_history is None:
            try:
                recent_history = _load_recent_history_for_agent(session_id, turn_index)
            except Exception as e:
                logger.warning(f"[ChatAgent] 预读历史失败: {e}")
                recent_history = []
        initial_state = _initial_state(
            question=question,
            session_id=session_id,
            user_id=user_id,
            scope=scope,
            meeting_id=meeting_id,
            meeting_ids=meeting_ids,
            knowledge_ids=knowledge_ids,
            enable_thinking=enable_thinking,
            template=template,
            participant_names=participant_names,
            recent_transcript=recent_transcript,
            minutes_text=minutes_text,
            recent_history=recent_history,
            turn_index=turn_index,
        )
        final_state: dict = {}
        streamed_chunks = False
        try:
            async for mode, payload in agent.astream(initial_state, stream_mode=["messages", "values"]):
                if mode == "values":
                    if isinstance(payload, dict):
                        final_state = payload
                    continue
                if mode != "messages":
                    continue
                chunk, metadata = payload
                node = metadata.get("langgraph_node") if isinstance(metadata, dict) else None
                if node != "llm_call":
                    continue
                if isinstance(chunk, AIMessageChunk):
                    streamed_chunks = True
                elif not isinstance(chunk, AIMessage):
                    continue
                elif streamed_chunks:
                    # 已通过 chunk 流式输出过，跳过 llm_call 结束时的聚合 AIMessage，避免重复
                    continue
                content = getattr(chunk, "content", None)
                if isinstance(content, str):
                    text = content
                elif isinstance(content, list):
                    text = "".join(
                        c.get("text", "") if isinstance(c, dict) else str(c)
                        for c in content
                    )
                else:
                    text = ""
                if text:
                    yield text
        except Exception as e:
            logger.error(f"[ChatAgent] Graph 流式对话执行错误：{str(e)}", exc_info=True)
            raise
        finally:
            logger.info("[ChatAgent] Agent 流式工作流执行结束")
        if on_complete is not None:
            try:
                on_complete(final_state)
            except Exception as e:
                logger.warning(f"[ChatAgent] on_complete 回调失败: {e}")


# 全局单例
chat_agent = ChatAgent()
