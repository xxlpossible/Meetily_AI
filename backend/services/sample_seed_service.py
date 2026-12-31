"""新用户示例数据服务。

注册成功后为新用户复制一份示例会议与默认知识库：
    - 示例会议：基于已完成转录与纪要生成的「示例：与余华的对话」（含转录句、
      三份纪要版本，以及 meeting_segments 中的向量索引）
    - 默认知识库「默认知识库」：包含该示例音频文件记录，以及预构建的 kb_chunks
      父子块与向量索引（音频转录文本）

数据来自 backend/resources/sample_meeting_seed.json.gz（由
scripts/build_sample_seed.py 生成），复制时替换全部 ID，不依赖在线 ASR / LLM /
Embedding 调用；任一环节失败只记录日志，不阻断用户注册。
"""
import base64
import gzip
import json
import uuid
from functools import lru_cache
from pathlib import Path

import numpy as np
from loguru import logger

from core.database.models.knowledge import Knowledge, KnowledgeDao
from core.database.models.knowledge_file import KnowledgeFile, KnowledgeFileDao
from core.database.models.meeting import Meeting, MeetingDao, MeetingStatus
from core.database.models.minutes import Minutes, MinutesDao, MinutesStatus
from core.database.models.transcript_segment import TranscriptSegment, TranscriptSegmentDao
from core.database.models.transcription import Delete, Status, Transcription, TranscriptionDao
from rag.collections import (
    DOC_TYPE_MINUTES_FIELD,
    KB_CHUNKS_COLLECTION,
    MEETING_SEGMENTS_COLLECTION,
)
from rag.embedding import db_manager
from services.meeting_number import generate_meeting_number

SEED_PATH = Path(__file__).resolve().parent.parent / "resources" / "sample_meeting_seed.json.gz"


