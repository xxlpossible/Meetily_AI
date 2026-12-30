"""Qwen-Audio-ASR-Streaming 实时识别客户端（新协议）。

协议要点（阿里云百炼 Qwen-Audio-ASR-Streaming）：
    - WebSocket 端点：wss://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference
    - 握手鉴权：Authorization: Bearer <api_key>
    - 建连后发送 run-task 文本指令（model/format/sample_rate/参数），等待 task-started
    - 音频以二进制 PCM 帧发送（单声道 16bit）
    - 服务端 result-generated 事件携带 payload.output.sentence：
        sentence_id / begin_time(ms) / end_time(ms|null) / text / sentence_end /
        sentence_begin / heartbeat / words[{begin_time,end_time,text,punctuation,fixed}]
    - 结束时发送 finish-task，等待 task-finished；任务失败返回 task-failed

接口与 ResilientRealtimeASRSession 约定的 RealtimeASRConversation 协议保持一致：
    connect() / update_session(**kwargs) / append_audio(audio_b64_or_bytes) /
    end_session() / close()
"""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any, Callable
from urllib.parse import urlparse

from loguru import logger

try:  # websockets 15.x 同步客户端
    from websockets.sync.client import connect as ws_connect
except Exception:  # pragma: no cover - 仅在依赖缺失时触发
    ws_connect = None  # type: ignore[assignment]


START_TIMEOUT_SECONDS = 15.0
RUN_TASK_ACTION = "run-task"
FINISH_TASK_ACTION = "finish-task"


def build_realtime_asr_url(dashscope_config: dict) -> str:
    """根据 dashscope 配置推导 Qwen-Audio-ASR-Streaming 的 WebSocket 端点。

    优先级：
        1. dashscope.realtime_ws_url（显式配置）
        2. dashscope.base_url（如 https://{ws}.cn-beijing.maas.aliyuncs.com/api/v1）
           取其 host，替换为 /api-ws/v1/inference 且协议换 wss
        3. dashscope.workspace_id → wss://{workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference
    """
    explicit = (dashscope_config.get("realtime_ws_url") or "").strip()
    if explicit:
        return explicit

    base_url = (dashscope_config.get("base_url") or "").strip()
    if base_url:
        parsed = urlparse(base_url)
        host = parsed.hostname
        if host:
            return f"wss://{host}/api-ws/v1/inference"

    workspace_id = (dashscope_config.get("workspace_id") or "").strip()
    if workspace_id:
        return f"wss://{workspace_id}.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
    raise ValueError("无法推导实时 ASR WebSocket 端点：请配置 DASHSCOPE_WORKSPACE_ID 或 DASHSCOPE_BASE_URL")


