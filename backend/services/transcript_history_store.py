"""Redis-backed durable history for completed realtime meeting transcripts."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol


class RedisTranscriptCommands(Protocol):
    def eval(self, script: str, numkeys: int, *keys_and_args): ...
    def zrange(self, key: str, start: int, end: int): ...
    def zrevrangebyscore(
        self, key: str, maximum, minimum, *, start: int, num: int
    ): ...
    def delete(self, *keys: str): ...


APPEND_FINAL_LUA = """
local existing_sequence = redis.call('HGET', KEYS[3], ARGV[3])
if existing_sequence then
    local existing = redis.call(
        'ZRANGEBYSCORE', KEYS[2], existing_sequence, existing_sequence, 'LIMIT', 0, 1
    )
    if existing[1] then
        return existing[1]
    end
end
local sequence = redis.call('INCR', KEYS[1])
local message = cjson.decode(ARGV[1])
message['sequence'] = sequence
local encoded = cjson.encode(message)
redis.call('ZADD', KEYS[2], sequence, encoded)
redis.call('HSET', KEYS[3], ARGV[3], sequence)
redis.call('EXPIRE', KEYS[1], ARGV[2])
redis.call('EXPIRE', KEYS[2], ARGV[2])
redis.call('EXPIRE', KEYS[3], ARGV[2])
return encoded
"""


@dataclass(frozen=True)
class TranscriptPage:
    items: list[dict[str, Any]]
    has_more: bool


class TranscriptHistoryStore:
    """Store every final transcript in Redis and expose bounded read windows."""

    def __init__(
        self,
        redis: RedisTranscriptCommands,
        *,
        window_size: int = 200,
        ttl_seconds: int = 7 * 24 * 3600,
        retry_attempts: int = 3,
        retry_delays: tuple[float, ...] = (0.05, 0.2),
        sleep=time.sleep,
    ):
        if window_size <= 0:
            raise ValueError("window_size must be positive")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        if retry_attempts <= 0:
            raise ValueError("retry_attempts must be positive")
        self._redis = redis
        self.window_size = window_size
        self.ttl_seconds = ttl_seconds
        self.retry_attempts = retry_attempts
        self.retry_delays = retry_delays
        self._sleep = sleep

    @staticmethod
    def _keys(meeting_id: str) -> tuple[str, str, str]:
        # Hash tags keep all keys in the same Redis Cluster slot for Lua.
        tag = f"{{{meeting_id}}}"
        return (
            f"meeting:transcripts:{tag}:sequence",
            f"meeting:transcripts:{tag}:history",
            f"meeting:transcripts:{tag}:dedupe",
        )

    @staticmethod
    def _decode(value: bytes | str) -> dict[str, Any]:
        if isinstance(value, bytes):
            value = value.decode("utf-8")
        return json.loads(value)

    def append_final(self, meeting_id: str, message: dict[str, Any]) -> dict[str, Any]:
        sequence_key, history_key, dedupe_key = self._keys(meeting_id)
        payload = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        append_token = uuid.uuid4().hex
        for attempt in range(self.retry_attempts):
            try:
                stored = self._redis.eval(
                    APPEND_FINAL_LUA,
                    3,
                    sequence_key,
                    history_key,
                    dedupe_key,
                    payload,
                    self.ttl_seconds,
                    append_token,
                )
                return self._decode(stored)
            except Exception:
                if attempt + 1 >= self.retry_attempts:
                    raise
                delay_index = min(attempt, len(self.retry_delays) - 1)
                delay = self.retry_delays[delay_index] if self.retry_delays else 0
                self._sleep(max(0, delay))
        raise RuntimeError("unreachable transcript append retry state")

    def latest(self, meeting_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        _, history_key, _ = self._keys(meeting_id)
        size = self.window_size if limit is None else max(0, min(limit, self.window_size))
        if size == 0:
            return []
        return [
            self._decode(value)
            for value in self._redis.zrange(history_key, -size, -1)
        ]

    def all(self, meeting_id: str) -> list[dict[str, Any]]:
        _, history_key, _ = self._keys(meeting_id)
        return [
            self._decode(value)
            for value in self._redis.zrange(history_key, 0, -1)
        ]

    @staticmethod
    def _format_elapsed(seconds: int | float | None) -> str:
        total = max(0, int(seconds or 0))
        return f"{total // 60:02d}:{total % 60:02d}"

    def all_formatted(self, meeting_id: str) -> list[str]:
        return [
            (
                f"[{self._format_elapsed(item.get('speech_start_seconds'))} ~ "
                f"{self._format_elapsed(item.get('elapsed_seconds'))}] "
                f"[{item.get('speaker_name', '')}]: {item.get('text', '')}"
            )
            for item in self.all(meeting_id)
        ]

    def before(
        self,
        meeting_id: str,
        *,
        before_sequence: int,
        limit: int | None = None,
    ) -> TranscriptPage:
        if before_sequence <= 0:
            return TranscriptPage(items=[], has_more=False)
        _, history_key, _ = self._keys(meeting_id)
        size = self.window_size if limit is None else max(0, min(limit, self.window_size))
        if size == 0:
            return TranscriptPage(items=[], has_more=False)
        newest_first = self._redis.zrevrangebyscore(
            history_key,
            f"({before_sequence}",
            "-inf",
            start=0,
            num=size + 1,
        )
        has_more = len(newest_first) > size
        items = [self._decode(value) for value in newest_first[:size]]
        items.reverse()
        return TranscriptPage(items=items, has_more=has_more)

    def since(
        self,
        meeting_id: str,
        *,
        after_sequence: int,
        limit: int | None = None,
    ) -> TranscriptPage:
        _, history_key, _ = self._keys(meeting_id)
        size = self.window_size if limit is None else max(0, min(limit, self.window_size))
        if size == 0:
            return TranscriptPage(items=[], has_more=False)
        newest_first = self._redis.zrevrangebyscore(
            history_key,
            "+inf",
            f"({max(0, after_sequence)}",
            start=0,
            num=size + 1,
        )
        has_more = len(newest_first) > size
        items = [self._decode(value) for value in newest_first[:size]]
        items.reverse()
        return TranscriptPage(items=items, has_more=has_more)

    def delete(self, meeting_id: str) -> None:
        sequence_key, history_key, dedupe_key = self._keys(meeting_id)
        self._redis.delete(sequence_key, history_key, dedupe_key)
