"""会议处理编排：转录完成后生成所选模板纪要并持久化会议状态。

转录句已由上游（实时路径的 WS 回调 / 上传路径的 ASR 轮询）写入
transcript_segment 表，本服务只负责：
    1. 读取会议与转录记录；
    2. 调用 MinutesGenerationService 按 Meeting.template 生成纪要；
    3. 回写 Transcription.status / Meeting.status 与会议时长。
"""
from collections.abc import Callable
from typing import Protocol

from loguru import logger

from core.database.models.meeting import MeetingStatus, MinutesTemplate
from core.database.models.minutes import MinutesStatus
from core.database.models.transcription import Status


class TranscriptionRepository(Protocol):
    def get_by_id(self, task_id: str): ...

    def update(self, task): ...


class MeetingRepository(Protocol):
    def get_by_task_id(self, task_id: str): ...

    def update_status(self, meeting_id: str, status: int): ...


class SegmentRepository(Protocol):
    def get_all(self, meeting_id: str): ...


class MeetingProcessingService:
    """按会议模板生成纪要，并把结果同步到 Transcription / Meeting 状态。"""

    def __init__(
        self,
        *,
        transcription_repository: TranscriptionRepository,
        meeting_repository: MeetingRepository,
        minutes_service,
        segment_repository: SegmentRepository | None = None,
    ):
        self._transcriptions = transcription_repository
        self._meetings = meeting_repository
        self._minutes_service = minutes_service
        self._segments = segment_repository

    def process(self, task_id: str) -> dict:
        """基于已落库的转录句生成纪要，返回处理结果摘要。"""
        task = self._transcriptions.get_by_id(task_id)
        if task is None:
            raise ValueError(f"transcription task not found: {task_id}")

        meeting = self._meetings.get_by_task_id(task_id)
        if meeting is None:
            raise ValueError(f"meeting not found for transcription task: {task_id}")

        template = getattr(meeting, "template", None) or MinutesTemplate.DRUCKER.value
        try:
            # force=True：即使复用到残留的 generating 记录也在此执行，避免误判 ERROR
            minutes = self._minutes_service.generate(meeting.id, template, force=True)
        except TypeError:
            minutes = self._minutes_service.generate(meeting.id, template)

        if minutes.status == MinutesStatus.GENERATING.value:
            # 仍在生成中（例如被并发 worker 占用）：保持 END_AND_ANALYZE，不误标 ERROR
            return {
                "status": "generating",
                "meeting_id": meeting.id,
                "minutes_id": minutes.id,
                "template": template,
                "version": minutes.version,
            }

        succeeded = minutes.status == MinutesStatus.COMPLETE.value

        new_status = Status.COMPLETE.value if succeeded else Status.ERROR.value
        error_message = None if succeeded else (minutes.error_message or "纪要生成失败")
        # 定向更新 status/error_message，避免整对象 merge 覆盖并发归档写入的 file_url
        update_status = getattr(self._transcriptions, "update_status", None)
        if callable(update_status):
            update_status(task_id, new_status, error_message=error_message)
        else:
            task.status = new_status
            task.error_message = error_message
            self._transcriptions.update(task)

        self._meetings.update_status(
            meeting.id,
            MeetingStatus.FINISH.value if succeeded else MeetingStatus.ERROR.value,
        )

        if succeeded and getattr(meeting, "duration_seconds", None) is None:
            derived = self._duration_from_segments(meeting.id)
            update_duration = getattr(self._meetings, "update_duration", None)
            if derived is not None and callable(update_duration):
                update_duration(meeting.id, derived)

        return {
            "status": "complete" if succeeded else "error",
            "meeting_id": meeting.id,
            "minutes_id": minutes.id,
            "template": template,
            "version": minutes.version,
            "error_message": None if succeeded else minutes.error_message,
        }

    def _duration_from_segments(self, meeting_id: str) -> int | None:
        """从 transcript_segment 的最大 end_ms 推导会议时长（秒）。"""
        if self._segments is None:
            return None
        try:
            segments = self._segments.get_all(meeting_id)
        except Exception:  # noqa: BLE001 —— 时长回填失败不影响主流程
            logger.warning("推导会议时长失败: meeting={}", meeting_id)
            return None
        max_end_ms = max(
            (int(getattr(seg, "end_ms", 0) or 0) for seg in segments), default=0
        )
        return max_end_ms // 1000 if max_end_ms > 0 else None
