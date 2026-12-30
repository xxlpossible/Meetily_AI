"""ChatAgent - 会议检索节点（统一集合 meeting_segments，按意图选择 doc_type）。"""

from loguru import logger

from agent.chat.nodes.router import sanitize_queries
from rag.collections import DOC_TYPE_MINUTES_FIELD, DOC_TYPE_SENTENCE, DOC_TYPE_TURN_BLOCK
from rag.retrieval import doc_types_for_intent, retrieval_service

# 这些意图在带 template（纪要场景）时优先纪要字段
_MINUTES_FIRST_INTENTS = {"summary", "action", "topic"}


def meeting_doc_types(
    intent: str | None,
    template: str | None = None,
    *,
    scope: str | None = None,
    has_minutes: bool = True,
) -> list[str]:
    """按意图 + 模板 + 场景返回 doc_type 过滤列表。

    - summary/action/topic → 纪要存在时 ["minutes_field", "turn_block"]；
      纪要尚未生成（会中/纪要生成前）或 template 为空时回退包含 sentence：
      ["turn_block", "sentence"]，避免会中检索恒为空
    - detail               → ["turn_block", "sentence"]
    - multi / 其它         → 全部三种
    带 template 且纪要存在时，把 minutes_field 放到首位（侧重纪要字段）。
    """
    doc_types = list(doc_types_for_intent(intent))
    minutes_available = bool(template) and has_minutes and (
        scope is None or scope in ("meeting_live", "meeting_minutes")
    )
    if intent in _MINUTES_FIRST_INTENTS and not minutes_available:
        # 会中 minutes_field 尚未生成（或纪要已失败）：回退到转录句 + 窗口块
        return [d for d in doc_types if d != DOC_TYPE_MINUTES_FIELD] + [
            d for d in (DOC_TYPE_TURN_BLOCK, DOC_TYPE_SENTENCE) if d not in doc_types
        ] or list(doc_types)
    if minutes_available and intent in _MINUTES_FIRST_INTENTS:
        others = [d for d in doc_types if d != DOC_TYPE_MINUTES_FIELD]
        doc_types = [DOC_TYPE_MINUTES_FIELD] + others
    return doc_types


def _latest_minutes_id(meeting_ids: list[str]) -> str | None:
    """单会议场景取当前最新纪要 ID（仅当最新纪要 complete 时返回），否则 None。"""
    if len(meeting_ids) != 1:
        return None
    try:
        from core.database.models.minutes import Minutes, MinutesDao

        latest = MinutesDao.get_latest(meeting_ids[0])
    except Exception:  # noqa: BLE001 —— 读不到纪要时按"无纪要"处理
        return None
    if latest is None or getattr(latest, "status", None) != "complete":
        return None
    return getattr(latest, "id", None)


async def _meeting_retrieval_node(state: dict, retrieval=None) -> dict:
    """会议检索节点。

    - 会议范围取 state["meeting_ids"]（三 scope 均已归一）
    - 查询 = 问题原文 + jieba 关键词 + 说话人前缀查询
    - doc_type 由 Router intent 映射；仅当最新纪要 complete 时含 minutes_field，
      并只检索该纪要版本（避免旧版本 minutes_field 召回）
    """
    service = retrieval or retrieval_service
    question = state.get("question", "") or ""
    meeting_ids = [m for m in (state.get("meeting_ids") or []) if m]
    router_result = state.get("router_result") or {}
    intent = router_result.get("intent") or "multi"
    template = state.get("template")
    scope = state.get("scope")
    session_id = state.get("session_id", "")

    if not meeting_ids:
        logger.info(f"[meeting_retrieval] session={session_id}, 无会议 ID")
        return {"meeting_sources": []}

    queries = sanitize_queries(question, router_result)
    if not queries:
        return {"meeting_sources": []}

    latest_minutes_id = _latest_minutes_id(meeting_ids)
    doc_types = meeting_doc_types(
        intent, template, scope=scope, has_minutes=latest_minutes_id is not None
    )
    sources: list[dict] = []
    try:
        sources = await service._retrieve_meetings(
            queries,
            meeting_ids,
            intent,
            doc_types=doc_types,
            minutes_id=latest_minutes_id if DOC_TYPE_MINUTES_FIELD in doc_types else None,
        )
    except Exception as e:
        logger.error(f"[meeting_retrieval] 检索失败: {e}")
        sources = []

    logger.info(
        f"[meeting_retrieval] session={session_id}, intent={intent}, template={template}, "
        f"doc_types={doc_types}, minutes_id={latest_minutes_id}, queries={len(queries)}, "
        f"meetings={len(meeting_ids)}, results={len(sources)}"
    )
    return {"meeting_sources": sources}
