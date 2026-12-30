"""
会议房间内存管理器。

设计说明：
    DB 的 Meeting 表管会议的生命周期持久化，本类管会议进行中的实时连接状态：
    参会者的 WebSocket、DashScope 会话、PCM 录音文件、加入时间偏移等。
    DashScope 回调在子线程执行，广播转写结果时需通过各参会者自己的事件循环
    (asyncio.run_coroutine_threadsafe) 调度 send，保证线程安全。

线程安全：
    participants 字典的增删加 threading.Lock；遍历时取 list 快照避免
    "dict changed size during iteration"。
"""
import asyncio
import os
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from fastapi import WebSocket
from loguru import logger

from core.database.models.transcript_segment import TranscriptSegment, TranscriptSegmentDao


# 录音文件存放目录
AUDIO_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "meeting_audio"
)
PCM_SAMPLE_WIDTH_BYTES = 2
PCM_SAMPLE_RATE = 16000
TRANSCRIPT_MEMORY_WINDOW = 200


@dataclass
class ParticipantConnection:
    """单个参会者的实时连接状态。"""
    websocket: WebSocket
    user_id: int
    username: str
    conversation: object  # OmniRealtimeConversation
    audio_file: object  # 已打开的二进制写入句柄
    audio_file_path: str
    join_offset_seconds: float  # 相对会议开始的偏移(秒)，用于 ffmpeg adelay 对齐
    connection_offset_seconds: float  # 当前连接相对会议开始的偏移(秒)
    loop: asyncio.AbstractEventLoop  # 该参会者所在的事件循环
    avatar: str | None = None  # 用户头像（base64 data URL）


@dataclass
class MeetingRoom:
    """一个活跃的会议房间。"""
    meeting_id: str
    started_at: float  # time.time()，会议房间创建时刻
    participants: dict[int, ParticipantConnection] = field(default_factory=dict)
    # 录音信息注册表：user_id -> {user_id, username, audio_file_path, join_offset_seconds}
    # 即使参会者离开（从 participants 移除），录音记录仍保留，供会议结束时合并使用
    recordings: dict[int, dict] = field(default_factory=dict)
    # 已完成的结构化实时转录，用于新加入者与重连客户端恢复会议现场。
    transcript_history: deque[dict] = field(
        default_factory=lambda: deque(maxlen=TRANSCRIPT_MEMORY_WINDOW)
    )
    # 每次参与者映射变化都会递增。延迟结束任务必须携带创建时的
    # generation，防止旧任务结束一次重连后已经变化的房间。
    generation: int = 0
    ending: bool = False
    pending_auto_end_task: asyncio.Task | None = field(default=None, repr=False)
    # 实时增量向量索引进度（已索引的最大 sequence 与上次触发时间）
    last_indexed_sequence: int = 0
    last_index_at: float = 0.0


class MeetingEndingError(RuntimeError):
    """Raised when a participant tries to enter a room already being ended."""


