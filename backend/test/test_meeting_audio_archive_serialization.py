"""Regression coverage for meeting audio archive task serialization."""

import io
import sys
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from kombu.serialization import dumps


BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.meeting_service import MeetingManager, MeetingRoom


class _FakeConversation:
    def end_session(self):
        pass

    def close(self):
        pass


class MeetingAudioArchiveSerializationTests(unittest.TestCase):
    def test_positioned_audio_archive_payload_is_json_serializable(self):
        manager = MeetingManager()
        meeting_id = f"serialization-test-{uuid.uuid4().hex}"
        user_id = 7
        room = MeetingRoom(meeting_id=meeting_id, started_at=time.time())
        room.participants[user_id] = SimpleNamespace(
            user_id=user_id,
            audio_file=io.BytesIO(),
            conversation=_FakeConversation(),
            connection_offset_seconds=0.0,
            join_offset_seconds=0.0,
        )
        room.recordings[user_id] = {
            "user_id": user_id,
            "username": "demo",
            "audio_file_path": "demo.pcm",
            "join_offset_seconds": 0.0,
            "avatar": None,
        }
        with manager._rooms_lock:
            manager._rooms[meeting_id] = room

        try:
            written = manager.write_audio_chunk(
                meeting_id,
                user_id,
                b"\x00\x00",
                capture_session_id=b"0123456789abcdef",
                start_sample=0,
            )
            self.assertTrue(written)
            capture_sessions = room.recordings[user_id]["capture_sessions"]
            self.assertIsInstance(next(iter(capture_sessions)), bytes)

            participants_info = manager.end_meeting(meeting_id)

            self.assertEqual(
                [
                    {
                        "user_id": user_id,
                        "username": "demo",
                        "audio_file_path": "demo.pcm",
                        "join_offset_seconds": 0.0,
                        "avatar": None,
                    }
                ],
                participants_info,
            )
            dumps(
                (["task-id", meeting_id, participants_info], {}),
                serializer="json",
            )
        finally:
            with manager._rooms_lock:
                manager._rooms.pop(meeting_id, None)


if __name__ == "__main__":
    unittest.main()