class QwenStreamingASRClient:
    """Qwen-Audio-ASR-Streaming 同步客户端（单连接，线程安全地 send）。

    生命周期：connect() 建连 + 发送 run-task 并等待 task-started；随后启动接收线程
    持续读取服务端事件并回调 callback.on_event(event_dict)；append_audio() 在任意
    线程发送二进制 PCM；end_session() 发送 finish-task 并等待任务结束；close() 关闭连接。
    """

    def __init__(
        self,
        *,
        callback,
        api_key: str,
        url: str,
        model: str,
        sample_rate: int = 16000,
        audio_format: str = "pcm",
        vad_model: str | None = None,
        max_sentence_silence: int | None = None,
        language_hints: list[str] | None = None,
        connect_timeout: float = START_TIMEOUT_SECONDS,
    ):
        if ws_connect is None:
            raise RuntimeError("websockets 同步客户端不可用，无法建立实时 ASR 连接")
        self._callback = callback
        self._api_key = api_key
        self._url = url
        self._model = model
        self._sample_rate = sample_rate
        self._audio_format = audio_format
        self._vad_model = vad_model
        self._max_sentence_silence = max_sentence_silence
        self._language_hints = language_hints or ["zh", "en"]
        self._connect_timeout = connect_timeout

        self._ws = None
        self._task_id = uuid.uuid4().hex
        self._receiver: threading.Thread | None = None
        self._send_lock = threading.Lock()
        self._started = threading.Event()
        self._finished = threading.Event()
        self._failed: Exception | None = None
        self._closed = False
        self._start_error: str | None = None

    # ------------------------------------------------------------------ #
    # 连接与任务生命周期
    # ------------------------------------------------------------------ #

    def connect(self) -> None:
        """建立 WebSocket，发送 run-task 并等待 task-started。失败抛异常。"""
        headers = {"Authorization": f"Bearer {self._api_key}"}
        logger.info("连接 Qwen-Audio-ASR-Streaming: url={} model={}", self._url, self._model)
        self._ws = ws_connect(
            self._url,
            additional_headers=headers,
            open_timeout=self._connect_timeout,
            close_timeout=5,
            max_size=None,
        )
        self._send_json(self._build_run_task())
        self._wait_task_started()
        self._receiver = threading.Thread(
            target=self._receive_loop,
            name=f"qwen-asr-recv-{self._task_id[:8]}",
            daemon=True,
        )
        self._receiver.start()
        if callable(getattr(self._callback, "on_open", None)):
            self._callback.on_open()

    def update_session(self, **kwargs) -> None:
        """兼容 ResilientRealtimeASRSession 的建连协议：新协议参数在 run-task 中携带，这里为 no-op。"""
        return None

    def append_audio(self, audio: str | bytes) -> None:
        """发送一帧 PCM 音频（接受 base64 字符串或原始 bytes）。失败时抛异常触发上层重连。"""
        if self._closed:
            raise RuntimeError("ASR client closed")
        if self._failed is not None:
            raise self._failed
        if self._ws is None:
            raise RuntimeError("ASR client is not connected")
        payload = _decode_audio(audio)
        if not payload:
            return
        with self._send_lock:
            if self._failed is not None:
                raise self._failed
            self._ws.send(payload)

    def end_session(self) -> None:
        """发送 finish-task 并等待任务结束（尽力而为）。"""
        if self._ws is None or self._closed:
            return
        try:
            self._send_json(self._build_finish_task())
            self._finished.wait(timeout=self._connect_timeout)
        except Exception as exc:  # noqa: BLE001 —— 结束阶段失败不应抛出
            logger.warning("Qwen-Audio-ASR end_session 失败: {}", exc)

    def close(self) -> None:
        """关闭接收线程与 WebSocket（幂等）。"""
        self._closed = True
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
        receiver = self._receiver
        if receiver is not None and receiver is not threading.current_thread():
            receiver.join(timeout=2)

    @property
    def task_id(self) -> str:
        return self._task_id

    # ------------------------------------------------------------------ #
    # 协议消息构造
    # ------------------------------------------------------------------ #

    def _build_run_task(self) -> dict:
        parameters: dict[str, Any] = {
            "format": self._audio_format,
            "sample_rate": self._sample_rate,
            "language_hints": self._language_hints,
            "heartbeat": True,
        }
        if self._vad_model:
            parameters["vad_model"] = self._vad_model
        if self._max_sentence_silence is not None:
            parameters["max_sentence_silence"] = int(self._max_sentence_silence)
        return {
            "header": {
                "action": RUN_TASK_ACTION,
                "task_id": self._task_id,
                "streaming": "duplex",
            },
            "payload": {
                "task_group": "audio",
                "task": "asr",
                "function": "recognition",
                "model": self._model,
                "parameters": parameters,
                "input": {},
            },
        }

    def _build_finish_task(self) -> dict:
        return {
            "header": {
                "action": FINISH_TASK_ACTION,
                "task_id": self._task_id,
                "streaming": "duplex",
            },
            "payload": {"input": {}},
        }

    def _send_json(self, message: dict) -> None:
        with self._send_lock:
            if self._ws is None:
                raise RuntimeError("ASR websocket is not connected")
            self._ws.send(json.dumps(message, ensure_ascii=False))

    # ------------------------------------------------------------------ #
    # 接收循环
    # ------------------------------------------------------------------ #

    def _wait_task_started(self) -> None:
        """在接收线程启动前同步等待 task-started（超时/失败抛异常）。"""
        while True:
            try:
                raw = self._ws.recv(timeout=self._connect_timeout)
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"等待 task-started 失败: {exc}") from exc
            if raw is None:
                raise RuntimeError(f"连接在 task-started 前关闭: {self._start_error}")
            if isinstance(raw, bytes):
                continue
            event = json.loads(raw)
            header = event.get("header") or {}
            name = header.get("event", "")
            if name == "task-started":
                self._started.set()
                self._dispatch(event)
                return
            if name == "task-failed":
                self._start_error = (
                    f"{header.get('error_code', '')} {header.get('error_message', '')}".strip()
                    or "task-failed"
                )
                raise RuntimeError(f"ASR 任务启动失败: {self._start_error}")
            # 其余事件（如心跳/早期结果）暂存丢弃

    def _receive_loop(self) -> None:
        try:
            while not self._closed:
                raw = self._ws.recv()
                if raw is None:
                    break
                if isinstance(raw, bytes):
                    continue
                event = json.loads(raw)
                header = event.get("header") or {}
                name = header.get("event", "")
                if name == "task-finished":
                    self._finished.set()
                    self._dispatch(event)
                    break
                if name == "task-failed":
                    message = (
                        f"{header.get('error_code', '')} {header.get('error_message', '')}"
                    ).strip()
                    error = RuntimeError(f"ASR task failed: {message or 'task-failed'}")
                    self._failed = error
                    if callable(getattr(self._callback, "on_error", None)):
                        try:
                            self._callback.on_error(error)
                        except Exception:  # noqa: BLE001
                            logger.exception("ASR callback on_error 失败")
                    break
                self._dispatch(event)
        except Exception as exc:  # noqa: BLE001 —— 网络断开/关闭
            if not self._closed:
                self._failed = RuntimeError(f"ASR websocket receive failed: {exc}")
                logger.warning("Qwen-Audio-ASR 接收线程异常退出: {}", exc)
                if callable(getattr(self._callback, "on_error", None)):
                    try:
                        self._callback.on_error(exc)
                    except Exception:  # noqa: BLE001
                        logger.exception("ASR callback on_error 失败")
        finally:
            self._finished.set()
            if callable(getattr(self._callback, "on_close", None)):
                try:
                    self._callback.on_close()
                except Exception:  # noqa: BLE001
                    logger.exception("ASR callback on_close 失败")

    def _dispatch(self, event: dict) -> None:
        if callable(getattr(self._callback, "on_event", None)):
            try:
                self._callback.on_event(event)
            except Exception:  # noqa: BLE001 —— 回调异常不影响接收循环
                logger.exception("ASR callback on_event 失败")


def _decode_audio(audio: str | bytes | bytearray | memoryview) -> bytes:
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return bytes(audio)
    if isinstance(audio, str):
        import base64

        return base64.b64decode(audio)
    raise TypeError(f"unsupported audio payload type: {type(audio)}")


__all__ = ["QwenStreamingASRClient", "build_realtime_asr_url"]
