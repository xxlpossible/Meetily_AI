"""ChatAgent State 定义。"""

import operator
from typing import Annotated, Any

from typing_extensions import TypedDict


class ChatState(TypedDict, total=False):
    """对话工作流状态。

    三 scope（global / meeting_live / meeting_minutes）共用同一张图：
    - scope=meeting_live     会中：最近 20 句转录原文 + 较早内容的向量检索（meeting_ids=[meeting_id]）+ 可选知识库
    - scope=meeting_minutes  会后：纪要全文注入（MinutesDao.get_latest）+ 转录检索 + 可选知识库
    - scope=global           全局：多会议（≤5）+ 多知识库（≤5）向量检索，无全文注入
    """

    # —— 基础输入 ——
    messages: Annotated[list, operator.add]
    question: str
    session_id: str
    user_id: int
    turn_index: int

    # —— 场景与范围 ——
    scope: str                     # global | meeting_live | meeting_minutes
    meeting_id: str | None         # 单会议场景绑定的会议ID
    enable_thinking: bool          # 思考模式开关（默认关闭）
    template: str | None           # 当前会议纪要模板（供检索 doc_types 侧重）
    meeting_ids: list[str]         # 参与检索的会议ID列表（≤5）
    knowledge_ids: list[str]       # 参与检索的知识库ID列表（≤5）
    participant_names: list[str]   # 会议参会者/说话人姓名（用于 speaker 提取）

    # —— 调用方预注入的上下文原料 ——
    recent_transcript: list[dict[str, Any]]   # 最近 N 句转录 [{speaker_name, text, start_ms}]
    minutes_text: str                          # 纪要全文（紧凑中文文本）
    recent_history: list[dict[str, str]]       # 最近 10 轮聊天历史 [{role, content}]

    # —— Router 输出 ——
    router_result: dict | None
    query_type: str                # 兼容字段（意图 → 中文类型）

    # —— 检索节点输出 ——
    meeting_sources: list[dict[str, Any]]
    kb_sources: list[dict[str, Any]]
    sources: list[dict[str, Any]]

    # —— 上下文组装 / 降级 ——
    context_blocks: list[dict[str, Any]]       # [{title, text}]
    context_messages: list                  # 给 LLM 的多轮消息（历史 + 检索资料 + 问题）
    system_prompt: str
    fallback_level: int
    user_notice: str
