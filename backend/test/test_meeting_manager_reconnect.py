import asyncio
import importlib.util
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SERVICE_PATH = Path(__file__).parents[1] / "services" / "meeting_service.py"
SPEC = importlib.util.spec_from_file_location("meeting_service_reconnect_test", SERVICE_PATH)
SERVICE_MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = SERVICE_MODULE
SPEC.loader.exec_module(SERVICE_MODULE)
MeetingManager = SERVICE_MODULE.MeetingManager


class _Conversation:
    def __init__(self):
        self.closed = False

    def end_session(self):
        self.closed = True

    def close(self):
        self.closed = True


class _WebSocket:
    def __init__(self):
        self.sent = []

    async def send_json(self, _message):
        self.sent.append(_message)


class _DurableTranscriptHistory:
    def __init__(self):
        self.messages = []

    def append_final(self, _meeting_id, message):
        stored = {**message, "sequence": len(self.messages) + 1}
        self.messages.append(stored)
        return stored

    def latest(self, _meeting_id):
        return list(self.messages[-200:])


class MeetingManagerReconnectTests(unittest.TestCase):
    def setUp(self):
        self.manager = MeetingManager()
        self.manager._rooms.clear()
        self.loop = asyncio.new_event_loop()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_audio_dir = SERVICE_MODULE.AUDIO_DIR
        SERVICE_MODULE.AUDIO_DIR = self.temp_dir.name

    def tearDown(self):
        self.manager._rooms.clear()
        SERVICE_MODULE.AUDIO_DIR = self.original_audio_dir
        self.loop.close()
        self.temp_dir.cleanup()

    def test_stale_socket_cleanup_cannot_remove_replacement_connection(self):
        old_ws = _WebSocket()
        new_ws = _WebSocket()
        old_conversation = _Conversation()
        new_conversation = _Conversation()

        self.manager.add_participant(
            "meeting-1", old_ws, 1, "A", old_conversation, self.loop
        )
        self.manager.write_audio_chunk("meeting-1", 1, b"old-audio")

        self.manager.add_participant(
            "meeting-1", new_ws, 1, "A", new_conversation, self.loop
        )
        self.manager.write_audio_chunk("meeting-1", 1, b"new-audio")
        self.assertFalse(
            self.manager.write_audio_chunk(
                "meeting-1", 1, b"stale-audio", websocket=old_ws
            )
        )

        stale_conn, stale_was_last = self.manager.remove_participant(
            "meeting-1", 1, websocket=old_ws
        )

        self.assertIsNone(stale_conn)
        self.assertFalse(stale_was_last)
        self.assertEqual([{"id": 1, "name": "A", "avatar": None}], self.manager.get_participants("meeting-1"))

        current_conn, current_was_last = self.manager.remove_participant(
            "meeting-1", 1, websocket=new_ws
        )
        self.assertIsNotNone(current_conn)
        self.assertTrue(current_was_last)

        audio_path = os.path.join(self.temp_dir.name, "meeting-1_1.pcm")
        with open(audio_path, "rb") as audio_file:
            self.assertEqual(b"old-audionew-audio", audio_file.read())

        self.assertTrue(old_conversation.closed)
        self.assertTrue(new_conversation.closed)

    def test_completed_transcript_memory_window_keeps_only_latest_200(self):
        durable_history = _DurableTranscriptHistory()
        self.manager.set_transcript_history_store(durable_history)
        self.manager.create_room("meeting-long")

        for number in range(1, 202):
            self.manager.broadcast_transcript(
                "meeting-long",
                1,
                "A",
                f"line-{number}",
                is_final=True,
            )

        snapshot = self.manager.get_state_snapshot("meeting-long")

        self.assertEqual(201, len(durable_history.messages))
        self.assertEqual(200, len(snapshot["transcripts"]))
        self.assertEqual(
            (2, 201),
            (
                snapshot["transcripts"][0]["sequence"],
                snapshot["transcripts"][-1]["sequence"],
            ),
        )

    def test_completed_transcript_window_is_ordered_by_redis_sequence(self):
        class ReorderedCompletionHistory:
            def __init__(self):
                self.sequences = iter((2, 1))

            def append_final(self, _meeting_id, message):
                return {**message, "sequence": next(self.sequences)}

        self.manager.set_transcript_history_store(ReorderedCompletionHistory())
        self.manager.create_room("meeting-concurrent")

        self.manager.broadcast_transcript(
            "meeting-concurrent", 1, "A", "second completion", is_final=True
        )
        self.manager.broadcast_transcript(
            "meeting-concurrent", 2, "B", "first completion", is_final=True
        )

        snapshot = self.manager.get_state_snapshot("meeting-concurrent")
        self.assertEqual([1, 2], [item["sequence"] for item in snapshot["transcripts"]])

    def test_new_process_snapshot_recovers_latest_window_from_redis(self):
        class ExistingRedisHistory:
            def latest(self, _meeting_id):
                return [{"sequence": 201}, {"sequence": 202}]

        self.manager.set_transcript_history_store(ExistingRedisHistory())
        self.manager.create_room("meeting-restarted")

        snapshot = self.manager.get_state_snapshot("meeting-restarted")

        self.assertEqual([201, 202], [item["sequence"] for item in snapshot["transcripts"]])
        self.assertTrue(snapshot["has_more_transcripts"])

    def test_recording_preserves_a_gap_between_positioned_pcm_frames(self):
        websocket = _WebSocket()
        self.manager.add_participant(
            "meeting-timeline", websocket, 1, "A", _Conversation(), self.loop
        )

        first = struct.pack("<4h", 1, 1, 1, 1)
        second = struct.pack("<4h", 2, 2, 2, 2)
        capture_session_id = b"capture-session!"
        self.assertEqual(16, len(capture_session_id))

        self.assertTrue(
            self.manager.write_audio_chunk(
                "meeting-timeline",
                1,
                first,
                websocket=websocket,
                capture_session_id=capture_session_id,
                start_sample=0,
            )
        )
        self.assertTrue(
            self.manager.write_audio_chunk(
                "meeting-timeline",
                1,
                second,
                websocket=websocket,
                capture_session_id=capture_session_id,
                start_sample=8,
            )
        )

        recordings = self.manager.end_meeting("meeting-timeline")
        with open(recordings[0]["audio_file_path"], "rb") as audio_file:
            samples = struct.unpack("<12h", audio_file.read())

        self.assertEqual(
            (1, 1, 1, 1, 0, 0, 0, 0, 2, 2, 2, 2),
            samples,
        )

    def test_rejoined_capture_session_starts_at_its_real_meeting_time(self):
        clock = [100.0]
        first_websocket = _WebSocket()
        second_websocket = _WebSocket()

        with patch.object(SERVICE_MODULE.time, "time", side_effect=lambda: clock[0]):
            self.manager.add_participant(
                "meeting-rejoin",
                first_websocket,
                1,
                "A",
                _Conversation(),
                self.loop,
            )
            self.manager.write_audio_chunk(
                "meeting-rejoin",
                1,
                struct.pack("<4h", 1, 1, 1, 1),
                websocket=first_websocket,
                capture_session_id=b"first-capture!!!",
                start_sample=0,
            )
            self.manager.remove_participant(
                "meeting-rejoin", 1, websocket=first_websocket
            )

            clock[0] = 102.0
            self.manager.add_participant(
                "meeting-rejoin",
                second_websocket,
                1,
                "A",
                _Conversation(),
                self.loop,
            )
            self.manager.write_audio_chunk(
                "meeting-rejoin",
                1,
                struct.pack("<4h", 2, 2, 2, 2),
                websocket=second_websocket,
                capture_session_id=b"second-capture!!",
                start_sample=0,
            )
            recordings = self.manager.end_meeting("meeting-rejoin")

        with open(recordings[0]["audio_file_path"], "rb") as audio_file:
            data = audio_file.read()
        samples = struct.unpack(f"<{len(data) // 2}h", data)

        self.assertEqual(32004, len(samples))
        self.assertEqual((1, 1, 1, 1), samples[:4])
        self.assertTrue(all(sample == 0 for sample in samples[4:32000]))
        self.assertEqual((2, 2, 2, 2), samples[32000:])


class MeetingAutoEndGraceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = MeetingManager()
        self.manager._rooms.clear()
        self.loop = asyncio.get_running_loop()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_audio_dir = SERVICE_MODULE.AUDIO_DIR
        SERVICE_MODULE.AUDIO_DIR = self.temp_dir.name

    async def asyncTearDown(self):
        for meeting_id in list(self.manager._rooms):
            self.manager.cancel_scheduled_auto_end(meeting_id)
            self.manager.end_meeting(meeting_id)
        self.manager._rooms.clear()
        SERVICE_MODULE.AUDIO_DIR = self.original_audio_dir
        self.temp_dir.cleanup()

    async def test_reconnect_during_grace_cancels_auto_end_and_appends_recording(self):
        old_ws = _WebSocket()
        new_ws = _WebSocket()
        self.manager.add_participant(
            "meeting-grace", old_ws, 1, "A", _Conversation(), self.loop
        )
        self.assertTrue(
            self.manager.write_audio_chunk(
                "meeting-grace", 1, b"before-", websocket=old_ws
            )
        )
        _conn, was_last = self.manager.remove_participant(
            "meeting-grace", 1, websocket=old_ws
        )
        self.assertTrue(was_last)
        disconnected_generation = self.manager.get_room("meeting-grace").generation

        auto_end_calls = []

        async def auto_end(meeting_id, expected_generation):
            auto_end_calls.append((meeting_id, expected_generation))
            claim = self.manager.begin_end(
                meeting_id,
                expected_generation=expected_generation,
                require_empty=True,
            )
            if claim is not None:
                self.manager.end_meeting(meeting_id, claim_generation=claim)

        self.assertTrue(
            self.manager.schedule_auto_end(
                "meeting-grace", auto_end, delay_seconds=0.05
            )
        )
        await asyncio.sleep(0.01)

        self.manager.add_participant(
            "meeting-grace", new_ws, 1, "A", _Conversation(), self.loop
        )
        self.assertTrue(
            self.manager.write_audio_chunk(
                "meeting-grace", 1, b"after", websocket=new_ws
            )
        )
        await asyncio.sleep(0.08)

        self.assertEqual([], auto_end_calls)
        self.assertIsNone(
            self.manager.begin_end(
                "meeting-grace",
                expected_generation=disconnected_generation,
                require_empty=True,
            ),
            "a stale grace task claimed the reconnected room generation",
        )
        self.assertEqual(
            [{"id": 1, "name": "A", "avatar": None}],
            self.manager.get_participants("meeting-grace"),
        )

        self.manager.remove_participant("meeting-grace", 1, websocket=new_ws)
        audio_path = os.path.join(self.temp_dir.name, "meeting-grace_1.pcm")
        with open(audio_path, "rb") as audio_file:
            self.assertEqual(b"before-after", audio_file.read())

    async def test_grace_expiry_claims_and_ends_room_exactly_once(self):
        websocket = _WebSocket()
        self.manager.add_participant(
            "meeting-expire", websocket, 1, "A", _Conversation(), self.loop
        )
        self.manager.write_audio_chunk(
            "meeting-expire", 1, b"audio", websocket=websocket
        )
        _conn, was_last = self.manager.remove_participant(
            "meeting-expire", 1, websocket=websocket
        )
        self.assertTrue(was_last)

        auto_end_calls = []

        async def auto_end(meeting_id, expected_generation):
            auto_end_calls.append((meeting_id, expected_generation))
            claim = self.manager.begin_end(
                meeting_id,
                expected_generation=expected_generation,
                require_empty=True,
            )
            if claim is not None:
                self.manager.end_meeting(meeting_id, claim_generation=claim)

        self.assertTrue(
            self.manager.schedule_auto_end(
                "meeting-expire", auto_end, delay_seconds=0.04
            )
        )
        # Scheduling again replaces the previous timer; only the newest timer
        # may claim this room generation.
        self.assertTrue(
            self.manager.schedule_auto_end(
                "meeting-expire", auto_end, delay_seconds=0.04
            )
        )

        await asyncio.sleep(0.08)

        self.assertEqual(1, len(auto_end_calls))
        self.assertFalse(self.manager.room_exists("meeting-expire"))

    async def test_replaced_source_socket_cannot_route_signals(self):
        old_websocket = _WebSocket()
        new_websocket = _WebSocket()
        target_websocket = _WebSocket()
        self.manager.add_participant(
            "meeting-signal", old_websocket, 1, "A", _Conversation(), self.loop
        )
        self.manager.add_participant(
            "meeting-signal", target_websocket, 2, "B", _Conversation(), self.loop
        )
        self.manager.add_participant(
            "meeting-signal", new_websocket, 1, "A", _Conversation(), self.loop
        )

        self.assertFalse(
            self.manager.route_signal(
                "meeting-signal",
                1,
                "A",
                2,
                "offer",
                {"sdp": "stale"},
                source_websocket=old_websocket,
            )
        )
        self.assertTrue(
            self.manager.route_signal(
                "meeting-signal",
                1,
                "A",
                2,
                "offer",
                {"sdp": "current"},
                source_websocket=new_websocket,
            )
        )
        await asyncio.sleep(0.01)

        self.assertEqual(1, len(target_websocket.sent))
        self.assertEqual({"sdp": "current"}, target_websocket.sent[0]["data"])


if __name__ == "__main__":
    unittest.main()
