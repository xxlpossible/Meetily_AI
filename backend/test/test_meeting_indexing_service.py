"""Meeting vector indexing specifications."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.meeting_indexing_service import MeetingIndexingService


class FakeMeetingRepository:
    def __init__(self, meeting):
        self.meeting = meeting

    def get_by_id(self, meeting_id):
        return self.meeting


class FakeTranscriptionRepository:
    def __init__(self, task):
        self.task = task

    def get_by_id(self, task_id):
        return self.task


class InMemoryVectorStore:
    def __init__(self):
        self.documents = {}
        self.calls = 0

    def upsert_documents(self, collection_name, documents, metadatas, ids):
        self.calls += 1
        for doc_id, document, metadata in zip(ids, documents, metadatas):
            self.documents[(collection_name, doc_id)] = (document, metadata)


class MeetingIndexingServiceTests(unittest.TestCase):
    def test_retries_upsert_the_same_stable_document_ids_in_one_batch(self):
        meeting = SimpleNamespace(id="meeting-1", task_id="task-1")
        task = SimpleNamespace(
            realtime_asr_text=["第一句", "第二句"],
            task_result={
                "complete_text": "第一句。第二句。",
                "summary": "会议总结",
                "action": "准备发布",
                "themes": [
                    {
                        "title": "发布计划",
                        "start_segment_id": "seg-1",
                        "end_segment_id": "seg-2",
                        "synopsis": "讨论发布安排。",
                    }
                ],
            },
        )
        vector_store = InMemoryVectorStore()
        service = MeetingIndexingService(
            meeting_repository=FakeMeetingRepository(meeting),
            transcription_repository=FakeTranscriptionRepository(task),
            vector_store=vector_store,
            split_text=lambda text: ["第一句。", "第二句。"],
        )

        first = service.index("meeting-1")
        first_ids = set(vector_store.documents)
        second = service.index("meeting-1")

        self.assertEqual(2, vector_store.calls)
        self.assertEqual(first_ids, set(vector_store.documents))
        self.assertEqual(first, second)
        self.assertEqual(7, first["document_count"])
        self.assertIn(
            ("collection_meeting_meeting-1", "meeting:meeting-1:summary"),
            vector_store.documents,
        )


if __name__ == "__main__":
    unittest.main()
