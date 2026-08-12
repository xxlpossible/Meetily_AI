"""Deterministic regressions for realtime meeting startup and ASR isolation.

The harness executes the real ``_meeting_websocket_loop`` function body from
``app/api/v1/meeting.py`` with provider/DB/WebSocket fakes. Loading only the
function AST keeps the loop fast and prevents test collection from opening
real database or DashScope connections.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import importlib.util
import json
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


MEETING_MODULE = Path(__file__).parents[1] / "app" / "api" / "v1" / "meeting.py"
CALLBACK_MODULE = Path(__file__).parents[1] / "services" / "meeting_callback.py"
ASR_MODULE = Path(__file__).parents[1] / "services" / "resilient_realtime_asr.py"
ASR_SPEC = importlib.util.spec_from_file_location("realtime_meeting_repro_asr", ASR_MODULE)
ASR_RUNTIME = importlib.util.module_from_spec(ASR_SPEC)
sys.modules[ASR_SPEC.name] = ASR_RUNTIME
ASR_SPEC.loader.exec_module(ASR_RUNTIME)
AUDIO_PROTOCOL_MODULE = Path(__file__).parents[1] / "services" / "audio_frame_protocol.py"
AUDIO_PROTOCOL_SPEC = importlib.util.spec_from_file_location(
    "realtime_meeting_audio_protocol", AUDIO_PROTOCOL_MODULE
)
AUDIO_PROTOCOL_RUNTIME = importlib.util.module_from_spec(AUDIO_PROTOCOL_SPEC)
AUDIO_PROTOCOL_SPEC.loader.exec_module(AUDIO_PROTOCOL_RUNTIME)
MEETING_SERVICE_MODULE = Path(__file__).parents[1] / "services" / "meeting_service.py"
MEETING_SERVICE_SPEC = importlib.util.spec_from_file_location(
    "realtime_meeting_manager_integration", MEETING_SERVICE_MODULE
)
MEETING_SERVICE_RUNTIME = importlib.util.module_from_spec(MEETING_SERVICE_SPEC)
sys.modules[MEETING_SERVICE_SPEC.name] = MEETING_SERVICE_RUNTIME
MEETING_SERVICE_SPEC.loader.exec_module(MEETING_SERVICE_RUNTIME)


class _Logger:
    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


class _WebSocketDisconnect(Exception):
    pass


class _TranscriptionParams:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _FakeWebSocket:
    def __init__(self, messages, *, receive_delay=0):
        self.messages = list(messages)
        self.sent = []
        self.closed = []
        self.receive_delay = receive_delay

    async def receive(self):
        if self.receive_delay:
            await asyncio.sleep(self.receive_delay)
        if self.messages:
            message = self.messages.pop(0)
            if "_delay" in message:
                await asyncio.sleep(message["_delay"])
                return await self.receive()
            return message
        return {"type": "websocket.disconnect"}

    async def send_json(self, message):
        self.sent.append(message)

    async def close(self, code):
        self.closed.append(code)


class _FakeManager:
    def __init__(self, events):
        self.events = events
        self.routed_signals = []
        self.recorded_audio = []
        self.removed = False
        self.conversation = None

    def get_room(self, _meeting_id):
        return SimpleNamespace(started_at=time.time())

    def create_room(self, meeting_id):
        return self.get_room(meeting_id)

    def get_state_snapshot(self, _meeting_id, **_kwargs):
        return {
            "type": "meeting_state",
            "started_at": time.time(),
            "elapsed_seconds": 0,
            "transcripts": [],
            "has_more_transcripts": False,
        }

    def add_participant(self, **kwargs):
        self.conversation = kwargs["conversation"]
        self.events.append("participant_added")

    def get_participants(self, _meeting_id):
        return [{"id": 1, "name": "A", "avatar": None}]

    def broadcast_participant_event(self, *_args, **_kwargs):
        self.events.append("participant_broadcast")

    def route_signal(self, *args, **kwargs):
        self.routed_signals.append((args, kwargs))

    def write_audio_chunk(self, *args, **kwargs):
        self.recorded_audio.append((args, kwargs))
        self.events.append("audio_recorded")
        return True

    def remove_participant(self, *_args, **_kwargs):
        self.removed = True
        if self.conversation is not None:
            self.conversation.close()
        return object(), False


class _TranscriptHistory:
    def __init__(self):
        self.messages = []

    def append_final(self, _meeting_id, message):
        stored = {**message, "sequence": len(self.messages) + 1}
        self.messages.append(stored)
        return stored

    def latest(self, _meeting_id):
        return list(self.messages[-200:])

    def since(self, _meeting_id, *, after_sequence):
        items = [
            message for message in self.messages
            if message["sequence"] > after_sequence
        ]
        return SimpleNamespace(items=items[-200:], has_more=len(items) > 200)


def _load_loop(conversation_factory, manager, *, user_id=1, username="A"):
    source = MEETING_MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MEETING_MODULE))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_meeting_websocket_loop"
    )
    isolated_module = ast.Module(body=[function], type_ignores=[])
    ast.fix_missing_locations(isolated_module)

    user = SimpleNamespace(id=user_id, username=username, avatar=None)
    meeting = SimpleNamespace(status=1)
    namespace = {
        "asyncio": asyncio,
        "base64": base64,
        "json": json,
        "time": time,
        "UserDao": SimpleNamespace(get_by_id=lambda _user_id: user),
        "MeetingDao": SimpleNamespace(get_by_id=lambda **_kwargs: meeting, add_participant=lambda *_args: None),
        "MeetingStatus": SimpleNamespace(ACTIVE=SimpleNamespace(value=1)),
        "MeetingCallback": lambda **_kwargs: object(),
        "settings": SimpleNamespace(
            get_dashscope_config=lambda: {"workspace_id": "", "api_key": "test-key"}
        ),
        "OmniRealtimeConversation": conversation_factory,
        "ResilientRealtimeASRSession": ASR_RUNTIME.ResilientRealtimeASRSession,
        "MultiModality": SimpleNamespace(TEXT="text"),
        "TranscriptionParams": _TranscriptionParams,
        "meeting_manager": manager,
        "WebSocketDisconnect": _WebSocketDisconnect,
        "logger": _Logger(),
        "auto_end_meeting": lambda _meeting_id: None,
        "MAX_MEETING_PCM_FRAME_BYTES": 64 * 1024,
        "MEETING_AUTO_END_GRACE_SECONDS": 10.0,
        "decode_meeting_pcm_frame": AUDIO_PROTOCOL_RUNTIME.decode_meeting_pcm_frame,
    }
    exec(compile(isolated_module, str(MEETING_MODULE), "exec"), namespace)
    return namespace["_meeting_websocket_loop"]


def _load_transcript_history_endpoint(manager):
    source = MEETING_MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MEETING_MODULE))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "get_meeting_transcript_history"
    )
    function.decorator_list = []
    isolated_module = ast.Module(body=[function], type_ignores=[])
    ast.fix_missing_locations(isolated_module)
    active_meeting = SimpleNamespace(status=1)
    namespace = {
        "asyncio": asyncio,
        "MeetingDao": SimpleNamespace(get_by_id=lambda **_kwargs: active_meeting),
        "MeetingStatus": SimpleNamespace(ACTIVE=SimpleNamespace(value=1)),
        "meeting_manager": manager,
        "HTTPException": RuntimeError,
        "Query": lambda default, **_kwargs: default,
        "Depends": lambda dependency: dependency,
        "get_current_user": object(),
        "User": object,
        "resp_200": lambda data: {"data": data},
    }
    exec(compile(isolated_module, str(MEETING_MODULE), "exec"), namespace)
    return namespace["get_meeting_transcript_history"]


def _load_end_meeting_executor(manager, transcription_dao):
    source = MEETING_MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MEETING_MODULE))
    names = {"_execute_end_meeting", "_get_realtime_transcript"}
    functions = [
        node
        for node in tree.body
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
        and node.name in names
    ]
    isolated_module = ast.Module(body=functions, type_ignores=[])
    ast.fix_missing_locations(isolated_module)
    namespace = {
        "asyncio": asyncio,
        "uuid": SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="task-id")),
        "logger": _Logger(),
        "meeting_manager": manager,
        "TranscriptionDao": transcription_dao,
        "Transcription": lambda **kwargs: SimpleNamespace(**kwargs),
        "Status": SimpleNamespace(COMPLETE=SimpleNamespace(value=1)),
        "Delete": SimpleNamespace(NOT=SimpleNamespace(value=0)),
        "MeetingDao": SimpleNamespace(
            update_status=lambda *_args: None,
            update_task_id=lambda *_args: None,
        ),
        "MeetingStatus": SimpleNamespace(FINISH=SimpleNamespace(value=2)),
        "_cleanup_pcm_files": lambda *_args: None,
        "_store_realtime_vectors": lambda *_args: None,
    }
    exec(compile(isolated_module, str(MEETING_MODULE), "exec"), namespace)
    return namespace["_execute_end_meeting"]


class RealtimeMeetingReproTests(unittest.IsolatedAsyncioTestCase):
    async def test_end_persists_complete_redis_history_then_deletes_it(self):
        events = []

        class Manager:
            def get_all_transcript_lines(self, meeting_id):
                events.append(("read", meeting_id))
                return ["line-1", "line-2", "line-3"]

            def delete_transcript_history(self, meeting_id):
                events.append(("delete", meeting_id))

        class Dao:
            @staticmethod
            def add(transcription):
                events.append(("db", transcription.realtime_asr_text))

        executor = _load_end_meeting_executor(Manager(), Dao)
        meeting = SimpleNamespace(
            need_summary=False,
            meeting_name="long meeting",
            user_ids=[1, 2],
        )

        task_id = await executor("meeting-end", [], meeting)

        self.assertEqual("task-id", task_id)
        self.assertEqual(
            [
                ("read", "meeting-end"),
                ("db", ["line-1", "line-2", "line-3"]),
                ("delete", "meeting-end"),
            ],
            events,
        )

    async def test_end_keeps_redis_history_when_mysql_insert_fails(self):
        events = []

        class Manager:
            def get_all_transcript_lines(self, _meeting_id):
                return ["line-1"]

            def delete_transcript_history(self, meeting_id):
                events.append(("delete", meeting_id))

        class Dao:
            @staticmethod
            def add(_transcription):
                raise RuntimeError("mysql unavailable")

        executor = _load_end_meeting_executor(Manager(), Dao)
        meeting = SimpleNamespace(
            need_summary=False,
            meeting_name="long meeting",
            user_ids=[1],
        )

        with self.assertRaisesRegex(RuntimeError, "mysql unavailable"):
            await executor("meeting-end", [], meeting)

        self.assertEqual([], events)

    async def test_end_aborts_before_mysql_when_redis_history_read_fails(self):
        events = []

        class Manager:
            def get_all_transcript_lines(self, _meeting_id):
                raise ConnectionError("redis unavailable")

            def delete_transcript_history(self, meeting_id):
                events.append(("delete", meeting_id))

        class Dao:
            @staticmethod
            def add(_transcription):
                events.append(("db", None))

        executor = _load_end_meeting_executor(Manager(), Dao)
        meeting = SimpleNamespace(
            need_summary=False,
            meeting_name="long meeting",
            user_ids=[1],
        )

        with self.assertRaisesRegex(ConnectionError, "redis unavailable"):
            await executor("meeting-end", [], meeting)

        self.assertEqual([], events)

    async def test_history_endpoint_returns_the_requested_older_page(self):
        class Manager:
            def get_transcript_page(self, meeting_id, *, before_sequence, limit):
                self.request = (meeting_id, before_sequence, limit)
                return SimpleNamespace(
                    items=[{"sequence": 51}, {"sequence": 250}],
                    has_more=True,
                )

        manager = Manager()
        endpoint = _load_transcript_history_endpoint(manager)

        response = await endpoint(
            "meeting-pages",
            before_sequence=251,
            limit=200,
            current_user=SimpleNamespace(id=7),
        )

        self.assertEqual(("meeting-pages", 251, 200), manager.request)
        self.assertEqual(
            {
                "items": [{"sequence": 51}, {"sequence": 250}],
                "has_more": True,
            },
            response["data"],
        )

    async def test_join_and_rejoin_receive_shared_clock_and_completed_transcripts(self):
        class RecordingConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                pass

            def update_session(self, **_kwargs):
                pass

            def append_audio(self, _audio):
                pass

            def end_session(self):
                pass

            def close(self):
                pass

        manager = MEETING_SERVICE_RUNTIME.MeetingManager()
        manager._rooms.clear()
        manager.set_transcript_history_store(_TranscriptHistory())
        with tempfile.TemporaryDirectory() as temp_dir:
            original_audio_dir = MEETING_SERVICE_RUNTIME.AUDIO_DIR
            MEETING_SERVICE_RUNTIME.AUDIO_DIR = temp_dir
            try:
                first_socket = _FakeWebSocket([])
                manager.add_participant(
                    "meeting-shared-state",
                    first_socket,
                    1,
                    "A",
                    RecordingConversation(),
                    asyncio.get_running_loop(),
                )
                room = manager.get_room("meeting-shared-state")
                room.started_at = time.time() - 90
                shared_started_at = room.started_at
                manager.broadcast_transcript(
                    "meeting-shared-state",
                    1,
                    "A",
                    "已经讨论过的内容",
                    is_final=True,
                )

                loop = _load_loop(
                    RecordingConversation,
                    manager,
                    user_id=2,
                    username="B",
                )
                join_socket = _FakeWebSocket(
                    [{"type": "websocket.disconnect"}], receive_delay=0.02
                )
                await loop(join_socket, "meeting-shared-state", {"user_id": 2})

                rejoin_socket = _FakeWebSocket(
                    [{"type": "websocket.disconnect"}], receive_delay=0.02
                )
                await loop(rejoin_socket, "meeting-shared-state", {"user_id": 2})
            finally:
                manager.end_meeting("meeting-shared-state")
                manager._rooms.clear()
                MEETING_SERVICE_RUNTIME.AUDIO_DIR = original_audio_dir

        for websocket in (join_socket, rejoin_socket):
            state = next(
                message
                for message in websocket.sent
                if message["type"] == "meeting_state"
            )
            self.assertEqual(shared_started_at, state["started_at"])
            self.assertIn(state["elapsed_seconds"], range(89, 92))
            self.assertEqual(1, len(state["transcripts"]))
            transcript = state["transcripts"][0]
            self.assertEqual(1, transcript["sequence"])
            self.assertEqual(1, transcript["speaker_id"])
            self.assertEqual("A", transcript["speaker_name"])
            self.assertEqual("已经讨论过的内容", transcript["text"])
            self.assertTrue(transcript["is_final"])
            self.assertIn(transcript["elapsed_seconds"], range(89, 92))

    async def test_rejoin_after_sequence_receives_only_missed_final_transcripts(self):
        class RecordingConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                pass

            def update_session(self, **_kwargs):
                pass

            def end_session(self):
                pass

            def close(self):
                pass

        manager = MEETING_SERVICE_RUNTIME.MeetingManager()
        manager._rooms.clear()
        manager.set_transcript_history_store(_TranscriptHistory())
        with tempfile.TemporaryDirectory() as temp_dir:
            original_audio_dir = MEETING_SERVICE_RUNTIME.AUDIO_DIR
            MEETING_SERVICE_RUNTIME.AUDIO_DIR = temp_dir
            try:
                manager.create_room("meeting-incremental")
                for number in range(1, 4):
                    manager.broadcast_transcript(
                        "meeting-incremental",
                        1,
                        "A",
                        f"line-{number}",
                        is_final=True,
                    )
                loop = _load_loop(
                    RecordingConversation,
                    manager,
                    user_id=2,
                    username="B",
                )
                websocket = _FakeWebSocket(
                    [{"type": "websocket.disconnect"}], receive_delay=0.02
                )

                await loop(
                    websocket,
                    "meeting-incremental",
                    {"user_id": 2},
                    last_sequence=2,
                )
            finally:
                manager.end_meeting("meeting-incremental")
                manager._rooms.clear()
                MEETING_SERVICE_RUNTIME.AUDIO_DIR = original_audio_dir

        state = next(message for message in websocket.sent if message["type"] == "meeting_state")
        self.assertEqual([3], [item["sequence"] for item in state["transcripts"]])
        self.assertFalse(state["has_more_transcripts"])

    async def test_websocket_frames_produce_a_positioned_pcm_recording(self):
        class RecordingConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                pass

            def update_session(self, **_kwargs):
                pass

            def append_audio(self, _audio):
                pass

            def end_session(self):
                pass

            def close(self):
                pass

        capture_session_id = b"capture-session!"
        first_pcm = struct.pack("<4h", 1, 1, 1, 1)
        second_pcm = struct.pack("<4h", 2, 2, 2, 2)
        first = struct.pack("<4s16sQ", b"MPC1", capture_session_id, 0) + first_pcm
        second = struct.pack("<4s16sQ", b"MPC1", capture_session_id, 8) + second_pcm

        manager = MEETING_SERVICE_RUNTIME.MeetingManager()
        manager._rooms.clear()
        with tempfile.TemporaryDirectory() as temp_dir:
            original_audio_dir = MEETING_SERVICE_RUNTIME.AUDIO_DIR
            MEETING_SERVICE_RUNTIME.AUDIO_DIR = temp_dir
            try:
                loop = _load_loop(RecordingConversation, manager)
                websocket = _FakeWebSocket([
                    {"type": "websocket.receive", "bytes": first},
                    {"type": "websocket.receive", "bytes": second},
                    {"_delay": 0.05},
                    {"type": "websocket.disconnect"},
                ])

                await loop(websocket, "meeting-integration", {"user_id": 1})
                recordings = manager.end_meeting("meeting-integration")
                with open(recordings[0]["audio_file_path"], "rb") as audio_file:
                    samples = struct.unpack("<12h", audio_file.read())
            finally:
                manager._rooms.clear()
                MEETING_SERVICE_RUNTIME.AUDIO_DIR = original_audio_dir

        self.assertEqual(
            (1, 1, 1, 1, 0, 0, 0, 0, 2, 2, 2, 2),
            samples,
        )

    async def test_positioned_pcm_frame_is_decoded_for_asr_and_recording(self):
        events = []
        received_audio = []

        class RecordingConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                pass

            def update_session(self, **_kwargs):
                pass

            def append_audio(self, audio):
                received_audio.append(base64.b64decode(audio))

            def end_session(self):
                pass

            def close(self):
                pass

        capture_session_id = b"capture-session!"
        pcm = struct.pack("<2h", 123, -456)
        encoded = struct.pack("<4s16sQ", b"MPC1", capture_session_id, 8192) + pcm
        manager = _FakeManager(events)
        loop = _load_loop(RecordingConversation, manager)
        websocket = _FakeWebSocket([
            {"type": "websocket.receive", "bytes": encoded},
            {"_delay": 0.05},
            {"type": "websocket.disconnect"},
        ])

        await loop(websocket, "meeting-1", {"user_id": 1})

        self.assertEqual([pcm], received_audio)
        args, kwargs = manager.recorded_audio[0]
        self.assertEqual(pcm, args[2])
        self.assertEqual(capture_session_id, kwargs["capture_session_id"])
        self.assertEqual(8192, kwargs["start_sample"])

    async def test_participant_is_signal_ready_before_slow_asr_connect_finishes(self):
        events = []

        class SlowConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                events.append("connect_started")
                time.sleep(0.08)
                events.append("connect_finished")

            def update_session(self, **_kwargs):
                events.append("session_updated")

        manager = _FakeManager(events)
        loop = _load_loop(SlowConversation, manager)
        websocket = _FakeWebSocket(
            [{"type": "websocket.disconnect"}], receive_delay=0.12
        )

        await loop(websocket, "meeting-1", {"user_id": 1})

        self.assertLess(
            events.index("participant_added"),
            events.index("connect_finished"),
            f"WebRTC signaling was gated by ASR startup: events={events}",
        )

    async def test_asr_append_failure_does_not_kill_signaling_socket(self):
        events = []

        class FailingConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                pass

            def update_session(self, **_kwargs):
                pass

            def append_audio(self, _audio):
                raise RuntimeError("provider stream dropped")

            def end_session(self):
                pass

            def close(self):
                pass

        manager = _FakeManager(events)
        loop = _load_loop(FailingConversation, manager)
        websocket = _FakeWebSocket(
            [
                {"type": "websocket.receive", "bytes": b"pcm!"},
                {"_delay": 0.05},
                {
                    "type": "websocket.receive",
                    "text": json.dumps(
                        {"to_user_id": 2, "signal_type": "offer", "data": {"sdp": "x"}}
                    ),
                },
                {"type": "websocket.disconnect"},
            ]
        )

        await loop(websocket, "meeting-1", {"user_id": 1})

        self.assertEqual(
            1,
            len(manager.routed_signals),
            "A provider-side ASR error tore down the shared signaling socket",
        )

    async def test_oversized_and_odd_pcm_frames_never_reach_asr_or_recording(self):
        events = []
        received_audio = []

        class RecordingConversation:
            def __init__(self, **_kwargs):
                pass

            def connect(self):
                pass

            def update_session(self, **_kwargs):
                pass

            def append_audio(self, audio):
                received_audio.append(base64.b64decode(audio))

            def end_session(self):
                pass

            def close(self):
                pass

        manager = _FakeManager(events)
        loop = _load_loop(RecordingConversation, manager)
        valid_pcm = b"\x00\x00\x01\x00"
        websocket = _FakeWebSocket(
            [
                {
                    "type": "websocket.receive",
                    "bytes": b"x" * ((64 * 1024) + 2),
                },
                {"type": "websocket.receive", "bytes": b"odd"},
                {"type": "websocket.receive", "bytes": valid_pcm},
                {"_delay": 0.05},
                {"type": "websocket.disconnect"},
            ]
        )

        await loop(websocket, "meeting-1", {"user_id": 1})

        self.assertEqual([valid_pcm], received_audio)
        self.assertEqual(1, events.count("audio_recorded"))


def _load_meeting_callback_class():
    source = CALLBACK_MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(CALLBACK_MODULE))
    callback_class = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "MeetingCallback"
    )
    isolated_module = ast.Module(body=[callback_class], type_ignores=[])
    ast.fix_missing_locations(isolated_module)
    namespace = {
        "json": json,
        "time": time,
        "OmniRealtimeCallback": object,
        "logger": _Logger(),
    }
    exec(compile(isolated_module, str(CALLBACK_MODULE), "exec"), namespace)
    return namespace["MeetingCallback"]


class MeetingCallbackIdentityTests(unittest.TestCase):
    def test_replaced_websocket_cannot_broadcast_late_provider_events(self):
        old_websocket = object()
        new_websocket = object()

        class Manager:
            def __init__(self):
                self.current_websocket = new_websocket
                self.transcripts = []
                self.speech_events = []

            def is_current_connection(self, _meeting_id, _user_id, websocket):
                return websocket is self.current_websocket

            def broadcast_transcript(self, *args, **kwargs):
                self.transcripts.append((args, kwargs))
                return True

            def broadcast_speech_event(self, *args, **kwargs):
                self.speech_events.append((args, kwargs))
                return True

        callback_class = _load_meeting_callback_class()
        manager = Manager()
        old_callback = callback_class(
            manager,
            "meeting-1",
            1,
            "A",
            time.time(),
            old_websocket,
        )
        new_callback = callback_class(
            manager,
            "meeting-1",
            1,
            "A",
            time.time(),
            new_websocket,
        )
        completed = {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "hello",
        }

        old_callback.on_event(completed)
        old_callback.on_event({"type": "input_audio_buffer.speech_started"})
        self.assertEqual([], manager.transcripts)
        self.assertEqual([], manager.speech_events)

        new_callback.on_event({"type": "input_audio_buffer.speech_started"})
        new_callback.on_event(completed)
        self.assertEqual(1, len(manager.transcripts))
        self.assertEqual(1, len(manager.speech_events))
        self.assertIs(
            new_websocket,
            manager.transcripts[0][1]["source_websocket"],
        )

    def test_completed_transcript_carries_speech_start_for_redis_history(self):
        websocket = object()

        class Manager:
            def __init__(self):
                self.transcripts = []

            def is_current_connection(self, *_args):
                return True

            def broadcast_speech_event(self, *_args, **_kwargs):
                return True

            def broadcast_transcript(self, *args, **kwargs):
                self.transcripts.append((args, kwargs))
                return True

        callback_class = _load_meeting_callback_class()
        manager = Manager()
        callback = callback_class(manager, "meeting-1", 1, "A", 100.0, websocket)

        with patch.object(
            time,
            "time",
            side_effect=[161.0, 165.0],
        ):
            callback.on_event({"type": "input_audio_buffer.speech_started"})
            callback.on_event({
                "type": "conversation.item.input_audio_transcription.completed",
                "transcript": "结论",
            })

        self.assertEqual(61.0, manager.transcripts[0][1]["speech_start_seconds"])


if __name__ == "__main__":
    unittest.main()
