"""会议 / 知识库统一检索服务。

检索路径（一次查询统一集合，不再按会议/知识库拆集合）：
1. 会议：`meeting_segments` 集合，按意图选 doc_type：
   - summary / topic / action → ["minutes_field", "turn_block"]
   - detail                   → ["turn_block", "sentence"]
   - multi / 其它             → 全部 ["minutes_field", "turn_block", "sentence"]
   where = {"$and": [{"meeting_id": {"$in": meeting_ids}}, {"doc_type": {"$in": doc_types}}]}
2. 知识库：`kb_chunks` 集合，where = {"$and": [{"knowledge_id": {"$in": knowledge_ids}},
   {"chunk_type": "child"}]}；命中 child 后 upsert 父块文本（get_by_ids 批量取 parent）。
3. 合并去重（按 id）→ bge-reranker-v2-m3 重排 → 会议 top 8 + 知识 top 5。

输出结构化结果列表：
    [{source_type: "meeting_segment" | "kb_chunk", id, text, score,
      meeting_id?, segment_id?, speaker_name?, start_ms?, end_ms?, doc_type?,
      block_index?, segment_start?, segment_end?, minutes_id?, template?, field_path?,
      knowledge_id?, file_id?, heading_path?, parent_id?, chunk_index?}]

所有同步 Chroma/HTTP 调用经 asyncio.to_thread 包装；同时提供 sync 入口 retrieve_sync。
检索器只依赖注入的 db_manager / rerank，便于单测替换为 fakes。
"""

import asyncio
from typing import Any

from loguru import logger

from rag.collections import (
    ALL_DOC_TYPES,
    CHUNK_TYPE_CHILD,
    DOC_TYPE_MINUTES_FIELD,
    DOC_TYPE_SENTENCE,
    DOC_TYPE_TURN_BLOCK,
    KB_CHUNKS_COLLECTION,
    MEETING_SEGMENTS_COLLECTION,
)

# 每个查询文本在统一集合内取的候选数
PER_QUERY_TOP_K = 16
# 重排后最终输出的条数上限
MEETING_TOP_K = 8
KB_TOP_K = 5

# 意图 → 会议集合 doc_type 过滤映射
INTENT_DOC_TYPES: dict[str, list[str]] = {
    "summary": [DOC_TYPE_MINUTES_FIELD, DOC_TYPE_TURN_BLOCK],
    "topic": [DOC_TYPE_MINUTES_FIELD, DOC_TYPE_TURN_BLOCK],
    "action": [DOC_TYPE_MINUTES_FIELD, DOC_TYPE_TURN_BLOCK],
    "detail": [DOC_TYPE_TURN_BLOCK, DOC_TYPE_SENTENCE],
    "multi": list(ALL_DOC_TYPES),
}


def doc_types_for_intent(intent: str | None) -> list[str]:
    """按意图选择会议集合的 doc_type 过滤列表；未知意图按 multi（全部类型）处理。"""
    return INTENT_DOC_TYPES.get((intent or "").strip(), INTENT_DOC_TYPES["multi"])


def build_meeting_where(
    meeting_ids: list[str],
    doc_types: list[str],
    minutes_id: str | None = None,
) -> dict | None:
    """构造会议集合 where；无可检索条件返回 None。Chroma 的 $and 至少需要两个子条件。

    minutes_id 非空时：minutes_field 只取该纪要版本，其余 doc_type 不受影响：
    {"$and": [{"meeting_id": {"$in": ...}}, {"$or": [{"doc_type": {"$in": 非纪要类型}},
                                                      {"$and": [{"doc_type": "minutes_field"},
                                                                {"minutes_id": minutes_id}]}]}]}
    """
    conditions: list[dict] = []
    if meeting_ids:
        conditions.append({"meeting_id": {"$in": list(meeting_ids)}})
    if doc_types and minutes_id and DOC_TYPE_MINUTES_FIELD in doc_types:
        others = [d for d in doc_types if d != DOC_TYPE_MINUTES_FIELD]
        or_conditions: list[dict] = [
            {"$and": [{"doc_type": DOC_TYPE_MINUTES_FIELD}, {"minutes_id": minutes_id}]}
        ]
        if others:
            or_conditions.append({"doc_type": {"$in": list(others)}})
        conditions.append({"$or": or_conditions})
    elif doc_types:
        conditions.append({"doc_type": {"$in": list(doc_types)}})
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


