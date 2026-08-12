from __future__ import annotations

import json
import importlib.util
import sys
import unittest
from pathlib import Path


STORE_PATH = Path(__file__).parents[1] / "services" / "transcript_history_store.py"
STORE_SPEC = importlib.util.spec_from_file_location(
    "transcript_history_store_test_runtime", STORE_PATH
)
STORE_MODULE = importlib.util.module_from_spec(STORE_SPEC)
sys.modules[STORE_SPEC.name] = STORE_MODULE
STORE_SPEC.loader.exec_module(STORE_MODULE)
TranscriptHistoryStore = STORE_MODULE.TranscriptHistoryStore


class InMemoryRedisBoundary:
    """Redis command semantics used by the public history-store interface."""

    def __init__(self):
        self.sequences: dict[str, int] = {}
        self.sorted_sets: dict[str, list[tuple[int, bytes]]] = {}
        self.dedupe: dict[str, dict[str, int]] = {}
        self.expirations: dict[str, int] = {}

    def eval(
        self,
        _script,
        _key_count,
        sequence_key,
        history_key,
        dedupe_key,
        payload,
        ttl,
        append_token,
    ):
        previous_sequence = self.dedupe.get(dedupe_key, {}).get(append_token)
        if previous_sequence is not None:
            return next(
                value
                for score, value in self.sorted_sets.get(history_key, [])
                if score == previous_sequence
            )
        sequence = self.sequences.get(sequence_key, 0) + 1
        self.sequences[sequence_key] = sequence
        message = json.loads(payload)
        message["sequence"] = sequence
        encoded = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
        self.sorted_sets.setdefault(history_key, []).append((sequence, encoded))
        self.dedupe.setdefault(dedupe_key, {})[append_token] = sequence
        self.expirations[sequence_key] = int(ttl)
        self.expirations[history_key] = int(ttl)
        self.expirations[dedupe_key] = int(ttl)
        return encoded

    def zrange(self, key, start, end):
        values = self.sorted_sets.get(key, [])
        if start < 0:
            start = max(0, len(values) + start)
        if end < 0:
            end = len(values) + end
        return [value for _, value in values[start:end + 1]]

    def zrevrangebyscore(self, key, maximum, minimum, start=0, num=None):
        raw_maximum = str(maximum)
        maximum_exclusive = raw_maximum.startswith("(")
        maximum = float("inf") if raw_maximum == "+inf" else int(raw_maximum.removeprefix("("))
        raw_minimum = str(minimum)
        minimum_exclusive = raw_minimum.startswith("(")
        minimum = float("-inf") if raw_minimum == "-inf" else int(raw_minimum.removeprefix("("))
        values = [
            (score, value)
            for score, value in reversed(self.sorted_sets.get(key, []))
            if (score < maximum if maximum_exclusive else score <= maximum)
            and (score > minimum if minimum_exclusive else score >= minimum)
        ]
        stop = None if num is None else start + num
        return [value for _, value in values[start:stop]]

    def delete(self, *keys):
        for key in keys:
            self.sequences.pop(key, None)
            self.sorted_sets.pop(key, None)
            self.dedupe.pop(key, None)
            self.expirations.pop(key, None)


