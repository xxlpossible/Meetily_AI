"""Application module coordinating transcript analysis and durable state."""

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
        request: MeetingAnalysisRequest | None = None,
    ) -> dict:
        """Process realtime text or an explicitly prepared file-ASR transcript."""
        task = self._transcriptions.get_by_id(task_id)
        if task is None:
            raise ValueError(f"transcription task not found: {task_id}")

        if request is None:
            realtime_lines = task.realtime_asr_text or []
            if not realtime_lines:
                raise ValueError(
                    "meeting analysis requires a realtime or prepared transcript"
                )
            request = MeetingAnalysisRequest.from_realtime(realtime_lines)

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

        if succeeded:
            try:
                self._enqueue_indexing(task_id)
            except Exception:
                # Indexing is recoverable and must never revoke a ready analysis.
                logger.exception("Failed to enqueue meeting vector indexing: {}", task_id)

        return result
