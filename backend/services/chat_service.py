"""对话服务编排 —— ChatAgent 调用 + 消息持久化 + 流式输出（三 scope）。"""

from loguru import logger

from core.database.models.chat_session import ChatScope
from core.database.models.chatmessage import ChatMessage, ChatMessageDao

# 会中实时问答注入的最近转录句数
LIVE_RECENT_SEGMENTS = 20

VALID_SCOPES = {s.value for s in ChatScope}


def next_turn_index(session_id: str) -> int:
    """基于 MySQL 的 turn_index 分配（不再使用内存计数器）。"""
    try:
        max_idx = ChatMessageDao.get_max_turn_index(session_id)
    except Exception as e:
        logger.warning(f"[chat_service] 获取 turn_index 失败 session={session_id}: {e}")
        max_idx = None
    return 0 if max_idx is None else int(max_idx) + 1


def persist_chat_message(
    session_id: str,
    user_id: int,
    role: str,
    content: str,
    turn_index: int,
    sources: list[dict] | None = None,
) -> None:
    """单条聊天消息写入 MySQL（ChatMessage.sources 存引用来源，不再双写 Chroma）。"""
    try:
        ChatMessageDao.add(ChatMessage(
            session_id=session_id,
            user_id=user_id,
            role=role,
            content=content,
            turn_index=turn_index,
            sources=sources,
        ))
    except Exception as e:
        logger.error(f"MySQL 写入聊天记录失败(session={session_id}), 错误原因: {e}")
        return
    # 会话活跃时间随消息更新（会话列表按 update_time 倒序）
    try:
        from core.database.models.chat_session import ChatSessionDao

        ChatSessionDao.touch(session_id)
    except Exception as e:
        logger.warning(f"更新会话活跃时间失败(session={session_id}): {e}")


def _load_recent_transcript(meeting_id: str | None, limit: int = LIVE_RECENT_SEGMENTS) -> list[dict]:
    """会中场景：读取最近 N 句转录并转成 dict（供 context_builder 直接拼）。"""
    if not meeting_id:
        return []
    try:
        from core.database.models.transcript_segment import TranscriptSegmentDao

        rows = TranscriptSegmentDao.get_recent(meeting_id, limit)
    except Exception as e:
        logger.warning(f"[chat_service] 读取最近转录失败 meeting={meeting_id}: {e}")
        return []
    return [
        {
            "sequence": getattr(seg, "sequence", None),
            "speaker_name": getattr(seg, "speaker_name", None) or getattr(seg, "speaker_id", None),
            "text": getattr(seg, "text", None) or "",
            "start_ms": getattr(seg, "start_ms", None),
            "end_ms": getattr(seg, "end_ms", None),
        }
        for seg in rows or []
    ]


def _load_meeting_meta(meeting_id: str | None) -> tuple[str | None, list[str]]:
    """读取会议模板与参会者用户名列表（供 template 侧重 / speaker 提取）。"""
    if not meeting_id:
        return None, []
    template = None
    names: list[str] = []
    try:
        from core.database.models.meeting import MeetingDao

        meeting = MeetingDao.get_by_id(m_id=meeting_id)
        if meeting is not None:
            template = getattr(meeting, "template", None)
            user_ids = list(getattr(meeting, "user_ids", None) or [])
            if user_ids:
                from core.database.models.user import UserDao

                for uid in user_ids:
                    user = UserDao.get_by_id(uid)
                    username = getattr(user, "username", None) if user else None
                    if username and username not in names:
                        names.append(username)
    except Exception as e:
        logger.warning(f"[chat_service] 读取会议信息失败 meeting={meeting_id}: {e}")
    return template, names


async def stream_chat_messages(
    question: str,
    session_id: str,
    user_id: int = 0,
    scope: str = "global",
    meeting_id: str | None = None,
    meeting_ids: list[str] | None = None,
    knowledge_ids: list[str] | None = None,
    enable_thinking: bool = False,
    existing_user_turn_index: int | None = None,
):
    """
    产出消息协议（SSE 与 NDJSON 共用）：
        - {"status": "start",     "question": "...", "session_id": "..."}   开始生成
        - {"status": "streaming", "text": "token 片段"}                      逐 token 推送
        - {"status": "done",      "text": "完整回答", "sources": [...]}      生成完成（附引用来源）
        - {"status": "error",     "message": "错误信息", "partial": "..."}   异常

    existing_user_turn_index 非空表示该提问此前已落库（前端重试），复用其 turn_index 不再重复写。
    """
    from agent.chat.agent import chat_agent

    scope = scope or ChatScope.GLOBAL.value
    meeting_ids = [m for m in (meeting_ids or []) if m]
    if meeting_id and meeting_id not in meeting_ids:
        meeting_ids = [meeting_id] + meeting_ids
    knowledge_ids = [k for k in (knowledge_ids or []) if k]

    # === 0. 用户输入落库（MySQL 权威）；重试时复用已落库的 turn_index ===
    if existing_user_turn_index is not None:
        user_turn_index = int(existing_user_turn_index)
    else:
        user_turn_index = next_turn_index(session_id)
        persist_chat_message(
            session_id=session_id,
            user_id=user_id,
            role="user",
            content=question,
            turn_index=user_turn_index,
        )

    # === 1. 通知前端开始流式回答 ===
    yield {"status": "start", "question": question, "session_id": session_id}

    # === 2. 场景上下文预注入 ===
    recent_transcript: list[dict] = []
    template: str | None = None
    participant_names: list[str] = []
    if scope in (ChatScope.MEETING_LIVE.value, ChatScope.MEETING_MINUTES.value) and meeting_id:
        template, participant_names = _load_meeting_meta(meeting_id)
        if scope == ChatScope.MEETING_LIVE.value:
            recent_transcript = _load_recent_transcript(meeting_id, LIVE_RECENT_SEGMENTS)

    # === 3. LangGraph 工作流（router → 检索 → context_builder → llm_call） ===
    full_answer_parts: list[str] = []
    captured: dict = {}

    def _on_complete(final_state: dict) -> None:
        captured.update(final_state or {})

    try:
        async for chunk in chat_agent.stream_run(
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
            minutes_text=None,  # context_builder 按 scope 直接读库
            recent_history=None,  # context_builder 直接读库最近 10 轮
            turn_index=user_turn_index,
            on_complete=_on_complete,
        ):
            full_answer_parts.append(chunk)
            yield {"status": "streaming", "text": chunk}

        full_answer = "".join(full_answer_parts)
        sources = list(captured.get("sources") or [])

        # === 4. 助手回答落库（含 sources） ===
        assistant_turn_index = next_turn_index(session_id)
        persist_chat_message(
            session_id=session_id,
            user_id=user_id,
            role="assistant",
            content=full_answer,
            turn_index=assistant_turn_index,
            sources=sources,
        )

        yield {
            "status": "done",
            "text": full_answer,
            "sources": sources,
        }
    except Exception as e:
        logger.error(f"[stream_chat_messages] 流式生成回答失败：{e}")
        yield {
            "status": "error",
            "message": f"模型回答生成失败: {e}",
            "partial": "".join(full_answer_parts),
        }
