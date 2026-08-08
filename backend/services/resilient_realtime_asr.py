"""Provider-independent buffering and recovery for realtime ASR streams.

The provider SDK used by the meeting endpoint is synchronous.  Calling it from
the endpoint's asyncio task makes WebRTC signaling wait for provider startup,
and an SDK exception can tear down the signaling WebSocket.  This adapter owns
all provider calls on one daemon thread.  The request thread only enqueues
already-base64-encoded PCM chunks, so provider latency and failures are kept
outside the meeting's signaling path.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any, Protocol


logger = logging.getLogger(__name__)


class RealtimeASRConversation(Protocol):
    """The small subset of the provider conversation API used by this adapter."""

    def connect(self) -> None: ...

    def update_session(self, **kwargs: Any) -> None: ...

    def append_audio(self, audio: str) -> None: ...

    def end_session(self) -> None: ...

    def close(self) -> None: ...


StatusCallback = Callable[[str, dict[str, Any]], None]
ConversationFactory = Callable[..., RealtimeASRConversation]


class ResilientRealtimeASRSession:
    """Serialize a synchronous realtime-ASR provider behind a bounded buffer.

    ``start`` (and its drop-in alias ``connect``) starts a daemon worker and
    returns without waiting for the provider. ``append_audio`` never invokes
    the provider and therefore cannot surface provider exceptions to its
    caller.

    If the buffer is full, the oldest queued chunk is discarded. This favours
    current speech over replaying stale audio after an outage, while preserving
    FIFO order among retained chunks. One chunk actively being submitted is
    protected so an append failure can put that exact chunk back at the head of
    the queue.

    ``max_reconnect_attempts`` optionally counts retries after the first failed
    provider operation. For example, a value of two permits three total
    attempts. The production default is ``None``: retry for the lifetime of the
    meeting, with delay capped by ``reconnect_max_delay``. A finite budget is
    useful for controlled environments; a caller may explicitly call ``start``
    again after that budget is exhausted and buffered audio is retained.

    Status callbacks receive ``(status, details)`` and are advisory: callback
    failures are contained just like provider failures.
    """

    def __init__(
        self,
        conversation_factory: ConversationFactory,
        *,
        conversation_kwargs: Mapping[str, Any] | None = None,
        session_kwargs: Mapping[str, Any] | None = None,
        status_callback: StatusCallback | None = None,
        max_buffer_chunks: int = 250,
        max_reconnect_attempts: int | None = None,
        reconnect_base_delay: float = 0.25,
        reconnect_max_delay: float = 4.0,
        shutdown_timeout: float = 0.0,
        worker_name: str = "realtime-asr",
    ) -> None:
        if not callable(conversation_factory):
            raise TypeError("conversation_factory must be callable")
        if max_buffer_chunks < 1:
            raise ValueError("max_buffer_chunks must be at least 1")
        if max_reconnect_attempts is not None and max_reconnect_attempts < 0:
            raise ValueError("max_reconnect_attempts cannot be negative")
        if reconnect_base_delay < 0:
            raise ValueError("reconnect_base_delay cannot be negative")
        if reconnect_max_delay < 0:
            raise ValueError("reconnect_max_delay cannot be negative")
        if shutdown_timeout < 0:
            raise ValueError("shutdown_timeout cannot be negative")

        self._conversation_factory = conversation_factory
        self._conversation_kwargs = dict(conversation_kwargs or {})
        self._session_kwargs = dict(session_kwargs or {})
        self._status_callback = status_callback
        self._max_buffer_chunks = max_buffer_chunks
        self._max_reconnect_attempts = max_reconnect_attempts
        self._reconnect_base_delay = reconnect_base_delay
        self._reconnect_max_delay = reconnect_max_delay
        self._shutdown_timeout = shutdown_timeout
        self._worker_name = worker_name

        self._condition = threading.Condition(threading.RLock())
        self._pending: deque[str] = deque()
        self._in_flight: str | None = None
        self._worker: threading.Thread | None = None
        self._active_conversation: RealtimeASRConversation | None = None
        self._connected = False
        self._stop_requested = False
        self._closed = False
        self._dropped_chunks = 0
        self._closed_status_sent = False

    def start(self) -> bool:
        """Start provider initialization on a daemon worker.

        Returns ``True`` when a worker was started and ``False`` when one was
        already running or the session has been closed. It never waits for (or
        calls) the provider.
        """

        with self._condition:
            if self._closed:
                return False
            if self._worker is not None and self._worker.is_alive():
                return False

            self._stop_requested = False
            worker = threading.Thread(
                target=self._run,
                name=self._worker_name,
                daemon=True,
            )
            self._worker = worker
            worker.start()
            return True

    def connect(self) -> bool:
        """Drop-in alias for provider conversations used by existing callers."""

        return self.start()

    def append_audio(self, audio: str) -> bool:
        """Queue one base64 PCM chunk without calling the provider.

        Returns ``False`` only when the session is closed or the sole buffer
        slot is occupied by a chunk already in flight. Provider failures happen
        on the worker and are never raised here.
        """

        overflow_details: dict[str, Any] | None = None
        with self._condition:
            if self._closed or self._stop_requested:
                return False

            buffered = len(self._pending) + (self._in_flight is not None)
            if buffered >= self._max_buffer_chunks:
                if not self._pending:
                    # The only buffered chunk is currently inside an SDK call.
                    # It cannot safely be retracted, so reject the new chunk.
                    self._dropped_chunks += 1
                    overflow_details = self._overflow_details(
                        dropped="incoming",
                        buffered=buffered,
                    )
                    accepted = False
                else:
                    self._pending.popleft()
                    self._dropped_chunks += 1
                    overflow_details = self._overflow_details(
                        dropped="oldest",
                        buffered=buffered,
                    )
                    self._pending.append(audio)
                    self._condition.notify_all()
                    accepted = True
            else:
                self._pending.append(audio)
                self._condition.notify_all()
                accepted = True

        if overflow_details is not None:
            self._emit("buffer_overflow", **overflow_details)
        return accepted

    def end_session(self) -> None:
        """End and close the provider exactly once, without leaking failures."""

        self._shutdown()

    def close(self) -> None:
        """Idempotent alias for full shutdown, compatible with manager cleanup."""

        self._shutdown()

    @property
    def is_running(self) -> bool:
        with self._condition:
            return self._worker is not None and self._worker.is_alive()

    @property
    def is_connected(self) -> bool:
        with self._condition:
            return self._connected

    @property
    def worker_is_daemon(self) -> bool:
        with self._condition:
            return self._worker is not None and self._worker.daemon

    @property
    def buffered_chunk_count(self) -> int:
        with self._condition:
            return len(self._pending) + (self._in_flight is not None)

    @property
    def dropped_chunk_count(self) -> int:
        with self._condition:
            return self._dropped_chunks

    def _run(self) -> None:
        conversation: RealtimeASRConversation | None = None
        consecutive_failures = 0
        retrying_pending_chunk = False

        self._emit("starting")
        try:
            while not self._should_stop():
                if conversation is None:
                    self._emit(
                        "connecting",
                        attempt=consecutive_failures + 1,
                    )
                    candidate: RealtimeASRConversation | None = None
                    try:
                        candidate = self._conversation_factory(
                            **self._conversation_kwargs
                        )
                        candidate.connect()
                        candidate.update_session(**self._session_kwargs)
                    except Exception as exc:
                        self._dispose(candidate)
                        consecutive_failures += 1
                        if not self._schedule_retry(
                            consecutive_failures,
                            phase="connect",
                            error=exc,
                        ):
                            return
                        continue

                    if self._should_stop():
                        self._dispose(candidate)
                        return

                    conversation = candidate
                    with self._condition:
                        self._active_conversation = conversation
                        self._connected = True
                    self._emit("connected")
                    if not retrying_pending_chunk:
                        consecutive_failures = 0

                audio = self._take_next_audio()
                if audio is None:
                    return

                try:
                    conversation.append_audio(audio)
                except Exception as exc:
                    self._restore_in_flight(audio)
                    with self._condition:
                        if self._active_conversation is conversation:
                            self._active_conversation = None
                        self._connected = False
                    self._dispose(conversation)
                    conversation = None
                    retrying_pending_chunk = True
                    consecutive_failures += 1
                    if not self._schedule_retry(
                        consecutive_failures,
                        phase="append",
                        error=exc,
                    ):
                        return
                    continue

                self._complete_in_flight(audio)
                consecutive_failures = 0
                retrying_pending_chunk = False
        except Exception as exc:
            # A malformed provider implementation must not surface on the
            # endpoint thread. Keep a signal for operations without crashing
            # process-level thread exception hooks.
            logger.warning(
                "Realtime ASR worker stopped after internal %s",
                type(exc).__name__,
            )
            self._emit(
                "worker_error",
                error_type=type(exc).__name__,
                message=str(exc),
            )
        finally:
            if self._in_flight is not None:
                self._restore_in_flight(self._in_flight)
            with self._condition:
                if self._active_conversation is conversation:
                    self._active_conversation = None
                self._connected = False
            self._dispose(conversation)
            if self._closed:
                self._emit_closed_once()
            else:
                self._emit("stopped")

    def _take_next_audio(self) -> str | None:
        with self._condition:
            while not self._pending and not self._stop_requested:
                self._condition.wait()
            if self._stop_requested:
                return None
            audio = self._pending.popleft()
            self._in_flight = audio
            return audio

    def _restore_in_flight(self, audio: str) -> None:
        with self._condition:
            if self._in_flight == audio:
                self._in_flight = None
                # Shutdown deliberately discards buffered audio. Do not let an
                # SDK call that failed concurrently resurrect a closed queue.
                if not self._stop_requested:
                    self._pending.appendleft(audio)
                self._condition.notify_all()

    def _complete_in_flight(self, audio: str) -> None:
        with self._condition:
            if self._in_flight == audio:
                self._in_flight = None
                self._condition.notify_all()

    def _schedule_retry(
        self,
        consecutive_failures: int,
        *,
        phase: str,
        error: Exception,
    ) -> bool:
        self._emit(
            "provider_error",
            phase=phase,
            failure=consecutive_failures,
            error_type=type(error).__name__,
            message=str(error),
        )
        if (
            self._max_reconnect_attempts is not None
            and consecutive_failures > self._max_reconnect_attempts
        ):
            self._emit(
                "reconnect_exhausted",
                phase=phase,
                failures=consecutive_failures,
            )
            return False

        # Once the cap is reached there is no reason to keep constructing huge
        # integers for a long-lived outage.
        exponent = min(consecutive_failures - 1, 30)
        delay = min(
            self._reconnect_max_delay,
            self._reconnect_base_delay * (2**exponent),
        )
        self._emit(
            "reconnecting",
            phase=phase,
            retry=consecutive_failures,
            delay=delay,
        )
        return self._wait_for_retry(delay)

    def _wait_for_retry(self, delay: float) -> bool:
        deadline = time.monotonic() + delay
        with self._condition:
            while not self._stop_requested:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                self._condition.wait(timeout=remaining)
            return False

    def _should_stop(self) -> bool:
        with self._condition:
            return self._stop_requested

    def _shutdown(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._stop_requested = True
            self._pending.clear()
            self._in_flight = None
            worker = self._worker
            self._condition.notify_all()

        self._emit("closing")
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=self._shutdown_timeout)
        if worker is None or not worker.is_alive():
            self._emit_closed_once()

    def _dispose(self, conversation: RealtimeASRConversation | None) -> None:
        if conversation is None:
            return
        try:
            conversation.end_session()
        except Exception as exc:
            self._emit(
                "provider_cleanup_error",
                operation="end_session",
                error_type=type(exc).__name__,
                message=str(exc),
            )
        try:
            conversation.close()
        except Exception as exc:
            self._emit(
                "provider_cleanup_error",
                operation="close",
                error_type=type(exc).__name__,
                message=str(exc),
            )

    def _overflow_details(self, *, dropped: str, buffered: int) -> dict[str, Any]:
        return {
            "dropped": dropped,
            "dropped_chunks": self._dropped_chunks,
            "buffered_chunks": buffered,
            "max_buffer_chunks": self._max_buffer_chunks,
        }

    def _emit_closed_once(self) -> None:
        with self._condition:
            if self._closed_status_sent:
                return
            self._closed_status_sent = True
        self._emit("closed")

    def _emit(self, status: str, **details: Any) -> None:
        callback = self._status_callback
        if callback is None:
            return
        try:
            callback(status, details)
        except Exception as exc:
            logger.warning(
                "Realtime ASR status callback failed with %s",
                type(exc).__name__,
            )


__all__ = [
    "ConversationFactory",
    "RealtimeASRConversation",
    "ResilientRealtimeASRSession",
    "StatusCallback",
]
