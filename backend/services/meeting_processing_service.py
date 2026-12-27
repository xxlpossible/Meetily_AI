"""Application module coordinating transcript analysis and durable state."""

import re
from collections.abc import Callable
from typing import Protocol

from loguru import logger

from agent.meeting.agent import MeetingAgent
from agent.meeting.models import MeetingAnalysisRequest
from core.database.models.meeting import MeetingStatus
from core.database.models.transcription import Status


class TranscriptionRepository(Protocol):
    def get_by_id(self, task_id: str): ...

    def update(self, task): ...


class MeetingRepository(Protocol):
    def get_by_task_id(self, task_id: str): ...

    def update_status(self, meeting_id: str, status: int): ...


_TRANSCRIPT_RANGE_PATTERN = re.compile(r"\[\s*(\d{1,2}):(\d{2})\s*~\s*(\d{1,2}):(\d{2})\s*\]")


def _duration_from_sentences(sentences: list[str] | None) -> int | None:
    """从带时间戳的转录句子推导会议时长（秒）。"""
    max_end = -1
    for line in sentences or []:
        for match in _TRANSCRIPT_RANGE_PATTERN.finditer(str(line)):
            end_seconds = int(match.group(3)) * 60 + int(match.group(4))
            if end_seconds > max_end:
                max_end = end_seconds
    return max_end if max_end >= 0 else None


class MeetingProcessingService:
    """Analyze an existing transcript and persist it independently from indexing."""

    def __init__(
        self,
        *,
        transcription_repository: TranscriptionRepository,
        meeting_repository: MeetingRepository,
        agent_factory: Callable[[], MeetingAgent],
        enqueue_indexing: Callable[[str], None],
    ):
        self._transcriptions = transcription_repository
        self._meetings = meeting_repository
        self._agent_factory = agent_factory
        self._enqueue_indexing = enqueue_indexing

    def process(
        self,
        task_id: str,
        request: MeetingAnalysisRequest,
    ) -> dict:
        """Analyze the explicitly prepared transcript request and persist it."""
        task = self._transcriptions.get_by_id(task_id)
        if task is None:
            raise ValueError(f"transcription task not found: {task_id}")

        result = self._agent_factory().analyze(request)
        succeeded = result.get("status") == "complete"
        task.status = Status.COMPLETE.value if succeeded else Status.ERROR.value
        task.task_result = result
        self._transcriptions.update(task)

        meeting = self._meetings.get_by_task_id(task_id)
        if meeting is not None:
            meeting_status = (
                MeetingStatus.FINISH.value if succeeded else MeetingStatus.ERROR.value
            )
            self._meetings.update_status(meeting.id, meeting_status)
            # 会议时长缺失时（如上传音频文件），从带时间戳的转录结果回填
            if succeeded and getattr(meeting, "duration_seconds", None) is None:
                derived = _duration_from_sentences(result.get("sentences_with_time"))
                update_duration = getattr(self._meetings, "update_duration", None)
                if derived is not None and callable(update_duration):
                    update_duration(meeting.id, derived)

        if succeeded:
            try:
                # 如果会议内容经过Agent处理成功，则进行会议内容的向量化
                self._enqueue_indexing(task_id)
            except Exception:
                # Indexing is recoverable and must never revoke a ready analysis.
                logger.exception("Failed to enqueue meeting vector indexing: {}", task_id)

        return result