@lru_cache(maxsize=1)
def _load_seed() -> dict:
    with gzip.open(SEED_PATH, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def _decode_embedding(encoded: str) -> list[float]:
    raw = np.frombuffer(base64.b64decode(encoded), dtype="<f4")
    return raw.astype(np.float64).tolist()


def _replace_meeting_id(value: str, old_meeting_id: str, new_meeting_id: str) -> str:
    return value.replace(old_meeting_id, new_meeting_id)


def _copy_meeting_vectors(
    seed: dict,
    meeting_id: str,
    minutes_id_map: dict[str, str],
    fallback_minutes_id: str,
) -> int:
    """复制示例会议的向量到 meeting_segments（替换会议/纪要 ID）。"""
    source_meeting_id = seed["meeting"]["source_meeting_id"]
    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []
    embeddings: list[list[float]] = []
    for vector in seed.get("meeting_vectors") or []:
        meta = dict(vector.get("metadata") or {})
        doc_type = meta.get("doc_type")
        new_id = _replace_meeting_id(vector["id"], source_meeting_id, meeting_id)
        meta["meeting_id"] = meeting_id
        if doc_type == DOC_TYPE_MINUTES_FIELD:
            old_minutes_id = meta.get("minutes_id")
            new_minutes_id = minutes_id_map.get(old_minutes_id, fallback_minutes_id)
            meta["minutes_id"] = new_minutes_id
            if old_minutes_id:
                new_id = new_id.replace(old_minutes_id, new_minutes_id)
        ids.append(new_id)
        documents.append(vector["document"])
        metadatas.append(meta)
        embeddings.append(_decode_embedding(vector["embedding"]))

    if ids:
        collection = db_manager.get_or_create_collection(MEETING_SEGMENTS_COLLECTION)
        collection.upsert(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
    return len(ids)


def _copy_kb_vectors(seed: dict, knowledge_id: str, file_id: str) -> int:
    """复制示例知识库向量到 kb_chunks（替换知识库/文件 ID 与父子块 ID）。"""
    template = seed["kb_template"]
    old_knowledge_id = template["knowledge_id"]
    old_file_id = template["file_id"]
    old_prefix = f"kb:{old_knowledge_id}:file:{old_file_id}"
    new_prefix = f"kb:{knowledge_id}:file:{file_id}"

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []
    embeddings: list[list[float]] = []
    for vector in seed.get("kb_vectors") or []:
        meta = dict(vector.get("metadata") or {})
        meta["knowledge_id"] = knowledge_id
        meta["file_id"] = file_id
        if meta.get("parent_id"):
            meta["parent_id"] = str(meta["parent_id"]).replace(old_prefix, new_prefix)
        ids.append(str(vector["id"]).replace(old_prefix, new_prefix))
        documents.append(vector["document"])
        metadatas.append(meta)
        embeddings.append(_decode_embedding(vector["embedding"]))

    if ids:
        collection = db_manager.get_or_create_collection(KB_CHUNKS_COLLECTION)
        collection.upsert(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
    return len(ids)


def seed_sample_data_for_user(user_id: int) -> dict:
    """为指定用户创建示例会议与默认知识库，返回新建的会议/知识库 ID。"""
    seed = _load_seed()
    meeting_id = uuid.uuid4().hex
    task_id = uuid.uuid4().hex

    meeting_number = generate_meeting_number()
    if not meeting_number:
        raise RuntimeError("会议号生成失败")

    # 1. 示例会议 + 转录记录
    transcription = seed["transcription"]
    TranscriptionDao.add(Transcription(
        id=task_id,
        task_name=transcription.get("task_name"),
        user_ids=[user_id],
        status=int(transcription.get("status") or Status.COMPLETE.value),
        provider_task_id=uuid.uuid4().hex,
        is_delete=Delete.NOT.value,
        note=transcription.get("note"),
        file_url=transcription.get("file_url"),
    ))
    MeetingDao.add(Meeting(
        id=meeting_id,
        meeting_name=seed["meeting"].get("name") or "示例会议",
        meeting_number=meeting_number,
        host_user_id=user_id,
        user_ids=[user_id],
        status=MeetingStatus.FINISH.value,
        task_id=task_id,
        template=seed["meeting"].get("template") or "drucker",
        duration_seconds=seed["meeting"].get("duration_seconds"),
        source=seed["meeting"].get("source") or "upload",
    ))

    # 2. 转录句
    segments = [
        TranscriptSegment(
            meeting_id=meeting_id,
            sequence=int(seg["sequence"]),
            speaker_id=seg.get("speaker_id"),
            speaker_name=seg.get("speaker_name"),
            text=seg.get("text") or "",
            start_ms=seg.get("start_ms"),
            end_ms=seg.get("end_ms"),
            word_timestamps=seg.get("word_timestamps"),
            is_final=bool(seg.get("is_final", True)),
        )
        for seg in seed.get("segments") or []
    ]
    TranscriptSegmentDao.bulk_add(segments)

    # 3. 纪要（保留示例会议的全部模板版本）
    minutes_id_map: dict[str, str] = {}
    for item in seed.get("minutes") or []:
        new_minutes_id = uuid.uuid4().hex
        MinutesDao.add(Minutes(
            id=new_minutes_id,
            meeting_id=meeting_id,
            template=item["template"],
            version=int(item.get("version") or 1),
            content=item.get("content"),
            status=item.get("status") or MinutesStatus.COMPLETE.value,
            error_message=item.get("error_message"),
            model=item.get("model"),
        ))
        source_id = item.get("source_id")
        if source_id:
            minutes_id_map[source_id] = new_minutes_id

    # 4. 会议向量索引
    fallback_minutes_id = minutes_id_map.get(
        seed["meeting"]["source_minutes_id"], next(iter(minutes_id_map.values()), "")
    )
    vector_count = _copy_meeting_vectors(seed, meeting_id, minutes_id_map, fallback_minutes_id)

    # 5. 默认知识库 + 示例音频文件 + 知识库向量
    knowledge_id = uuid.uuid4().hex
    file_id = uuid.uuid4().hex
    knowledge_seed = seed["knowledge"]
    file_seed = seed["knowledge_file"]
    KnowledgeDao.add(Knowledge(
        id=knowledge_id,
        name=knowledge_seed.get("name") or "默认知识库",
        description=knowledge_seed.get("description"),
        creater=user_id,
        accept_users=[],
    ))
    KnowledgeFileDao.add(KnowledgeFile(
        id=file_id,
        knowledge_id=knowledge_id,
        file_name=file_seed.get("file_name") or "示例音频.mp3",
        suffix=file_seed.get("suffix"),
        type=int(file_seed.get("type") or 1),
        state=int(file_seed.get("state") or 1),
        chunks_counts=int(file_seed.get("chunks_counts") or 0),
        user_id=user_id,
        del_flag=0,
    ))
    kb_vector_count = _copy_kb_vectors(seed, knowledge_id, file_id)

    result = {
        "meeting_id": meeting_id,
        "task_id": task_id,
        "knowledge_id": knowledge_id,
        "file_id": file_id,
        "meeting_vector_count": vector_count,
        "kb_vector_count": kb_vector_count,
    }
    logger.info(
        "已为新用户预置示例数据: user={} meeting={} knowledge={} vectors={}/{}",
        user_id, meeting_id, knowledge_id, vector_count, kb_vector_count,
    )
    return result
