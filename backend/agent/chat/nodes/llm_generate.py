"""ChatAgent - LLM 生成节点。

- 模型：settings.get_llm_config() 初始化的 ChatOpenAI（统一对话/纪要模型）
- 思考开关：enable_thinking=True 时 ChatOpenAI(extra_body={"enable_thinking": True})；
  默认关闭（不传 extra_body，按模型默认非思考模式），非 deepseek 模型可能忽略该参数
- 输入：context_builder 产出的 system_prompt + context_messages（历史多轮 + 资料 System + 当前问题）
- 输出：{"messages": [AIMessage]}；流式 token 由 graph 的 stream_mode="messages" 提取（仅 llm_call 节点）
"""

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from loguru import logger

from settings import settings


def create_chat_model(enable_thinking: bool = False) -> ChatOpenAI:
    """按统一 LLM 配置创建对话模型；enable_thinking 控制思考模式开关（默认关闭）。"""
    cfg = settings.get_llm_config()
    kwargs: dict = {
        "model": cfg.get("model") or "deepseek-v4.1-flash-1214",
        "api_key": cfg.get("api_key"),
        "base_url": cfg.get("base_url"),
    }
    if enable_thinking:
        # 子集/思考模型（如 deepseek）：开启思考；非思考模型可能忽略该参数
        kwargs["extra_body"] = {"enable_thinking": True}
    return ChatOpenAI(**kwargs)


class _ModelCache:
    """按 enable_thinking 缓存模型实例（thinking=False/True 各一个，避免每次请求重建）。"""

    def __init__(self):
        self._models: dict[bool, object] = {}

    def get(self, enable_thinking: bool):
        key = bool(enable_thinking)
        if key not in self._models:
            self._models[key] = create_chat_model(key)
        return self._models[key]

    def set(self, model, enable_thinking: bool = False) -> None:
        """测试注入用：直接指定模型实例。"""
        self._models[bool(enable_thinking)] = model


model_cache = _ModelCache()


def build_llm_messages(state: dict) -> list:
    """取 context_builder 组装好的消息；缺失时按上下文块兜底拼装。"""
    messages = state.get("context_messages") or []
    if messages:
        return list(messages)

    system_prompt = state.get("system_prompt") or ""
    blocks = state.get("context_blocks") or []
    question = state.get("question", "") or ""
    built: list = []
    if system_prompt:
        built.append(SystemMessage(content=system_prompt))
    if blocks:
        context_text = "\n\n".join(
            f"【{b.get('title', '')}】\n{b.get('text', '')}" for b in blocks if b.get("text")
        )
        built.append(SystemMessage(content="以下是与本次提问相关的资料，请结合它们作答：\n\n" + context_text))
    built.append(HumanMessage(content=f"用户问题：{question}"))
    return built


def _make_llm_generate_node(model=None):
    """创建 LLM 生成节点。

    :param model: 固定模型实例（测试注入用）；为 None 时按 state["enable_thinking"] 从 model_cache 取
    """

    async def _llm_call(state: dict) -> dict:
        session_id = state.get("session_id", "")
        user_id = state.get("user_id", 0)
        enable_thinking = bool(state.get("enable_thinking", False))
        fallback_level = state.get("fallback_level", 0)

        llm_messages = build_llm_messages(state)
        chat_model = model if model is not None else model_cache.get(enable_thinking)

        logger.info(
            f"[llm_call] session_id={session_id}, user_id={user_id}, "
            f"enable_thinking={enable_thinking}, messages={len(llm_messages)}, "
            f"fallback_level={fallback_level}"
        )

        llm_message = await chat_model.ainvoke(llm_messages)
        logger.info("[llm_call] 大模型调用完成")
        return {"messages": [llm_message]}

    return _llm_call
