"""Idempotent vector indexing for completed meeting analysis."""

import re
from collections.abc import Callable
from typing import Protocol


class VectorStore(Protocol):
    def upsert_documents(
        self,
        collection_name: str,
        documents: list[str],
        metadatas: list[dict],
        ids: list[str],
    ): ...


class MeetingIndexingService:
    def __init__(
        self,
        *,
        meeting_repository,
        transcription_repository,
        vector_store: VectorStore,
        split_text: Callable[[str], list[str]],
    ):
        self._meetings = meeting_repository
        self._transcriptions = transcription_repository
        self._vectors = vector_store
        self._split_text = split_text

    @staticmethod
    def _legacy_themes(theme_text: str) -> list[dict]:
        themes = []
        for segment in re.split(r"(?=【)", theme_text or ""):
            match = re.match(r"【(.+?)】\s*(.*)", segment.strip(), re.DOTALL)
            if match and match.group(2).strip():
                themes.append(
                    {"title": match.group(1).strip(), "synopsis": match.group(2).strip()}
                )
        return themes

    def index(self, meeting_id: str) -> dict:
        meeting = self._meetings.get_by_id(meeting_id)
        if meeting is None:
            raise ValueError(f"meeting not found: {meeting_id}")
        task = self._transcriptions.get_by_id(meeting.task_id)
        if task is None or not task.task_result:
            raise ValueError(f"completed transcription not found for meeting: {meeting_id}")

        result = task.task_result
        collection_name = f"collection_meeting_{meeting_id}"
        prefix = f"meeting:{meeting_id}"
        documents: list[str] = []
        metadatas: list[dict] = []
        ids: list[str] = []

        sentences = task.realtime_asr_text or result.get("sentences_with_time", [])
        for index, sentence in enumerate(sentences):
            documents.append(f"[带时间戳的会议记录]{sentence}")
            metadatas.append({"doc_type": "sentence", "segment_index": index})
            ids.append(f"{prefix}:sentence:{index}")

        for index, chunk in enumerate(self._split_text(result.get("complete_text", ""))):
            if not chunk.strip():
                continue
            documents.append(chunk)
            metadatas.append(
                {"doc_type": "fine_chunk", "chunk_index": index, "meeting_id": meeting_id}
            )
            ids.append(f"{prefix}:chunk:{index}")

        summary = result.get("summary", "").strip()
        if summary:
            documents.append(f"[会议总结 Summary]{summary}")
            metadatas.append({"doc_type": "summary"})
            ids.append(f"{prefix}:summary")

        action = result.get("action", "").strip()
        if action:
            documents.append(f"[会议待办事项、行动项 Action Items]{action}")
            metadatas.append({"doc_type": "action_items"})
            ids.append(f"{prefix}:action")

        themes = result.get("themes") or self._legacy_themes(
            result.get("theme_segmentation", "")
        )
        for index, theme in enumerate(themes):
            synopsis = (theme.get("synopsis") or theme.get("content") or "").strip()
            if not synopsis:
                continue
            documents.append(synopsis)
            metadatas.append(
                {
                    "doc_type": "theme_seg",
                    "theme": theme.get("title") or theme.get("theme") or "未命名主题",
                }
            )
            ids.append(f"{prefix}:theme:{index}")

        if documents:
            self._vectors.upsert_documents(
                collection_name=collection_name,
                documents=documents,
                metadatas=metadatas,
                ids=ids,
            )
        return {
            "status": "complete",
            "meeting_id": meeting_id,
            "document_count": len(documents),
        }
