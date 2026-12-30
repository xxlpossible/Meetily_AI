"""知识库文件向量索引服务（统一集合 kb_chunks，small-to-big 父子块）。

集合布局（Chroma）：
    collection: kb_chunks
    - 子块 doc id: kb:{knowledge_id}:file:{file_id}:c{i}
      meta: {knowledge_id, file_id, chunk_type="child", parent_id, heading_path,
             chunk_index, type(ktype), page?}
    - 父块 doc id: kb:{knowledge_id}:file:{file_id}:p{j}
      meta: {knowledge_id, file_id, chunk_type="parent", parent_id=自身id,
             heading_path, chunk_index(父块序号), type, page?}
    父块同样做 embedding（容错/兜底），但检索只查 child；命中 child 后用
    db_manager.get_by_ids 取 parent 文本回填上下文。

doc id 约定：
    child: kb:{knowledge_id}:file:{file_id}:c{i}   i 为全文递增的子块序号（0 起）
    parent: kb:{knowledge_id}:file:{file_id}:p{j}  j 为全文递增的父块序号（0 起）
    parent_id 存父块 doc id（"kb:{kid}:file:{fid}:p{j}"）。
"""

import json

from loguru import logger

from rag.collections import CHUNK_TYPE_CHILD, CHUNK_TYPE_PARENT, KB_CHUNKS_COLLECTION
from rag.splitter import ParentChunk, Splitter


def _flatten_metadata(value: dict) -> dict:
    """Chroma metadata 仅接受标量，None/嵌套结构做序列化。"""
    flat: dict = {}
    for key, item in value.items():
        if item is None:
            continue
        if isinstance(item, (str, int, float, bool)):
            flat[key] = item
        else:
            flat[key] = json.dumps(item, ensure_ascii=False)
    return flat


class KbIndexingService:
    """知识库文件索引：结构感知分块 + small-to-big 父子块入库。

    可注入 vector_store（默认 rag.embedding.db_manager）与 splitter（默认 Splitter）便于单测。
    """

    def __init__(self, vector_store=None, splitter=None):
        if vector_store is None:
            from rag.embedding import db_manager
            vector_store = db_manager
        self._vectors = vector_store
        self._splitter = splitter or Splitter

    # ------------------------------------------------------------------ #
    # 写入
    # ------------------------------------------------------------------ #
    def index_file(self, knowledge_id: str, file_id: str, docs: list, ktype: int = 0) -> dict:
        """把一个知识库文件解析出的 docs 结构感知分块并写入 kb_chunks。

        :param knowledge_id: 知识库 ID
        :param file_id: 知识库文件 ID
        :param docs: langchain Document 列表（page_content 为 Markdown/纯文本）
        :param ktype: 知识类型（0文本 1语音 2图片），写入 metadata.type
        :return: {"status": "complete", "file_id": ..., "chunks_counts": 子块数,
                  "parent_count": 父块数}
        """
        parents: list[ParentChunk] = self._splitter.split_markdown_structure(docs)

        prefix = f"kb:{knowledge_id}:file:{file_id}"
        documents: list[str] = []
        metadatas: list[dict] = []
        ids: list[str] = []

        child_counter = 0
        parent_counter = 0
        for parent in parents:
            parent_id = f"{prefix}:p{parent_counter}"
            documents.append(parent.text)
            metadatas.append(_flatten_metadata({
                "knowledge_id": knowledge_id,
                "file_id": file_id,
                "chunk_type": CHUNK_TYPE_PARENT,
                "parent_id": parent_id,
                "heading_path": parent.heading_path,
                "chunk_index": parent_counter,
                "type": int(ktype),
                "page": parent.page,
            }))
            ids.append(parent_id)
            parent_counter += 1

            for child in parent.children:
                child_id = f"{prefix}:c{child_counter}"
                documents.append(self._render_child_text(child.text, child.heading_path))
                metadatas.append(_flatten_metadata({
                    "knowledge_id": knowledge_id,
                    "file_id": file_id,
                    "chunk_type": CHUNK_TYPE_CHILD,
                    "parent_id": parent_id,
                    "heading_path": child.heading_path,
                    "chunk_index": child_counter,
                    "type": int(ktype),
                    "page": child.page,
                }))
                ids.append(child_id)
                child_counter += 1

        if documents:
            self._vectors.upsert_documents(
                collection_name=KB_CHUNKS_COLLECTION,
                documents=documents,
                metadatas=metadatas,
                ids=ids,
            )
        logger.info(
            f"[KbIndexingService] 索引完成 knowledge_id={knowledge_id} file_id={file_id} "
            f"父块={parent_counter} 子块={child_counter}"
        )
        return {
            "status": "complete",
            "knowledge_id": knowledge_id,
            "file_id": file_id,
            "chunks_counts": child_counter,
            "parent_count": parent_counter,
            "document_count": len(documents),
        }

    @staticmethod
    def _render_child_text(text: str, heading_path: str) -> str:
        """子块文本补上 heading_path 前缀，提升 embedding 语义定位。"""
        text = (text or "").strip()
        if not text:
            return text
        if heading_path and not text.startswith(heading_path):
            return f"{heading_path}\n{text}"
        return text

    # ------------------------------------------------------------------ #
    # 删除 / 查询
    # ------------------------------------------------------------------ #
    def delete_file(self, knowledge_id: str, file_id: str) -> int:
        """删除某文件在 kb_chunks 中的全部块（父+子），返回删除条数。"""
        where = {"$and": [{"knowledge_id": knowledge_id}, {"file_id": file_id}]}
        return self._vectors.delete_where(KB_CHUNKS_COLLECTION, where)

    def delete_knowledge(self, knowledge_id: str) -> int:
        """删除整个知识库在 kb_chunks 中的全部块，返回删除条数。"""
        return self._vectors.delete_where(KB_CHUNKS_COLLECTION, {"knowledge_id": knowledge_id})

    def get_file_chunks(self, knowledge_id: str, file_id: str) -> list[str]:
        """按 knowledge_id + file_id 取该文件全部块文本（供前端查看分块）。"""
        where = {"$and": [{"knowledge_id": knowledge_id}, {"file_id": file_id}]}
        result = self._vectors.get_where(KB_CHUNKS_COLLECTION, where)
        return [d for d in (result.get("documents") or []) if d]
