"""ChatAgent - 知识库检索节点（统一集合 kb_chunks，small-to-big：查 child 回填 parent）。"""

from loguru import logger

from agent.chat.nodes.router import sanitize_queries
from rag.retrieval import retrieval_service


async def _knowledge_retrieval_node(state: dict, retrieval=None) -> dict:
    """知识库检索节点：knowledge_ids 为空时直接跳过（不再需要 need_kb 标志）。"""
    service = retrieval or retrieval_service
    question = state.get("question", "") or ""
    knowledge_ids = [k for k in (state.get("knowledge_ids") or []) if k]
    router_result = state.get("router_result") or {}
    session_id = state.get("session_id", "")

    if not knowledge_ids:
        logger.info(f"[knowledge_retrieval] session={session_id}, 无知识库 ID，跳过")
        return {"kb_sources": []}

    queries = sanitize_queries(question, router_result)
    if not queries:
        return {"kb_sources": []}

    sources: list[dict] = []
    try:
        sources = await service._retrieve_kb(queries, knowledge_ids)
    except Exception as e:
        logger.error(f"[knowledge_retrieval] 检索失败: {e}")
        sources = []

    logger.info(
        f"[knowledge_retrieval] session={session_id}, queries={len(queries)}, "
        f"kbs={len(knowledge_ids)}, results={len(sources)}"
    )
    return {"kb_sources": sources}
