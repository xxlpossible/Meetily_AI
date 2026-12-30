"""向量层：硅基流动 Embedding 工具 + ChromaDB 管理工具类。

统一集合：
    - meeting_segments  会议转录/纪要字段（见 services/meeting_indexing_service.py）
    - kb_chunks         知识库文件父子块（见 services/kb_indexing_service.py）
集合常量定义在 rag/collections.py。
"""

from pathlib import Path
from typing import Any

import chromadb
import requests
from loguru import logger

from settings import settings

# 默认持久化路径：backend/chroma_db/（与本文件所在 rag/ 目录同级）
_DEFAULT_PERSIST_DIR = Path(__file__).resolve().parent.parent / "chroma_db"


# 硅基流动嵌入模型工具类
class SiliconFlowEmbeddingTool:
    def __init__(self):
        embeddings = settings.get_embeddings_config()
        self.api_key = embeddings.get('api_key', None)
        self.model_name = embeddings.get('model', "BAAI/bge-large-zh-v1.5")
        self.url = embeddings.get('base_url', "https://api.siliconflow.cn/v1/embeddings")

    def get_embeddings(self, texts: list[str]) -> list[list[float]]:
        """调用 API 将一组文本转换为向量"""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model_name,
            "input": texts
        }

        try:
            response = requests.post(self.url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            # 提取向量并保持顺序
            return [item['embedding'] for item in data['data']]
        except Exception as e:
            logger.error(f"调用 SiliconFlowEmbedding 获取 Embedding 失败: {e}")
            raise


# ==========================================
# ChromaDB 管理工具类
# ==========================================
class ChromaDBManager:
    def __init__(
            self,
            embedding_tool: SiliconFlowEmbeddingTool | None = None,
            persist_path: str | None = None,
    ):
        """
        初始化 ChromaDB
        :param embedding_tool: 硅基流动工具类实例；为空时首次使用 Embedding 再惰性构造
        :param persist_path: 数据库持久化存储路径，默认 backend/chroma_db/
        """
        if persist_path is None:
            persist_path = str(_DEFAULT_PERSIST_DIR)
        self._embedding_tool = embedding_tool
        # 确保持久化目录存在
        Path(persist_path).mkdir(parents=True, exist_ok=True)
        # 初始化持久化客户端（数据会存到硬盘）
        self.client = chromadb.PersistentClient(path=persist_path)

    @property
    def embedding_tool(self) -> SiliconFlowEmbeddingTool:
        if self._embedding_tool is None:
            self._embedding_tool = SiliconFlowEmbeddingTool()
        return self._embedding_tool

    # ------------------------------------------------------------------ #
    # 集合管理
    # ------------------------------------------------------------------ #
    def get_or_create_collection(self, name: str):
        """获取或创建集合"""
        return self.client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": "cosine"}
        )

    def _get_existing_collection(self, name: str):
        """获取已存在的集合；不存在返回 None。"""
        try:
            return self.client.get_collection(name)
        except Exception:
            return None

    def delete_collection(self, name: str) -> bool:
        """删除集合"""
        try:
            self.client.delete_collection(name)
            logger.info(f"集合已删除: {name}")
            return True
        except Exception as e:
            logger.error(f"删除集合失败: {e}")
            return False

    # ------------------------------------------------------------------ #
    # 写入
    # ------------------------------------------------------------------ #
    def add_documents(
            self,
            collection_name: str,
            documents: list[str],
            metadatas: list[dict] | None = None,
            ids: list[str] | None = None
    ):
        """
        存储文档及其向量
        """
        if not documents:
            return
        if ids is None:
            import uuid
            ids = [str(uuid.uuid4()) for _ in documents]

        # 1. 先通过硅基流动工具类获取向量
        embeddings = self.embedding_tool.get_embeddings(documents)

        collection = self.get_or_create_collection(collection_name)

        # 2. 将文档、向量、元数据一并存入 ChromaDB
        collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas
        )
        logger.info(f"成功往向量库中存入 {len(documents)} 条文档")

    def upsert_documents(
            self,
            collection_name: str,
            documents: list[str],
            metadatas: list[dict] | None = None,
            ids: list[str] | None = None,
    ):
        """Idempotently embed and store a batch of documents."""
        if not documents:
            return
        if ids is None:
            raise ValueError("upsert_documents requires stable ids")
        embeddings = self.embedding_tool.get_embeddings(documents)
        collection = self.get_or_create_collection(collection_name)
        collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas,
        )
        logger.info(f"成功向量 upsert {len(documents)} 条文档")

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def query(
            self,
            collection_name: str,
            query_text: str | None = None,
            query_embeddings: list[float] | list[list[float]] | None = None,
            n_results: int = 5,
            where: dict | None = None,
    ) -> dict[str, list]:
        """
        向量查询（扁平化返回首条查询的结果）。

        :param collection_name: 集合名称
        :param query_text: 查询文本（与 query_embeddings 二选一）
        :param query_embeddings: 查询向量，单个向量或向量列表（取第 0 条）
        :param n_results: 返回条数
        :param where: Chroma where 过滤条件（支持 $and/$or/$in）
        :return: {"ids": [...], "documents": [...], "metadatas": [...], "distances": [...]}
                 集合不存在或过滤后无结果时返回空列表
        """
        if query_embeddings is None:
            if query_text is None:
                raise ValueError("query requires query_text or query_embeddings")
            query_embedding = self.embedding_tool.get_embeddings([query_text])[0]
        else:
            if query_embeddings and isinstance(query_embeddings[0], (list, tuple)):
                query_embedding = list(query_embeddings[0])
            else:
                query_embedding = list(query_embeddings)  # type: ignore[arg-type]

        collection = self._get_existing_collection(collection_name)
        if collection is None:
            logger.info(f"集合 {collection_name} 不存在，返回空查询结果")
            return {"ids": [], "documents": [], "metadatas": [], "distances": []}

        query_params: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": max(1, int(n_results)),
            "include": ["documents", "metadatas", "distances"],
        }
        if where is not None:
            query_params["where"] = where

        try:
            results = collection.query(**query_params)
        except Exception as e:
            logger.warning(f"向量查询失败 (collection={collection_name}): {e}")
            return {"ids": [], "documents": [], "metadatas": [], "distances": []}

        return {
            "ids": (results.get("ids") or [[]])[0] or [],
            "documents": (results.get("documents") or [[]])[0] or [],
            "metadatas": (results.get("metadatas") or [[]])[0] or [],
            "distances": (results.get("distances") or [[]])[0] or [],
        }

    def search(
        self,
        collection_name: str,
        query_text: str,
        n_results: int = 5,
        where: dict | None = None
    ) -> dict[str, Any]:
        """
        向量查询（保留 Chroma 原始二维返回结构）。

        Args:
            collection_name: 集合名称
            query_text: 查询文本
            n_results: 返回结果数量
            where: 可选， metadata 过滤条件（ChromaDB where 语法）
        """
        query_embedding = self.embedding_tool.get_embeddings([query_text])[0]
        collection = self.get_or_create_collection(collection_name)
        query_params: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": n_results,
            "include": ["documents", "metadatas", "distances"]
        }
        if where is not None:
            query_params["where"] = where
        return collection.query(**query_params)

    def get_by_ids(self, collection_name: str, ids: list[str]) -> dict[str, list]:
        """按 id 批量取文档（集合不存在 / ids 为空时返回空结果）。"""
        empty = {"ids": [], "documents": [], "metadatas": []}
        ids = [str(i) for i in (ids or []) if i]
        if not ids:
            return empty
        collection = self._get_existing_collection(collection_name)
        if collection is None:
            return empty
        try:
            results = collection.get(ids=ids, include=["documents", "metadatas"])
        except Exception as e:
            logger.warning(f"按 id 查询失败 (collection={collection_name}): {e}")
            return empty
        return {
            "ids": results.get("ids") or [],
            "documents": results.get("documents") or [],
            "metadatas": results.get("metadatas") or [],
        }

    def get_where(self, collection_name: str, where: dict) -> dict[str, list]:
        """按 metadata 过滤取文档（不依赖向量，集合不存在时返回空结果）。"""
        empty = {"ids": [], "documents": [], "metadatas": []}
        collection = self._get_existing_collection(collection_name)
        if collection is None:
            return empty
        try:
            results = collection.get(where=where, include=["documents", "metadatas"])
        except Exception as e:
            logger.warning(f"按 where 查询失败 (collection={collection_name}): {e}")
            return empty
        return {
            "ids": results.get("ids") or [],
            "documents": results.get("documents") or [],
            "metadatas": results.get("metadatas") or [],
        }

    # ------------------------------------------------------------------ #
    # 删除
    # ------------------------------------------------------------------ #
    def delete_by_ids(self, collection_name: str, ids: list[str]) -> int:
        """按 id 批量删除；集合不存在或 ids 为空时直接返回 0。"""
        ids = [str(i) for i in (ids or []) if i]
        if not ids:
            return 0
        collection = self._get_existing_collection(collection_name)
        if collection is None:
            return 0
        collection.delete(ids=ids)
        logger.info(f"已从集合 {collection_name} 删除 {len(ids)} 条向量")
        return len(ids)

    def delete_where(self, collection_name: str, where: dict) -> int:
        """按 metadata 条件删除；集合不存在时跳过并返回 0。"""
        collection = self._get_existing_collection(collection_name)
        if collection is None:
            logger.info(f"集合 {collection_name} 不存在，跳过删除")
            return 0
        # 先统计命中数量（Chroma delete 不返回条数）
        count = 0
        try:
            matched = collection.get(where=where, include=[])
            count = len(matched.get("ids") or [])
            collection.delete(where=where)
        except Exception as e:
            logger.warning(f"按 where 删除失败 (collection={collection_name}): {e}")
            return 0
        logger.info(f"已从集合 {collection_name} 删除 {count} 条向量，where={where}")
        return count


db_manager = ChromaDBManager()
