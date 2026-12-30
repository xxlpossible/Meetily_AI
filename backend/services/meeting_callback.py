"""会议感知的实时 ASR 事件回调（Qwen-Audio-ASR-Streaming 协议）。

Qwen-Audio-ASR-Streaming 服务端事件：
    - result-generated：payload.output.sentence 携带
      sentence_id / begin_time(ms) / end_time(ms|null) / text / sentence_end /
      sentence_begin / heartbeat / words[{begin_time,end_time,text,punctuation,fixed}]
    - task-finished / task-failed

会议场景下每个参会者一条独立 ASR 会话（对话人=登录用户），识别结果带说话人标签
广播给房间内所有人，并把最终句（sentence_end=true）落库到 transcript_segment
（由 MeetingManager.broadcast_transcript 完成）。
"""
import json

from loguru import logger

from settings import settings


class MeetingCallback:
    """会议模式回调：将 Qwen-Audio-ASR-Streaming 识别事件转为房间广播 + 落库。

    同步客户端接收线程调用 on_event，广播通过 MeetingManager 内的
    asyncio.run_coroutine_threadsafe 跨线程调度；transcript_segment 落库在
    调用线程同步执行（DB 会话短事务，可接受）。
    """

    def __init__(
        self,
        manager,
        meeting_id: str,
        user_id: int,
        username: str,
        room_started_at: float,
        websocket,
    ):
        self.manager = manager
        self.meeting_id = meeting_id
        self.user_id = user_id
        self.username = username
        # Connection identity, not merely user_id, distinguishes a provider
        # callback belonging to a superseded websocket after reconnect.
        self.websocket = websocket
        self.session_id = None
        # 会议房间创建时的 time.time()，保留作为兜底相对时间来源
        self._room_started_at = room_started_at

    def on_open(self) -> None:
        logger.info(f"[Meeting] Qwen ASR stream started. user={self.username}")

    def on_close(self, close_status_code=None, close_msg=None) -> None:
        logger.info(
            f"[Meeting] Qwen ASR stream closed. user={self.username} "
            f"code={close_status_code} msg={close_msg}"
        )

    def on_error(self, error) -> None:
        logger.warning(f"[Meeting] Qwen ASR error. user={self.username} error={error}")

    def on_event(self, message) -> None:
        try:
            if not self.manager.is_current_connection(
                self.meeting_id, self.user_id, self.websocket
            ):
                logger.debug(
                    f"[Meeting] Ignore stale ASR event: meeting={self.meeting_id} "
                    f"user={self.username}"
                )
                return
            if isinstance(message, str):
                event = json.loads(message)
            elif isinstance(message, dict):
                event = message
            else:
                return
            event_type = (event.get("header") or {}).get("event") or event.get("type", "")

            if event_type != "result-generated":
                return

            payload = event.get("payload") or {}
            output = payload.get("output") or {}
            sentence = output.get("sentence") or {}
            if not sentence:
                return
            if sentence.get("heartbeat"):
                return

            text = (sentence.get("text") or "").strip()
            if not text:
                return

            begin_ms = _to_int(sentence.get("begin_time"))
            end_ms = _to_int(sentence.get("end_time"))
            sentence_end = bool(sentence.get("sentence_end"))
            sentence_id = sentence.get("sentence_id")
            words = self._normalize_words(sentence.get("words"))

            if sentence_end:
                self.manager.broadcast_transcript(
                    self.meeting_id,
                    self.user_id,
                    self.username,
                    text,
                    is_final=True,
                    start_ms=begin_ms,
                    end_ms=end_ms if end_ms is not None else begin_ms,
                    word_timestamps=words,
                    asr_sentence_id=sentence_id,
                    source_websocket=self.websocket,
                )
            else:
                self.manager.broadcast_transcript(
                    self.meeting_id,
                    self.user_id,
                    self.username,
                    text,
                    is_final=False,
                    start_ms=begin_ms,
                    end_ms=end_ms,
                    word_timestamps=words,
                    asr_sentence_id=sentence_id,
                    source_websocket=self.websocket,
                )
        except json.JSONDecodeError:
            logger.error(f"[Meeting] Failed to parse ASR event: {str(message)[:200]}")
        except Exception as e:
            logger.error(f"[Meeting] Exception in on_event: {e}")

    @staticmethod
    def _normalize_words(words) -> list[dict] | None:
        """字词级时间戳归一化为 [{text, begin_ms, end_ms}]（附标点）。"""
        if not isinstance(words, list) or not words:
            return None
        normalized: list[dict] = []
        for item in words:
            if not isinstance(item, dict):
                continue
            text = (item.get("text") or "") + (item.get("punctuation") or "")
            if not text:
                continue
            normalized.append({
                "text": text,
                "begin_ms": _to_int(item.get("begin_time")) or 0,
                "end_ms": _to_int(item.get("end_time")) or 0,
            })
        return normalized or None


def _to_int(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