class TranscriptHistoryStoreTests(unittest.TestCase):
    def test_append_retries_transient_redis_failures_before_assigning_sequence(self):
        class FlakyRedis(InMemoryRedisBoundary):
            def __init__(self):
                super().__init__()
                self.attempts = 0

            def eval(self, *args):
                self.attempts += 1
                if self.attempts < 3:
                    raise ConnectionError("temporary redis outage")
                return super().eval(*args)

        redis = FlakyRedis()
        store = TranscriptHistoryStore(
            redis,
            retry_attempts=3,
            retry_delays=(0, 0),
            sleep=lambda _delay: None,
        )

        stored = store.append_final("meeting-retry", {"text": "durable"})

        self.assertEqual(3, redis.attempts)
        self.assertEqual(1, stored["sequence"])

    def test_append_retry_is_idempotent_after_an_ambiguous_redis_timeout(self):
        class AmbiguousTimeoutRedis(InMemoryRedisBoundary):
            def __init__(self):
                super().__init__()
                self.attempts = 0

            def eval(self, *args):
                self.attempts += 1
                stored = super().eval(*args)
                if self.attempts == 1:
                    raise TimeoutError("reply lost after redis committed")
                return stored

        redis = AmbiguousTimeoutRedis()
        store = TranscriptHistoryStore(
            redis,
            retry_attempts=2,
            retry_delays=(0,),
            sleep=lambda _delay: None,
        )

        stored = store.append_final("meeting-ambiguous", {"text": "once"})

        self.assertEqual(1, stored["sequence"])
        self.assertEqual(1, len(store.all("meeting-ambiguous")))

    def test_latest_window_is_capped_while_full_history_remains_available(self):
        redis = InMemoryRedisBoundary()
        store = TranscriptHistoryStore(redis, window_size=200, ttl_seconds=7 * 24 * 3600)

        for number in range(1, 206):
            stored = store.append_final(
                "meeting-long",
                {
                    "type": "transcript",
                    "speaker_id": 1,
                    "speaker_name": "A",
                    "text": f"line-{number}",
                    "elapsed_seconds": number,
                    "is_final": True,
                },
            )
            self.assertEqual(number, stored["sequence"])

        latest = store.latest("meeting-long")
        complete = store.all("meeting-long")

        self.assertEqual(200, len(latest))
        self.assertEqual((6, 205), (latest[0]["sequence"], latest[-1]["sequence"]))
        self.assertEqual(205, len(complete))
        self.assertEqual((1, 205), (complete[0]["sequence"], complete[-1]["sequence"]))

        store.delete("meeting-long")
        self.assertEqual([], store.latest("meeting-long"))
        self.assertEqual([], store.all("meeting-long"))

    def test_before_returns_the_nearest_older_page_in_chronological_order(self):
        store = TranscriptHistoryStore(InMemoryRedisBoundary(), window_size=200)
        for number in range(1, 451):
            store.append_final("meeting-pages", {"text": f"line-{number}"})

        page = store.before("meeting-pages", before_sequence=251)

        self.assertEqual(200, len(page.items))
        self.assertEqual(
            (51, 250),
            (page.items[0]["sequence"], page.items[-1]["sequence"]),
        )
        self.assertTrue(page.has_more)

    def test_since_returns_only_missed_items_or_a_bounded_latest_window(self):
        store = TranscriptHistoryStore(InMemoryRedisBoundary(), window_size=200)
        for number in range(1, 451):
            store.append_final("meeting-reconnect", {"text": f"line-{number}"})

        short_gap = store.since("meeting-reconnect", after_sequence=400)
        long_gap = store.since("meeting-reconnect", after_sequence=248)

        self.assertEqual((401, 450), (
            short_gap.items[0]["sequence"], short_gap.items[-1]["sequence"]
        ))
        self.assertFalse(short_gap.has_more)
        self.assertEqual(200, len(long_gap.items))
        self.assertEqual((251, 450), (
            long_gap.items[0]["sequence"], long_gap.items[-1]["sequence"]
        ))
        self.assertTrue(long_gap.has_more)

    def test_mysql_payload_is_derived_from_complete_redis_history(self):
        store = TranscriptHistoryStore(InMemoryRedisBoundary(), window_size=200)
        store.append_final("meeting-end", {
            "speaker_name": "A",
            "text": "第一项结论",
            "speech_start_seconds": 61,
            "elapsed_seconds": 65,
        })
        store.append_final("meeting-end", {
            "speaker_name": "B",
            "text": "第二项结论",
            "speech_start_seconds": 3661,
            "elapsed_seconds": 3665,
        })

        self.assertEqual(
            [
                "[01:01 ~ 01:05] [A]: 第一项结论",
                "[61:01 ~ 61:05] [B]: 第二项结论",
            ],
            store.all_formatted("meeting-end"),
        )


if __name__ == "__main__":
    unittest.main()