class MeetingManager:
    """单例：管理所有活跃会议房间。"""

    _instance = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    obj = super().__new__(cls)
                    obj._rooms: dict[str, MeetingRoom] = {}
                    obj._rooms_lock = threading.Lock()
                    obj._transcript_history_store = None
                    obj._ensure_audio_dir()
                    cls._instance = obj
        return cls._instance

    @staticmethod
    def _ensure_audio_dir():
        os.makedirs(AUDIO_DIR, exist_ok=True)

    # ------------------------------------------------------------------ #
    #  房间 / 参会者 生命周期
    # ------------------------------------------------------------------ #

    def create_room(self, meeting_id: str) -> MeetingRoom:
        """创建房间（若已存在则返回现有）。"""
        with self._rooms_lock:
            if meeting_id not in self._rooms:
                self._rooms[meeting_id] = MeetingRoom(
                    meeting_id=meeting_id,
                    started_at=time.time()
                )
                logger.info(f"创建会议房间: {meeting_id}")
            return self._rooms[meeting_id]

    def room_exists(self, meeting_id: str) -> bool:
        with self._rooms_lock:
            return meeting_id in self._rooms

    def get_room(self, meeting_id: str) -> MeetingRoom | None:
        """获取房间引用（不移除）。"""
        with self._rooms_lock:
            return self._rooms.get(meeting_id)

    def set_transcript_history_store(self, store) -> None:
        """Configure the durable final-transcript boundary."""
        self._transcript_history_store = store

    def get_transcript_page(
        self, meeting_id: str, *, before_sequence: int, limit: int = 200
    ):
        store = self._transcript_history_store
        if store is None:
            raise RuntimeError("transcript history store is not configured")
        return store.before(
            meeting_id,
            before_sequence=before_sequence,
            limit=limit,
        )

    def get_all_transcript_lines(self, meeting_id: str) -> list[str]:
        store = self._transcript_history_store
        if store is None:
            raise RuntimeError("transcript history store is not configured")
        return store.all_formatted(meeting_id)

    def delete_transcript_history(self, meeting_id: str) -> None:
        store = self._transcript_history_store
        if store is None:
            raise RuntimeError("transcript history store is not configured")
        store.delete(meeting_id)

    def get_state_snapshot(
        self, meeting_id: str, *, last_sequence: int | None = None
    ) -> dict | None:
        """返回同一锁时刻下的会议时钟与已完成转录快照。"""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if room is None or room.ending:
                return None
            started_at = room.started_at
            memory_history = [dict(item) for item in room.transcript_history]
            history_store = self._transcript_history_store

        if last_sequence is not None and history_store is not None:
            try:
                page = history_store.since(
                    meeting_id, after_sequence=max(0, last_sequence)
                )
                transcripts = page.items
                has_more = page.has_more
            except Exception:
                logger.exception(
                    f"Redis 增量转录读取失败，回退内存窗口: meeting={meeting_id}"
                )
                transcripts = [
                    item for item in memory_history
                    if item.get("sequence", 0) > last_sequence
                ]
                has_more = False
        elif history_store is not None:
            try:
                transcripts = history_store.latest(meeting_id)
            except Exception:
                logger.exception(
                    f"Redis 最新转录读取失败，回退内存窗口: meeting={meeting_id}"
                )
                transcripts = memory_history
            has_more = bool(transcripts and transcripts[0].get("sequence", 1) > 1)
        else:
            transcripts = memory_history
            has_more = bool(transcripts and transcripts[0].get("sequence", 1) > 1)
        return {
            "type": "meeting_state",
            "started_at": started_at,
            "elapsed_seconds": max(0, int(time.time() - started_at)),
            "transcripts": transcripts,
            "has_more_transcripts": has_more,
        }

    def add_participant(
        self,
        meeting_id: str,
        websocket: WebSocket,
        user_id: int,
        username: str,
        conversation: object,
        loop: asyncio.AbstractEventLoop,
        avatar: str | None = None,
    ) -> ParticipantConnection:
        """参会者加入或重连房间，并保留同一用户已有的录音。"""
        room = self.create_room(meeting_id)

        audio_file_path = os.path.join(AUDIO_DIR, f"{meeting_id}_{user_id}.pcm")
        replaced_conn = None
        with self._rooms_lock:
            if room.ending:
                raise MeetingEndingError(f"meeting {meeting_id} is ending")

            self._cancel_auto_end_locked(room)
            replaced_conn = room.participants.get(user_id)
            recording = room.recordings.get(user_id)

            # A reconnect must append to the original recording. Closing the
            # previous handle before opening the replacement also avoids two
            # writers racing on the same PCM file (especially on Windows).
            if replaced_conn and replaced_conn.audio_file and not replaced_conn.audio_file.closed:
                replaced_conn.audio_file.close()

            if recording:
                join_offset = recording["join_offset_seconds"]
                audio_mode = "r+b"
            else:
                join_offset = time.time() - room.started_at
                audio_mode = "w+b"
            connection_offset = time.time() - room.started_at

            audio_file = open(audio_file_path, audio_mode)
            conn = ParticipantConnection(
                websocket=websocket,
                user_id=user_id,
                username=username,
                conversation=conversation,
                audio_file=audio_file,
                audio_file_path=audio_file_path,
                join_offset_seconds=join_offset,
                connection_offset_seconds=connection_offset,
                loop=loop,
                avatar=avatar,
            )
            room.participants[user_id] = conn
            room.generation += 1
            # 注册录音信息（持久保留至房间销毁，供 end_meeting 收集）
            if recording:
                recording.update({"username": username, "avatar": avatar})
            else:
                room.recordings[user_id] = {
                    "user_id": user_id,
                    "username": username,
                    "audio_file_path": audio_file_path,
                    "join_offset_seconds": join_offset,
                    "avatar": avatar,
                }

        # Stop the superseded ASR session after the new connection is visible.
        # Its stale websocket finally block is identity-guarded below and can no
        # longer remove this replacement connection.
        if replaced_conn:
            self._close_conversation(replaced_conn)
            logger.info(
                f"参会者重连会议 {meeting_id}: user_id={user_id} "
                f"username={username} offset={join_offset:.2f}s"
            )
        else:
            logger.info(
                f"参会者加入会议 {meeting_id}: user_id={user_id} "
                f"username={username} offset={join_offset:.2f}s"
            )
        return conn

    @staticmethod
    def _close_conversation(conn: ParticipantConnection):
        """Best-effort close for a participant's provider session."""
        try:
            conn.conversation.end_session()
        except Exception:
            pass
        try:
            conn.conversation.close()
        except Exception:
            pass

    def remove_participant(
        self,
        meeting_id: str,
        user_id: int,
        websocket: WebSocket | None = None,
    ):
        """
        参会者离开：关闭 PCM 文件与 DashScope 会话，从房间移除，广播离开事件。
        返回 (conn, is_last_participant)，is_last 表示该参会者离开后房间是否已空。
        """
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if not room:
                return None, False
            conn = room.participants.get(user_id)
            # A reconnect may replace the mapping before the old websocket's
            # finally block runs. Only the socket that owns the current mapping
            # is allowed to remove it.
            if conn is not None and websocket is not None and conn.websocket is not websocket:
                logger.info(
                    f"忽略过期连接清理: meeting={meeting_id} user_id={user_id}"
                )
                return None, False
            conn = room.participants.pop(user_id, None)
            if conn is not None:
                room.generation += 1
            is_last = len(room.participants) == 0

        if conn is None:
            return None, False

        # 关闭 PCM 录音文件
        try:
            conn.audio_file.close()
        except Exception as e:
            logger.warning(f"关闭 PCM 文件失败: {e}")

        # 关闭 DashScope 会话
        self._close_conversation(conn)

        # 广播离开事件
        self.broadcast_participant_event(meeting_id, conn.user_id, conn.username, joined=False)

        logger.info(f"参会者离开会议 {meeting_id}: user_id={user_id}")

        # 房间空了不立即清理，由调用方（stt.py 的 _auto_end_meeting 或 end_meeting）
        # 在合并录音后通过 end_meeting 统一清理，确保不丢失录音信息
        return conn, is_last

    # ------------------------------------------------------------------ #
    #  可取消的最后一人离会宽限期 / 结束所有权
    # ------------------------------------------------------------------ #

    @staticmethod
    def _cancel_auto_end_locked(room: MeetingRoom) -> None:
        """Cancel a room timer while the caller owns ``_rooms_lock``."""
        task = room.pending_auto_end_task
        room.pending_auto_end_task = None
        if task is None or task.done():
            return
        try:
            current_task = asyncio.current_task()
        except RuntimeError:
            current_task = None
        # The timer claims its own room when the grace expires. Cancelling the
        # currently executing task would inject CancelledError at the first
        # merge/upload await, so only external superseders cancel it.
        if task is not current_task:
            task.cancel()

    def cancel_scheduled_auto_end(self, meeting_id: str) -> bool:
        """Cancel a pending delayed end, if this room still has one."""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if room is None or room.pending_auto_end_task is None:
                return False
            self._cancel_auto_end_locked(room)
            return True

    def schedule_auto_end(
        self,
        meeting_id: str,
        callback: Callable[[str, int], Awaitable[object]],
        *,
        delay_seconds: float,
    ) -> bool:
        """End an empty room after a grace period unless a participant returns.

        The callback receives the room generation captured at scheduling time.
        It must pass that value to :meth:`begin_end`; this makes a stale timer a
        no-op even if cancellation races with its wake-up.
        """
        if delay_seconds < 0:
            raise ValueError("delay_seconds cannot be negative")
        loop = asyncio.get_running_loop()

        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if room is None or room.participants or room.ending:
                return False
            generation = room.generation
            self._cancel_auto_end_locked(room)

            async def delayed_end() -> None:
                try:
                    await asyncio.sleep(delay_seconds)
                    await callback(meeting_id, generation)
                except asyncio.CancelledError:
                    return
                except Exception:
                    logger.exception(
                        f"延迟自动结束会议失败: meeting={meeting_id} generation={generation}"
                    )
                finally:
                    with self._rooms_lock:
                        current_room = self._rooms.get(meeting_id)
                        current_task = asyncio.current_task()
                        if (
                            current_room is not None
                            and current_room.pending_auto_end_task is current_task
                        ):
                            current_room.pending_auto_end_task = None

            task = loop.create_task(
                delayed_end(),
                name=f"meeting-auto-end-{meeting_id[:12]}-{generation}",
            )
            room.pending_auto_end_task = task

        logger.info(
            f"会议进入离会宽限期: meeting={meeting_id} generation={generation} "
            f"delay={delay_seconds:.1f}s"
        )
        return True

    def begin_end(
        self,
        meeting_id: str,
        *,
        expected_generation: int | None = None,
        require_empty: bool = False,
    ) -> int | None:
        """Atomically claim ownership of a room-ending transition.

        Returning a generation token prevents a delayed task or concurrent end
        request from later popping a room it no longer owns.
        """
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if room is None or room.ending:
                return None
            if expected_generation is not None and room.generation != expected_generation:
                return None
            if require_empty and room.participants:
                return None

            room.ending = True
            room.generation += 1
            claim_generation = room.generation
            self._cancel_auto_end_locked(room)
            return claim_generation

    def abort_end(self, meeting_id: str, claim_generation: int) -> bool:
        """Release an end claim when the durable status transition failed."""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if (
                room is None
                or not room.ending
                or room.generation != claim_generation
            ):
                return False
            room.ending = False
            room.generation += 1
            return True

    def get_participants(self, meeting_id: str) -> list[dict]:
        """返回房间内当前活跃参会者列表 [{id, name, avatar}]。"""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if not room:
                return []
            return [{"id": c.user_id, "name": c.username, "avatar": c.avatar}
                    for c in room.participants.values()]

    @staticmethod
    def _is_current_connection_locked(
        room: MeetingRoom | None,
        user_id: int,
        websocket: WebSocket,
    ) -> bool:
        if room is None or room.ending:
            return False
        conn = room.participants.get(user_id)
        return conn is not None and conn.websocket is websocket

    def is_current_connection(
        self,
        meeting_id: str,
        user_id: int,
        websocket: WebSocket,
    ) -> bool:
        """Return whether this socket still owns the user's room connection."""
        with self._rooms_lock:
            return self._is_current_connection_locked(
                self._rooms.get(meeting_id), user_id, websocket
            )

    def write_audio_chunk(
        self,
        meeting_id: str,
        user_id: int,
        data: bytes,
        websocket: WebSocket | None = None,
        capture_session_id: bytes | None = None,
        start_sample: int | None = None,
    ) -> bool:
        """将 PCM 写入当前连接；有采样位置时保留采集时间线空档。"""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            conn = room.participants.get(user_id) if room else None
            if conn and websocket is not None and conn.websocket is not websocket:
                return False
            if not conn or not conn.audio_file or conn.audio_file.closed:
                return False

            if capture_session_id is None or start_sample is None:
                conn.audio_file.seek(0, os.SEEK_END)
                conn.audio_file.write(data)
                return True

            if len(capture_session_id) != 16:
                raise ValueError("capture_session_id must contain exactly 16 bytes")
            if start_sample < 0 or len(data) % PCM_SAMPLE_WIDTH_BYTES != 0:
                raise ValueError("positioned PCM data is invalid")

            recording = room.recordings[user_id]
            capture_sessions = recording.setdefault("capture_sessions", {})
            session = capture_sessions.get(capture_session_id)
            if session is None:
                conn.audio_file.seek(0, os.SEEK_END)
                file_end_sample = (
                    conn.audio_file.tell() // PCM_SAMPLE_WIDTH_BYTES
                )
                connection_start_sample = round(
                    (
                        conn.connection_offset_seconds
                        - conn.join_offset_seconds
                    )
                    * PCM_SAMPLE_RATE
                )
                session = {
                    "source_origin_sample": start_sample,
                    "recording_origin_sample": max(
                        file_end_sample, connection_start_sample
                    ),
                }
                capture_sessions[capture_session_id] = session

            relative_start = start_sample - session["source_origin_sample"]
            if relative_start < 0:
                return False
            target_sample = session["recording_origin_sample"] + relative_start
            conn.audio_file.seek(target_sample * PCM_SAMPLE_WIDTH_BYTES)
            conn.audio_file.write(data)
            return True

    # ------------------------------------------------------------------ #
    #  广播 / 信令路由（可被子线程回调调用）
    # ------------------------------------------------------------------ #

    def _send_to_participant(self, conn: ParticipantConnection, message: dict):
        """线程安全地向某个参会者的 WebSocket 发送 JSON。"""
        try:
            asyncio.run_coroutine_threadsafe(
                conn.websocket.send_json(message),
                conn.loop
            )
        except Exception as e:
            logger.warning(f"发送消息失败 (user_id={conn.user_id}): {e}")

    # 实时增量索引：每累积多少句最终转录触发一次后台向量化（会中问答可检索较早内容）
    LIVE_INDEX_BATCH_SEGMENTS = 20
    LIVE_INDEX_MIN_INTERVAL_SECONDS = 30.0

    def _maybe_enqueue_live_index(self, meeting_id: str, sequence: int) -> None:
        """按句数与时间间隔节流触发增量向量索引（尽力而为，失败不影响转录）。"""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if room is None:
                return
            last_indexed = room.last_indexed_sequence
            if sequence - last_indexed < self.LIVE_INDEX_BATCH_SEGMENTS:
                return
            now = time.time()
            if now - room.last_index_at < self.LIVE_INDEX_MIN_INTERVAL_SECONDS:
                return
            room.last_indexed_sequence = sequence
            room.last_index_at = now
        try:
            from task.tasks import index_meeting_vectors

            index_meeting_vectors.delay(meeting_id, last_indexed)
        except Exception:  # noqa: BLE001 —— 索引入队失败不影响实时转录
            logger.warning(
                f"[Meeting] 增量向量索引入队失败: meeting={meeting_id} since={last_indexed}"
            )

    def broadcast_transcript(
        self,
        meeting_id: str,
        speaker_id: int,
        speaker_name: str,
        text: str,
        is_final: bool,
        *,
        start_ms: int | None = None,
        end_ms: int | None = None,
        word_timestamps: list[dict] | None = None,
        asr_sentence_id: int | None = None,
        speech_start_seconds: float | None = None,
        elapsed_seconds: float | None = None,
        source_websocket: WebSocket | None = None,
    ) -> bool:
        """向房间内所有参会者广播转写结果（带说话人标签与毫秒时间戳）。

        ASR 时间戳是相对该参会者连接音频起点的毫秒；按连接的会议时间偏移
        换算到会议时间轴（与录音文件、合并音频一致）。
        最终句（is_final=True）同时写入 Redis 热缓存与 transcript_segment 表。
        """
        message = {
            "type": "transcript",
            "speaker_id": speaker_id,
            "speaker_name": speaker_name,
            "text": text,
            "is_final": is_final,
        }
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if source_websocket is not None and not self._is_current_connection_locked(
                room, speaker_id, source_websocket
            ):
                return False
            conn_offset_ms = 0
            if room is not None:
                conn = room.participants.get(speaker_id)
                if conn is not None:
                    conn_offset_ms = int(conn.connection_offset_seconds * 1000)
                now_elapsed = max(0, int(time.time() - room.started_at))
                if start_ms is None and elapsed_seconds is None:
                    start_ms = now_elapsed * 1000
                    end_ms = start_ms
                elif start_ms is None:
                    start_ms = int(float(elapsed_seconds) * 1000)
                if end_ms is None:
                    end_ms = int(
                        float(elapsed_seconds) * 1000
                        if elapsed_seconds is not None
                        else start_ms
                    )
                start_ms = max(0, conn_offset_ms + int(start_ms))
                end_ms = max(start_ms, conn_offset_ms + int(end_ms))
                message["start_ms"] = start_ms
                message["end_ms"] = end_ms
                message["elapsed_seconds"] = end_ms // 1000
                if is_final:
                    message["speech_start_seconds"] = start_ms / 1000
                    if word_timestamps:
                        message["word_timestamps"] = [
                            {
                                "text": w.get("text", ""),
                                "begin_ms": max(0, conn_offset_ms + int(w.get("begin_ms") or 0)),
                                "end_ms": max(0, conn_offset_ms + int(w.get("end_ms") or 0)),
                            }
                            for w in word_timestamps
                        ]
                    if asr_sentence_id is not None:
                        message["asr_sentence_id"] = asr_sentence_id
            else:
                if start_ms is None:
                    start_ms = int(float(elapsed_seconds or 0) * 1000)
                if end_ms is None:
                    end_ms = start_ms
                message["start_ms"] = start_ms
                message["end_ms"] = end_ms
                message["elapsed_seconds"] = end_ms // 1000
                if is_final:
                    message["speech_start_seconds"] = start_ms / 1000
                    if word_timestamps:
                        message["word_timestamps"] = word_timestamps
            history_store = self._transcript_history_store

        if is_final:
            if room is None:
                logger.error(f"最终转录未持久化（房间不存在），拒绝广播: meeting={meeting_id}")
                return False
            persisted = False
            if history_store is not None:
                try:
                    message = history_store.append_final(meeting_id, message)
                    persisted = True
                except Exception:
                    logger.exception(f"最终转录写入 Redis 失败，回退 MySQL 序号: meeting={meeting_id}")
            if not persisted:
                # Redis 故障时以 transcript_segment 为事实源继续，序号取 DB 最大值+1
                try:
                    message["sequence"] = TranscriptSegmentDao.get_max_sequence(meeting_id) + 1
                except Exception:
                    logger.exception(f"最终转录序号回退失败，拒绝广播: meeting={meeting_id}")
                    return False
            # 事实源落库（先于广播，保证详情页/检索可读到）
            try:
                self._persist_transcript_segment(
                    meeting_id, speaker_id, speaker_name, message
                )
                self._maybe_enqueue_live_index(meeting_id, int(message.get("sequence") or 0))
            except Exception:
                logger.exception(
                    f"最终转录落库 transcript_segment 失败: meeting={meeting_id} sequence={message.get('sequence')}"
                )

        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if room is None or room.ending:
                return False
            if is_final:
                room.transcript_history.append(dict(message))
                if len(room.transcript_history) > 1:
                    ordered = sorted(
                        room.transcript_history,
                        key=lambda item: item.get("sequence", 0),
                    )
                    room.transcript_history.clear()
                    room.transcript_history.extend(ordered[-TRANSCRIPT_MEMORY_WINDOW:])
            participants = list(room.participants.values())
        for conn in participants:
            self._send_to_participant(conn, message)
        return bool(participants)

    @staticmethod
    def _persist_transcript_segment(
        meeting_id: str,
        speaker_id: int,
        speaker_name: str,
        message: dict,
    ) -> None:
        """把最终转录句写入 transcript_segment（事实源）。"""
        sequence = int(message["sequence"])
        TranscriptSegmentDao.add(
            TranscriptSegment(
                meeting_id=meeting_id,
                sequence=sequence,
                speaker_id=str(speaker_id),
                speaker_name=speaker_name,
                text=message.get("text") or "",
                start_ms=message.get("start_ms"),
                end_ms=message.get("end_ms"),
                word_timestamps=message.get("word_timestamps"),
                is_final=True,
            )
        )
        logger.debug(
            f"[Meeting] transcript_segment 落库: meeting={meeting_id} "
            f"seq={sequence} speaker={speaker_name}"
        )

    def broadcast_speech_event(
        self,
        meeting_id: str,
        speaker_id: int,
        started: bool,
        *,
        source_websocket: WebSocket | None = None,
    ) -> bool:
        """广播 VAD 语音开始/停止事件（带说话人标签）。"""
        message = {
            "type": "speech_started" if started else "speech_stopped",
            "speaker_id": speaker_id,
        }
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if source_websocket is not None and not self._is_current_connection_locked(
                room, speaker_id, source_websocket
            ):
                return False
            participants = list(room.participants.values()) if room else []
        for conn in participants:
            self._send_to_participant(conn, message)
        return bool(participants)

    def route_signal(
        self,
        meeting_id: str,
        from_user_id: int,
        from_username: str,
        to_user_id: int,
        signal_type: str,
        data,
        *,
        source_websocket: WebSocket | None = None,
    ) -> bool:
        """仅把当前 source socket 的 WebRTC 信令路由给目标参会者。"""
        message = {
            "type": "signal",
            "from": from_user_id,
            "from_name": from_username,
            "signal_type": signal_type,
            "data": data,
        }
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            source_conn = room.participants.get(from_user_id) if room else None
            if (
                source_conn is None
                or room.ending
                or (
                    source_websocket is not None
                    and source_conn.websocket is not source_websocket
                )
            ):
                logger.info(
                    f"忽略过期连接信令: meeting={meeting_id} "
                    f"from={from_user_id} type={signal_type}"
                )
                return False
            conn = room.participants.get(to_user_id) if room else None
        if conn:
            self._send_to_participant(conn, message)
            return True
        else:
            logger.warning(
                f"信令丢弃: 目标参会者不在房间 meeting={meeting_id} "
                f"to_user={to_user_id} type={signal_type} from={from_user_id}"
            )
            return False

    def broadcast_participant_event(
        self, meeting_id: str, user_id: int, username: str, joined: bool, avatar: str | None = None
    ):
        """广播参会者加入/离开事件。"""
        message = {
            "type": "participant_joined" if joined else "participant_left",
            "user": {"id": user_id, "name": username, "avatar": avatar},
        }
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            participants = list(room.participants.values()) if room else []
        for conn in participants:
            # 不给刚加入/离开的自己发
            if conn.user_id == user_id:
                continue
            self._send_to_participant(conn, message)

    def broadcast_meeting_ended(self, meeting_id: str, task_id: str):
        """广播会议结束事件。"""
        message = {"type": "meeting_ended", "meeting_id": meeting_id, "task_id": task_id}
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            participants = list(room.participants.values()) if room else []
        for conn in participants:
            self._send_to_participant(conn, message)

    # ------------------------------------------------------------------ #
    #  结束会议（收集录音信息）
    # ------------------------------------------------------------------ #

    def end_meeting(
        self,
        meeting_id: str,
        *,
        claim_generation: int | None = None,
    ) -> list[dict]:
        """
        结束会议：关闭所有参会者连接与 PCM 文件，返回录音信息供合并。
        返回所有已注册录音 [{user_id, audio_file_path, join_offset_seconds}]，
        包括已离会的参会者（录音文件已关闭，但仍参与合并）。
        """
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            if claim_generation is not None and (
                room is None
                or not room.ending
                or room.generation != claim_generation
            ):
                logger.info(
                    f"忽略过期结束任务: meeting={meeting_id} claim={claim_generation}"
                )
                return []
            room = self._rooms.pop(meeting_id, None)
            if room is not None:
                self._cancel_auto_end_locked(room)

        if room is None:
            logger.warning(f"结束会议时房间不存在: {meeting_id}")
            return []

        # 关闭仍在房间的参会者的连接和 PCM 文件
        for conn in room.participants.values():
            try:
                if conn.audio_file and not conn.audio_file.closed:
                    conn.audio_file.close()
            except Exception as e:
                logger.warning(f"关闭 PCM 文件失败 (user_id={conn.user_id}): {e}")

            try:
                conn.conversation.end_session()
            except Exception:
                pass
            try:
                conn.conversation.close()
            except Exception:
                pass

        # 收集所有录音（含已离会者）。只向归档流程暴露稳定的业务字段，
        # capture_sessions 等运行时状态可能包含 bytes 键，不能进入 Celery JSON 消息。
        participants_info = [
            {
                "user_id": recording["user_id"],
                "username": recording["username"],
                "audio_file_path": recording["audio_file_path"],
                "join_offset_seconds": recording["join_offset_seconds"],
                "avatar": recording.get("avatar"),
            }
            for recording in room.recordings.values()
        ]
        logger.info(f"会议 {meeting_id} 已结束，收集到 {len(participants_info)} 路录音（当前在线 {len(room.participants)} 人）")
        return participants_info


    def is_last_participant(self, meeting_id: str) -> bool:
        """检查房间内是否只剩一个参会者（用于判断最后一人离开时是否需要自动结束）。"""
        with self._rooms_lock:
            room = self._rooms.get(meeting_id)
            return room is not None and len(room.participants) == 1


# 全局单例
meeting_manager = MeetingManager()
