"""生成新用户示例数据种子文件。

数据来源：
    - 数据库：一条已经完成转录与纪要生成的示例会议（Meeting / Transcription /
      TranscriptSegment / Minutes）
    - Chroma：该会议在 meeting_segments 中的向量（sentence / turn_block / minutes_field）
    - 示例音频转录文本：按知识库分块规则生成 kb_chunks 父子块并生成 embedding

输出：
    backend/resources/sample_meeting_seed.json.gz

用法：
    cd backend
    python scripts/build_sample_seed.py --meeting-id 4bc579985430402eb3fb36a65bdd197f
"""

import argparse
import base64
import gzip
import json
import sys
from pathlib import Path

import numpy as np
from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.database.session import session_getter
from rag.collections import (
    CHUNK_TYPE_CHILD,
    CHUNK_TYPE_PARENT,
    DOC_TYPE_MINUTES_FIELD,
    KB_CHUNKS_COLLECTION,
    MEETING_SEGMENTS_COLLECTION,
)
from rag.embedding import ChromaDBManager, SiliconFlowEmbeddingTool
from rag.splitter import Splitter
from langchain_core.documents import Document
from services.document_service import get_knowledge_type

# 种子内知识库向量的占位 ID（克隆时替换为新用户知识库/文件 ID）
TEMPLATE_KNOWLEDGE_ID = "11111111111111111111111111111111"
TEMPLATE_FILE_ID = "22222222222222222222222222222222"

DEFAULT_KNOWLEDGE_NAME = "默认知识库"
DEFAULT_KNOWLEDGE_DESC = "系统默认知识库，包含示例音频「示例：与余华的对话」"
SAMPLE_MEETING_NAME = "示例：与余华的对话"
SAMPLE_FILE_NAME = "示例：与余华的对话.mp3"


def _encode_embedding(values) -> str:
    arr = np.asarray(values, dtype="<f4")
    return base64.b64encode(arr.tobytes()).decode("ascii")


def _format_ms(ms: int | None) -> str:
    total = max(0, int(ms or 0)) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _flatten_metadata(value: dict) -> dict:
    flat: dict = {}
    for key, item in value.items():
        if item is None:
            continue
        if isinstance(item, (str, int, float, bool)):
            flat[key] = item
        else:
            flat[key] = json.dumps(item, ensure_ascii=False)
    return flat


def _render_child_text(text: str, heading_path: str) -> str:
    text = (text or "").strip()
    if not text:
        return text
    if heading_path and not text.startswith(heading_path):
        return f"{heading_path}\n{text}"
    return text


def _build_knowledge_chunks(segments: list[dict]) -> tuple[list[str], list[dict], list[str], int]:
    """按 KbIndexingService 的规则构造知识库父子块文档、metadata、id 和子块数。"""
    lines = [
        "# 示例：与余华的对话",
        "",
        "## 音频简介",
        SAMPLE_FILE_NAME + " 的逐字转录，内容为主持人与作家余华围绕《活着》、写作与阅读的对话。",
        "",
        "## 对话转录",
    ]
    for seg in segments:
        speaker = seg.get("speaker_name") or seg.get("speaker_id") or "未知发言人"
        lines.append(f"[{_format_ms(seg.get('start_ms'))}] [{speaker}] {seg.get('text') or ''}")
    markdown_text = "\n".join(lines)

    parents = Splitter.split_markdown_structure(
        [Document(page_content=markdown_text, metadata={"source": SAMPLE_FILE_NAME})]
    )

    prefix = f"kb:{TEMPLATE_KNOWLEDGE_ID}:file:{TEMPLATE_FILE_ID}"
    documents: list[str] = []
    metadatas: list[dict] = []
    ids: list[str] = []
    child_counter = 0
    parent_counter = 0
    for parent in parents:
        parent_id = f"{prefix}:p{parent_counter}"
        documents.append(parent.text)
        metadatas.append(_flatten_metadata({
            "knowledge_id": TEMPLATE_KNOWLEDGE_ID,
            "file_id": TEMPLATE_FILE_ID,
            "chunk_type": CHUNK_TYPE_PARENT,
            "parent_id": parent_id,
            "heading_path": parent.heading_path,
            "chunk_index": parent_counter,
            "type": get_knowledge_type(".mp3"),
            "page": parent.page,
        }))
        ids.append(parent_id)
        parent_counter += 1

        for child in parent.children:
            child_id = f"{prefix}:c{child_counter}"
            documents.append(_render_child_text(child.text, child.heading_path))
            metadatas.append(_flatten_metadata({
                "knowledge_id": TEMPLATE_KNOWLEDGE_ID,
                "file_id": TEMPLATE_FILE_ID,
                "chunk_type": CHUNK_TYPE_CHILD,
                "parent_id": parent_id,
                "heading_path": child.heading_path,
                "chunk_index": child_counter,
                "type": get_knowledge_type(".mp3"),
                "page": child.page,
            }))
            ids.append(child_id)
            child_counter += 1
    return documents, metadatas, ids, child_counter