def build_kb_where(knowledge_ids: list[str]) -> dict | None:
    """构造知识库集合 where（只查 child 块）；无知识库返回 None。"""
    if not knowledge_ids:
        return None
    return {
        "$and": [
            {"knowledge_id": {"$in": list(knowledge_ids)}},
            {"chunk_type": CHUNK_TYPE_CHILD},
        ]
    }


class RetrievalService:
    """统一检索服务（会议检索 + 知识库检索 + 重排）。"""

    def __init__(
        self,
        db_manager=None,
        reranker=None,
        *,
        per_query_top_k: int = PER_QUERY_TOP_K,
        meeting_top_k: int = MEETING_TOP_K,
        kb_top_k: int = KB_TOP_K,
    ):
        if db_manager is None:
            from rag.embedding import db_manager as _db_manager
            db_manager = _db_manager
        if reranker is None:
            from rag.rerank import rerank as _rerank
            reranker = _rerank
        self._db = db_manager
        self._rerank = reranker
        self.per_query_top_k = per_query_top_k
        self.meeting_top_k = meeting_top_k
        self.kb_top_k = kb_top_k

    # ------------------------------------------------------------------ #
    # 公开入口
    # ------------------------------------------------------------------ #
    async def retrieve(
        self,
        query_texts: list[str],
        meeting_ids: list[str] | None = None,
        knowledge_ids: list[str] | None = None,
        intent: str = "multi",
        recent_segments: list[dict] | None = None,
    ) -> list[dict[str, Any]]:
        """异步检索入口。recent_segments 保留参数位（由调用方直接注入上下文，不做向量检索）。"""
        _ = recent_segments
        queries = [q.strip() for q in (query_texts or []) if q and q.strip()]
        if not queries:
            return []
        meeting_ids = [m for m in (meeting_ids or []) if m]
        knowledge_ids = [k for k in (knowledge_ids or []) if k]

        meeting_task = asyncio.create_task(self._retrieve_meetings(queries, meeting_ids, intent))
        kb_task = asyncio.create_task(self._retrieve_kb(queries, knowledge_ids))
        meeting_hits, kb_hits = await asyncio.gather(meeting_task, kb_task)

        logger.info(
            f"[RetrievalService] intent={intent}, queries={len(queries)}, "
            f"meetings={len(meeting_ids)}, kbs={len(knowledge_ids)}, "
            f"meeting_hits={len(meeting_hits)}, kb_hits={len(kb_hits)}"
        )
        return meeting_hits + kb_hits

    def retrieve_sync(
        self,
        query_texts: list[str],
        meeting_ids: list[str] | None = None,
        knowledge_ids: list[str] | None = None,
        intent: str = "multi",
        recent_segments: list[dict] | None = None,
    ) -> list[dict[str, Any]]:
        """同步检索入口（供非 async 调用方使用）。"""
        return asyncio.run(self.retrieve(
            query_texts=query_texts,
            meeting_ids=meeting_ids,
            knowledge_ids=knowledge_ids,
            intent=intent,
            recent_segments=recent_segments,
        ))

    # ------------------------------------------------------------------ #
    # 会议检索
    # ------------------------------------------------------------------ #
    async def _retrieve_meetings(
        self,
        queries: list[str],
        meeting_ids: list[str],
        intent: str,
        doc_types: list[str] | None = None,
        minutes_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if not meeting_ids:
            return []
        if doc_types is None:
            doc_types = doc_types_for_intent(intent)
        where = build_meeting_where(meeting_ids, doc_types, minutes_id=minutes_id)

        tasks = [
            self._query_meeting_once(q, where) for q in queries
        ]
        batches = await asyncio.gather(*tasks, return_exceptions=True)

        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for batch in batches:
            if isinstance(batch, Exception):
                logger.warning(f"[RetrievalService] 会议检索失败: {batch}")
                continue
            for item in batch:
                if item["id"] in seen:
                    continue
                seen.add(item["id"])
                candidates.append(item)

        return await self._rerank_pool(queries[0], candidates, self.meeting_top_k)

    async def _query_meeting_once(self, query_text: str, where: dict | None) -> list[dict[str, Any]]:
        result = await asyncio.to_thread(
            self._db.query,
            MEETING_SEGMENTS_COLLECTION,
            query_text=query_text,
            n_results=self.per_query_top_k,
            where=where,
        )
        return self._to_meeting_items(result)

    @staticmethod
    def _to_meeting_items(result: dict[str, list]) -> list[dict[str, Any]]:
        ids = result.get("ids") or []
        documents = result.get("documents") or []
        metadatas = result.get("metadatas") or []
        distances = result.get("distances") or []
        items: list[dict[str, Any]] = []
        for i, doc_id in enumerate(ids):
            text = documents[i] if i < len(documents) else ""
            meta = metadatas[i] if i < len(metadatas) and metadatas[i] else {}
            if not doc_id or not text:
                continue
            item: dict[str, Any] = {
                "source_type": "meeting_segment",
                "id": str(doc_id),
                "text": str(text),
                "score": 0.0,
            }
            if i < len(distances) and distances[i] is not None:
                item["distance"] = float(distances[i])
            for key in (
                "doc_type", "meeting_id", "segment_id", "speaker_name",
                "start_ms", "end_ms", "block_index", "segment_start", "segment_end",
                "minutes_id", "template", "version", "field_path",
            ):
                if key in meta and meta[key] is not None:
                    item[key] = meta[key]
            items.append(item)
        return items

    # ------------------------------------------------------------------ #
    # 知识库检索（small-to-big）
    # ------------------------------------------------------------------ #
    async def _retrieve_kb(
        self, queries: list[str], knowledge_ids: list[str]
    ) -> list[dict[str, Any]]:
        if not knowledge_ids:
            return []
        where = build_kb_where(knowledge_ids)

        batches = await asyncio.gather(
            *[self._query_kb_once(q, where) for q in queries],
            return_exceptions=True,
        )

        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for batch in batches:
            if isinstance(batch, Exception):
                logger.warning(f"[RetrievalService] 知识库检索失败: {batch}")
                continue
            for item in batch:
                if item["id"] in seen:
                    continue
                seen.add(item["id"])
                candidates.append(item)

        if not candidates:
            return []

        # small-to-big：用 parent_id 批量取父块文本回填，并按 parent_id 去重
        # （同一父块的多个 child 命中时合并为一条，避免 top5 重复同一父块文本）
        candidates = await self._expand_parents(candidates)
        deduped: list[dict[str, Any]] = []
        seen_parents: set[str] = set()
        for item in candidates:
            parent_id = str(item.get("parent_id") or "")
            if parent_id:
                if parent_id in seen_parents:
                    continue
                seen_parents.add(parent_id)
            deduped.append(item)
        return await self._rerank_pool(queries[0], deduped, self.kb_top_k)

    async def _query_kb_once(self, query_text: str, where: dict | None) -> list[dict[str, Any]]:
        result = await asyncio.to_thread(
            self._db.query,
            KB_CHUNKS_COLLECTION,
            query_text=query_text,
            n_results=self.per_query_top_k,
            where=where,
        )
        ids = result.get("ids") or []
        documents = result.get("documents") or []
        metadatas = result.get("metadatas") or []
        distances = result.get("distances") or []
        items: list[dict[str, Any]] = []
        for i, doc_id in enumerate(ids):
            text = documents[i] if i < len(documents) else ""
            meta = metadatas[i] if i < len(metadatas) and metadatas[i] else {}
            if not doc_id or not text:
                continue
            item: dict[str, Any] = {
                "source_type": "kb_chunk",
                "id": str(doc_id),
                "text": str(text),
                "score": 0.0,
            }
            if i < len(distances) and distances[i] is not None:
                item["distance"] = float(distances[i])
            for key in ("knowledge_id", "file_id", "heading_path", "parent_id", "chunk_index"):
                if key in meta and meta[key] is not None:
                    item[key] = meta[key]
            items.append(item)
        return items

    async def _expand_parents(self, children: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """命中 child 后批量取 parent 文本；父块缺失时保留 child 文本。"""
        parent_ids = list({c["parent_id"] for c in children if c.get("parent_id")})
        if not parent_ids:
            return children
        try:
            parent_result = await asyncio.to_thread(
                self._db.get_by_ids, KB_CHUNKS_COLLECTION, parent_ids
            )
        except Exception as e:
            logger.warning(f"[RetrievalService] 父块回填失败: {e}")
            return children

        parent_texts: dict[str, str] = {}
        for pid, doc in zip(parent_result.get("ids") or [], parent_result.get("documents") or []):
            if pid and doc:
                parent_texts[str(pid)] = str(doc)

        for child in children:
            pid = child.get("parent_id")
            if pid and str(pid) in parent_texts:
                child["child_text"] = child["text"]
                child["text"] = parent_texts[str(pid)]
        return children

    # ------------------------------------------------------------------ #
    # 重排
    # ------------------------------------------------------------------ #
    async def _rerank_pool(
        self, question: str, candidates: list[dict[str, Any]], top_k: int
    ) -> list[dict[str, Any]]:
        if not candidates:
            return []
        top_k = max(0, min(top_k, len(candidates)))
        if top_k == 0:
            return []
        texts = [c["text"] for c in candidates]
        try:
            pairs = await self._rerank.rerank_indexed(question, texts, top_k)
        except Exception as e:
            logger.warning(f"[RetrievalService] rerank 失败，回退原顺序: {e}")
            pairs = [(i, 0.0) for i in range(top_k)]

        results: list[dict[str, Any]] = []
        used: set[int] = set()
        for idx, score in pairs:
            if idx in used or not (0 <= idx < len(candidates)):
                continue
            used.add(idx)
            item = dict(candidates[idx])
            item["score"] = float(score)
            results.append(item)
        return results


# 全局单例（惰性依赖 db_manager/rerank，import 时不触网）
retrieval_service = RetrievalService()


# ---------------------------------------------------------------------------
# 节点便捷包装（agent 节点使用）
# ---------------------------------------------------------------------------
async def retrieve_meetings(
    query_texts: list[str],
    meeting_ids: list[str],
    intent: str,
    recent_segments: list[dict] | None = None,
    doc_types: list[str] | None = None,
    minutes_id: str | None = None,
) -> list[dict[str, Any]]:
    """只检索会议集合，返回结构化结果列表。"""
    service = retrieval_service
    queries = [q.strip() for q in (query_texts or []) if q and q.strip()]
    if not queries or not meeting_ids:
        return []
    return await service._retrieve_meetings(
        queries, list(meeting_ids), intent, doc_types=doc_types, minutes_id=minutes_id
    )


async def retrieve_knowledge(
    query_texts: list[str],
    knowledge_ids: list[str],
) -> list[dict[str, Any]]:
    """只检索知识库集合（small-to-big），返回结构化结果列表。"""
    service = retrieval_service
    queries = [q.strip() for q in (query_texts or []) if q and q.strip()]
    if not queries or not knowledge_ids:
        return []
    return await service._retrieve_kb(queries, list(knowledge_ids))
