"""Specifications for the meeting-processing orchestration seam."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.database.models.meeting import MeetingStatus
from core.database.models.transcription import Status
from agent.meeting.models import MeetingAnalysisRequest
from services.meeting_processing_service import MeetingProcessingService


class FakeTranscriptionRepository:
    def __init__(self, task):
        self.task = task
        self.updated = []

    def get_by_id(self, task_id):
        return self.task

    def update(self, task):
        self.updated.append(task)


class FakeMeetingRepository:
    def __init__(self, meeting):
        self.meeting = meeting
        self.status_updates = []

    def get_by_task_id(self, task_id):
        return self.meeting

    def update_status(self, meeting_id, status):
        self.status_updates.append((meeting_id, status))


class RecordingAgent:
    def __init__(self):
        self.requests = []

    def analyze(self, request):
        self.requests.append(request)
        return {
            "status": "complete",
            "complete_text": request.complete_text,
            "sentences_with_time": request.sentences_with_time,
            "summary": "会议纪要",
            "action": "无明确行动项",
            "theme_segmentation": "",
        }


class MeetingProcessingServiceTests(unittest.TestCase):
    def test_missing_transcript_does_not_fall_back_to_audio_file(self):
        task = SimpleNamespace(
            id="task-file",
            status=Status.PENDING.value,
            task_result=None,
            realtime_asr_text=None,
            file_url="https://audio.example/upload.mp3",
        )
        agent = RecordingAgent()
        service = MeetingProcessingService(
            transcription_repository=FakeTranscriptionRepository(task),
            meeting_repository=FakeMeetingRepository(SimpleNamespace(id="meeting-file")),
            agent_factory=lambda: agent,
            enqueue_indexing=lambda task_id: None,
        )

        with self.assertRaisesRegex(ValueError, "prepared transcript"):
            service.process("task-file")

        self.assertEqual([], agent.requests)

    def test_realtime_task_is_analyzed_without_file_asr_then_indexing_is_enqueued(self):
        task = SimpleNamespace(
            id="task-1",
            status=Status.PENDING.value,
            task_result=None,
            realtime_asr_text=["[00:00 ~ 00:05] [张三]: 使用实时转录。"],
            file_url="https://audio.example/meeting.mp3",
        )
        meeting = SimpleNamespace(id="meeting-1")
        task_repo = FakeTranscriptionRepository(task)
        meeting_repo = FakeMeetingRepository(meeting)
        agent = RecordingAgent()
        indexed_task_ids = []
        service = MeetingProcessingService(
            transcription_repository=task_repo,
            meeting_repository=meeting_repo,
            agent_factory=lambda: agent,
            enqueue_indexing=indexed_task_ids.append,
        )

        result = service.process("task-1")

        self.assertEqual("realtime", agent.requests[0].source)
        self.assertEqual(Status.COMPLETE.value, task.status)
        self.assertEqual(result, task.task_result)
        self.assertEqual(
            [("meeting-1", MeetingStatus.FINISH.value)],
            meeting_repo.status_updates,
        )
        self.assertEqual(["task-1"], indexed_task_ids)

    def test_completed_file_transcript_can_be_supplied_without_running_asr_again(self):
        task = SimpleNamespace(
            id="task-file",
            status=Status.PENDING.value,
            task_result={"stage": "asr_waiting"},
            realtime_asr_text=None,
            file_url="https://audio.example/upload.mp3",
        )
        meeting = SimpleNamespace(id="meeting-file")
        agent = RecordingAgent()
        service = MeetingProcessingService(
            transcription_repository=FakeTranscriptionRepository(task),
            meeting_repository=FakeMeetingRepository(meeting),
            agent_factory=lambda: agent,
            enqueue_indexing=lambda task_id: None,
        )
        prepared = MeetingAnalysisRequest.from_transcript(
            sentences_with_time=["[00:00 ~ 00:04] Speaker_0: 文件转录结果。"],
            complete_text="文件转录结果。",
        )

        service.process("task-file", request=prepared)

        self.assertEqual("transcript", agent.requests[0].source)
        self.assertEqual("文件转录结果。", task.task_result["complete_text"])


if __name__ == "__main__":
    unittest.main()