def _embed_texts(texts: list[str], batch_size: int = 16) -> list[list[float]]:
    tool = SiliconFlowEmbeddingTool()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        vectors.extend(tool.get_embeddings(batch))
        print(f"  embedded {min(start + batch_size, len(texts))}/{len(texts)}")
    return vectors


def build_seed(meeting_id: str, out_path: Path) -> None:
    with session_getter() as session:
        meeting = session.execute(
            text(
                "select id, meeting_name, host_user_id, status, task_id, template, "
                "duration_seconds, source, create_time from meeting where id=:mid"
            ),
            {"mid": meeting_id},
        ).mappings().first()
        if not meeting:
            raise SystemExit(f"meeting not found: {meeting_id}")
        task_id = meeting["task_id"]
        transcription = session.execute(
            text(
                "select id, task_name, user_ids, status, provider_task_id, error_message, "
                "note, file_url from transcription where id=:tid"
            ),
            {"tid": task_id},
        ).mappings().first()
        if not transcription:
            raise SystemExit(f"transcription not found: {task_id}")
        segment_rows = session.execute(
            text(
                "select sequence, speaker_id, speaker_name, text, start_ms, end_ms, "
                "word_timestamps, is_final from transcript_segment "
                "where meeting_id=:mid order by sequence asc"
            ),
            {"mid": meeting_id},
        ).mappings().all()
        minute_rows = session.execute(
            text(
                "select id, template, version, content, status, error_message, model "
                "from minutes where meeting_id=:mid order by template asc, version asc"
            ),
            {"mid": meeting_id},
        ).mappings().all()
        if not segment_rows:
            raise SystemExit("example meeting has no transcript segments")
        if not minute_rows:
            raise SystemExit("example meeting has no minutes")

    segments = []
    for row in segment_rows:
        word_ts = row["word_timestamps"]
        if isinstance(word_ts, str):
            try:
                word_ts = json.loads(word_ts)
            except Exception:
                word_ts = None
        segments.append({
            "sequence": int(row["sequence"]),
            "speaker_id": row["speaker_id"],
            "speaker_name": row["speaker_name"],
            "text": row["text"],
            "start_ms": row["start_ms"],
            "end_ms": row["end_ms"],
            "word_timestamps": word_ts,
            "is_final": bool(row["is_final"]),
        })

    minutes = []
    source_minutes_id = None
    for row in minute_rows:
        content = row["content"]
        if isinstance(content, str):
            content = json.loads(content)
        minutes.append({
            "source_id": row["id"],
            "template": row["template"],
            "version": int(row["version"]),
            "content": content,
            "status": row["status"],
            "error_message": row["error_message"],
            "model": row["model"],
        })
        if row["template"] == (meeting["template"] or "drucker"):
            source_minutes_id = row["id"]
    if source_minutes_id is None:
        source_minutes_id = minute_rows[0]["id"]

    db_manager = ChromaDBManager()
    collection = db_manager.client.get_collection(MEETING_SEGMENTS_COLLECTION)
    meeting_vec_result = collection.get(
        where={"meeting_id": meeting_id},
        include=["documents", "metadatas", "embeddings"],
    )
    if not meeting_vec_result["ids"]:
        raise SystemExit("example meeting has no vectors in Chroma")

    def embeddings_to_list(values) -> list[str]:
        result = []
        for row in values:
            arr = np.asarray(row, dtype=np.float32)
            arr = np.round(arr, 6).astype("<f4")
            result.append(base64.b64encode(arr.tobytes()).decode("ascii"))
        return result

    meeting_vectors = []
    encoded_meeting = embeddings_to_list(meeting_vec_result["embeddings"])
    for vid, doc, meta, emb in zip(
        meeting_vec_result["ids"],
        meeting_vec_result["documents"],
        meeting_vec_result["metadatas"],
        encoded_meeting,
    ):
        meta = dict(meta or {})
        if meta.get("meeting_id") != meeting_id:
            continue
        meeting_vectors.append({
            "id": vid,
            "document": doc,
            "metadata": meta,
            "embedding": emb,
        })

    kb_docs, kb_metas, kb_ids, kb_children = _build_knowledge_chunks(segments)
    kb_embeddings = _embed_texts(kb_docs)
    kb_vectors = []
    for vid, doc, meta, emb in zip(kb_ids, kb_docs, kb_metas, kb_embeddings):
        kb_vectors.append({
            "id": vid,
            "document": doc,
            "metadata": meta,
            "embedding": _encode_embedding(emb),
        })

    seed = {
        "meeting": {
            "source_meeting_id": meeting_id,
            "source_minutes_id": source_minutes_id,
            "name": SAMPLE_MEETING_NAME,
            "template": meeting["template"] or "drucker",
            "duration_seconds": meeting["duration_seconds"],
            "source": meeting["source"] or "upload",
        },
        "transcription": {
            "task_name": SAMPLE_MEETING_NAME,
            "file_url": transcription["file_url"],
            "status": int(transcription["status"]),
            "note": transcription["note"],
        },
        "segments": segments,
        "minutes": minutes,
        "meeting_vectors": meeting_vectors,
        "knowledge": {
            "name": DEFAULT_KNOWLEDGE_NAME,
            "description": DEFAULT_KNOWLEDGE_DESC,
        },
        "knowledge_file": {
            "file_name": SAMPLE_FILE_NAME,
            "suffix": ".mp3",
            "type": get_knowledge_type(".mp3"),
            "chunks_counts": kb_children,
            "state": 1,
        },
        "kb_template": {
            "knowledge_id": TEMPLATE_KNOWLEDGE_ID,
            "file_id": TEMPLATE_FILE_ID,
        },
        "kb_vectors": kb_vectors,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(seed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(out_path, "wb", compresslevel=9) as f:
        f.write(payload)
    print(f"saved {out_path} ({out_path.stat().st_size} bytes, raw {len(payload)})")
    print(
        f"segments={len(segments)} minutes={len(minutes)} "
        f"meeting_vectors={len(meeting_vectors)} kb_vectors={len(kb_vectors)} "
        f"kb_children={kb_children}"
    )


def main():
    parser = argparse.ArgumentParser(description="Build sample meeting/knowledge seed for new users")
    parser.add_argument("--meeting-id", required=True, help="已完成的示例会议 ID")
    parser.add_argument(
        "--out",
        default=str(BACKEND_DIR / "resources" / "sample_meeting_seed.json.gz"),
        help="输出种子文件路径",
    )
    args = parser.parse_args()
    build_seed(args.meeting_id, Path(args.out))


if __name__ == "__main__":
    main()
