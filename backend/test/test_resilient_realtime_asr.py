"""Unit tests for the provider-independent resilient realtime ASR session."""

from __future__ import annotations

import importlib.util
import threading
import time
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "services" / "resilient_realtime_asr.py"
SPEC = importlib.util.spec_from_file_location("resilient_realtime_asr", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"cannot load realtime ASR module from {MODULE_PATH}")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
ResilientRealtimeASRSession = MODULE.ResilientRealtimeASRSession


def _wait_for(predicate, *, timeout: float = 1.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not met before timeout")


class _RecordingConversation:
    def __init__(
        self,
        *,
        connect_gate: threading.Event | None = None,
        fail_connect: bool = False,
        fail_update: bool = False,
        fail_first_append: bool = False,
        append_gate: threading.Event | None = None,
        **kwargs,
    ) -> None:
        self.constructor_kwargs = kwargs
        self.connect_gate = connect_gate
        self.fail_connect = fail_connect
        self.fail_update = fail_update
        self.fail_first_append = fail_first_append
        self.append_gate = append_gate
        self.connect_started = threading.Event()
        self.updated = threading.Event()
        self.append_started = threading.Event()
        self.received: list[str] = []
        self.update_kwargs = None
        self.end_calls = 0
        self.close_calls = 0

    def connect(self) -> None:
        self.connect_started.set()
        if self.connect_gate is not None:
            self.connect_gate.wait(timeout=1.0)
        if self.fail_connect:
            raise RuntimeError("connect failed")

    def update_session(self, **kwargs) -> None:
        self.update_kwargs = kwargs
        if self.fail_update:
            raise RuntimeError("update failed")
        self.updated.set()

    def append_audio(self, audio: str) -> None:
        self.append_started.set()
        if self.append_gate is not None:
            self.append_gate.wait(timeout=1.0)
        if self.fail_first_append:
            self.fail_first_append = False
            raise RuntimeError("stream dropped")
        self.received.append(audio)

    def end_session(self) -> None:
        self.end_calls += 1

    def close(self) -> None:
        self.close_calls += 1


class ResilientRealtimeASRSessionTests(unittest.TestCase):
    def test_start_is_nonblocking_and_startup_audio_is_flushed_in_fifo_order(self):
        connect_gate = threading.Event()
        conversation = _RecordingConversation(connect_gate=connect_gate)

        def factory(**kwargs):
            conversation.constructor_kwargs.update(kwargs)
            return conversation

        session = ResilientRealtimeASRSession(
            conversation_factory=factory,
            conversation_kwargs={"model": "test-model"},
            session_kwargs={"sample_rate": 16_000},
            reconnect_base_delay=0,
        )
        self.addCleanup(session.close)

        started_at = time.monotonic()
        session.start()
        elapsed = time.monotonic() - started_at

        self.assertLess(elapsed, 0.05)
        self.assertTrue(session.worker_is_daemon)
        self.assertTrue(conversation.connect_started.wait(timeout=0.5))
        self.assertTrue(session.append_audio("chunk-1"))
        self.assertTrue(session.append_audio("chunk-2"))
        self.assertTrue(session.append_audio("chunk-3"))

        connect_gate.set()
        _wait_for(lambda: conversation.received == ["chunk-1", "chunk-2", "chunk-3"])

        self.assertEqual({"model": "test-model"}, conversation.constructor_kwargs)
        self.assertEqual({"sample_rate": 16_000}, conversation.update_kwargs)

    def test_full_startup_buffer_discards_oldest_chunk_and_reports_degradation(self):
        connect_gate = threading.Event()
        conversation = _RecordingConversation(connect_gate=connect_gate)
        statuses: list[tuple[str, dict]] = []
        session = ResilientRealtimeASRSession(
            conversation_factory=lambda **_kwargs: conversation,
            max_buffer_chunks=3,
            reconnect_base_delay=0,
            status_callback=lambda status, details: statuses.append((status, details)),
        )
        self.addCleanup(session.close)

        session.start()
        self.assertTrue(conversation.connect_started.wait(timeout=0.5))
        for chunk in ("chunk-1", "chunk-2", "chunk-3", "chunk-4"):
            self.assertTrue(session.append_audio(chunk))

        connect_gate.set()
        _wait_for(lambda: len(conversation.received) == 3)

        self.assertEqual(["chunk-2", "chunk-3", "chunk-4"], conversation.received)
        overflow = [details for status, details in statuses if status == "buffer_overflow"]
        self.assertEqual(1, len(overflow))
        self.assertEqual(1, overflow[0]["dropped_chunks"])

    def test_failed_append_reconnects_without_losing_or_reordering_pending_chunk(self):
        first = _RecordingConversation(fail_first_append=True)
        second = _RecordingConversation()
        conversations = iter((first, second))
        session = ResilientRealtimeASRSession(
            conversation_factory=lambda **_kwargs: next(conversations),
            max_reconnect_attempts=2,
            reconnect_base_delay=0,
        )
        self.addCleanup(session.close)

        session.start()
        self.assertTrue(first.updated.wait(timeout=0.5))
        self.assertTrue(session.append_audio("chunk-1"))
        self.assertTrue(session.append_audio("chunk-2"))
        _wait_for(lambda: second.received == ["chunk-1", "chunk-2"])

        self.assertEqual([], first.received)
        self.assertEqual(1, first.end_calls)
        self.assertEqual(1, first.close_calls)

    def test_connect_and_update_errors_are_contained_and_retried(self):
        first = _RecordingConversation(fail_connect=True)
        second = _RecordingConversation(fail_update=True)
        third = _RecordingConversation()
        conversations = iter((first, second, third))
        session = ResilientRealtimeASRSession(
            conversation_factory=lambda **_kwargs: next(conversations),
            max_reconnect_attempts=2,
            reconnect_base_delay=0,
        )
        self.addCleanup(session.close)

        session.start()
        self.assertTrue(session.append_audio("pcm"))
        _wait_for(lambda: third.received == ["pcm"])

        self.assertEqual(1, first.close_calls)
        self.assertEqual(1, second.close_calls)

    def test_reconnect_budget_is_bounded_and_pending_audio_is_retained(self):
        attempts = []
        statuses: list[tuple[str, dict]] = []

        def factory(**_kwargs):
            conversation = _RecordingConversation(fail_connect=True)
            attempts.append(conversation)
            return conversation

        session = ResilientRealtimeASRSession(
            conversation_factory=factory,
            max_reconnect_attempts=2,
            reconnect_base_delay=0,
            status_callback=lambda status, details: statuses.append((status, details)),
        )
        self.addCleanup(session.close)

        self.assertTrue(session.append_audio("pending"))
        session.start()
        _wait_for(lambda: any(status == "reconnect_exhausted" for status, _ in statuses))

        self.assertEqual(3, len(attempts))
        self.assertEqual(1, session.buffered_chunk_count)
        time.sleep(0.03)
        self.assertEqual(3, len(attempts), "worker retried past its configured budget")

    def test_default_retries_for_session_lifetime_instead_of_silently_dying(self):
        attempts = []
        recovered = _RecordingConversation()

        def factory(**_kwargs):
            if len(attempts) < 7:
                conversation = _RecordingConversation(fail_connect=True)
            else:
                conversation = recovered
            attempts.append(conversation)
            return conversation

        session = ResilientRealtimeASRSession(
            conversation_factory=factory,
            reconnect_base_delay=0,
        )
        self.addCleanup(session.close)

        self.assertTrue(session.append_audio("survives-long-outage"))
        session.start()
        _wait_for(lambda: recovered.received == ["survives-long-outage"])

        self.assertEqual(8, len(attempts))

    def test_close_is_nonblocking_while_provider_append_is_stuck(self):
        append_gate = threading.Event()
        conversation = _RecordingConversation(append_gate=append_gate)
        session = ResilientRealtimeASRSession(
            conversation_factory=lambda **_kwargs: conversation,
            reconnect_base_delay=0,
        )
        session.start()
        self.assertTrue(conversation.updated.wait(timeout=0.5))
        self.assertTrue(session.append_audio("pcm"))
        self.assertTrue(conversation.append_started.wait(timeout=0.5))

        started_at = time.monotonic()
        session.close()
        elapsed = time.monotonic() - started_at

        self.assertLess(elapsed, 0.05)
        self.assertEqual(0, session.buffered_chunk_count)
        append_gate.set()
        _wait_for(lambda: not session.is_running)
        self.assertEqual(1, conversation.end_calls)
        self.assertEqual(1, conversation.close_calls)

    def test_end_session_and_close_are_idempotent_and_never_raise(self):
        conversation = _RecordingConversation()
        session = ResilientRealtimeASRSession(
            conversation_factory=lambda **_kwargs: conversation,
            reconnect_base_delay=0,
        )
        session.start()
        self.assertTrue(conversation.updated.wait(timeout=0.5))

        session.end_session()
        session.end_session()
        session.close()
        session.close()

        _wait_for(lambda: not session.is_running)
        self.assertEqual(1, conversation.end_calls)
        self.assertEqual(1, conversation.close_calls)
        self.assertFalse(session.append_audio("after-close"))


if __name__ == "__main__":
    unittest.main()
