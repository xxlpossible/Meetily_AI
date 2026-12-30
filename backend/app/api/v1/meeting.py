"""
会议管理 REST 接口：创建 / 加入 / 参与者列表 / 结束 / 列表。

路由前缀 /api/v1/meeting（router.py 的 /api/v1 + 本文件 /meeting）。
"""
import asyncio
import base64
import json
import os
import re
import tempfile
import time
import uuid

import aiofiles
from dashscope.audio.qwen_omni import MultiModality, OmniRealtimeConversation
from dashscope.audio.qwen_omni.omni_realtime import TranscriptionParams
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from loguru import logger
from pydantic import BaseModel

from app.api.schemas import resp_200
from core.database.models.meeting import Meeting, MeetingDao, MeetingDelete, MeetingStatus
from core.cache.redis import redis_client
from core.database.models.transcription import (
    Delete,
    Status,
    Transcription,
    TranscriptionDao,
)
from core.database.models.user import User, UserDao
from services import audio_service as audio_merger
from services.audio_frame_protocol import decode_meeting_pcm_frame
from services.meeting_callback import MeetingCallback
from services.meeting_service import meeting_manager
from services.resilient_realtime_asr import ResilientRealtimeASRSession
from services.transcript_history_store import TranscriptHistoryStore
from settings import settings
from task.tasks import archive_meeting_audio, transcription
from app.api.deps import get_current_user
from utils.security import TOKEN_TYPE_ACCESS, decode_token
from utils.webrtc_ice import IceServerConfigurationError, get_ice_servers
from core.storage.uploader import TmpFilesUploader
from langchain_core.documents import Document
from rag.embedding import db_manager
from rag.splitter import Splitter

router = APIRouter(prefix="/meeting", tags=["会议"])
meeting_manager.set_transcript_history_store(TranscriptHistoryStore(redis_client))

# A transient browser/network loss must not immediately finalize the meeting:
# the frontend reconnects after one second. Twelve seconds is long enough for
# its capped retry sequence to recover while still finalizing abandoned rooms.
MEETING_AUTO_END_GRACE_SECONDS = 10.0
# Frontend AudioWorklet/ScriptProcessor chunks are normally 8192 bytes
# (4096 signed 16-bit samples). Allow batching headroom while preventing one
# websocket frame from consuming the ASR queue and process memory unchecked.
MAX_MEETING_PCM_FRAME_BYTES = 64 * 1024


# ----------------------------- 请求体 ----------------------------- #

class CreateMeetingRequest(BaseModel):
    meeting_name: str | None = None
    need_summary: bool | None = True  # 会议结束后是否需要生成纪要，默认需要


class MeetingListRequest(BaseModel):
    page_num: int = 1
    page_size: int = 10
    meeting_name: str | None = None
    status: int | None = None  # 按会议状态过滤：0进行中 1解析中 2解析完成 -1异常
    source: str | None = None  # 按来源过滤：realtime 实时会议 / upload 语音文件


class MeetingRenameRequest(BaseModel):
    meeting_name: str


class MeetingNoteRequest(BaseModel):
    note: str = ""


class MeetingStatusRequest(BaseModel):
    meeting_ids: list[str]


_LIVE_NOTE_TTL_SECONDS = 7 * 24 * 3600


def _live_note_key(meeting_id: str) -> str:
    """会议进行中笔记的 Redis 暂存键（会议结束后写入 Transcription.note）。"""
    return f"meeting:live_note:{{{meeting_id}}}"


def _read_live_note(meeting_id: str) -> str:
    """同步读取会议进行中暂存的笔记；失败时返回空字符串。"""
    try:
        value = redis_client.get(_live_note_key(meeting_id))
    except Exception as exc:
        logger.warning(f"读取会议 {meeting_id} 暂存笔记失败: {exc}")
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="ignore")
    return value if isinstance(value, str) else ""


async def _get_live_note_async(meeting_id: str) -> str:
    """在线程中读取暂存笔记，避免阻塞事件循环。"""
    return await asyncio.to_thread(_read_live_note, meeting_id)


def _clear_live_note(meeting_id: str) -> None:
    """清理会议进行中暂存的笔记。"""
    try:
        redis_client.delete(_live_note_key(meeting_id))
    except Exception as exc:
        logger.warning(f"清理会议 {meeting_id} 暂存笔记失败: {exc}")


_TRANSCRIPT_RANGE_PATTERN = re.compile(r"\[\s*(\d{1,2}):(\d{2})\s*~\s*(\d{1,2}):(\d{2})\s*\]")


def _duration_from_transcript(result: dict | None, realtime_lines: list[str] | None) -> int | None:
    """从转录文本的时间戳中推导会议时长（秒）；无法推导时返回 None。"""
    candidates: list[str] = []
    if isinstance(result, dict):
        sentences = result.get("sentences_with_time")
        if isinstance(sentences, list):
            candidates.extend(str(s) for s in sentences)
        elif isinstance(sentences, str):
            candidates.append(sentences)
    if isinstance(realtime_lines, list):
        candidates.extend(str(s) for s in realtime_lines)

    max_end = -1
    for line in candidates:
        for match in _TRANSCRIPT_RANGE_PATTERN.finditer(line):
            end_seconds = int(match.group(3)) * 60 + int(match.group(4))
            if end_seconds > max_end:
                max_end = end_seconds
    return max_end if max_end >= 0 else None


def _resolve_meeting_duration(m, task) -> int:
    """解析会议时长：优先使用落库字段，其次活跃房间时钟，最后回退转录时间戳。"""
    if m.duration_seconds is not None:
        return max(0, int(m.duration_seconds))
    if m.status == MeetingStatus.ACTIVE.value:
        room = meeting_manager.get_room(m.id)
        if room is not None:
            return max(0, int(time.time() - room.started_at))
    if task is not None:
        derived = _duration_from_transcript(task.task_result, task.realtime_asr_text)
        if derived is not None:
            return derived
    return 0


def _has_realtime_transcript(task) -> bool:
    """判断转录记录是否包含非空的实时转录文本。"""
    if task is None:
        return False
    raw = task.realtime_asr_text
    if raw is None:
        return False
    if isinstance(raw, str):
        text_value = raw.strip().lower()
        return bool(text_value) and text_value not in {"null", "[]", "none"}
    try:
        return len(raw) > 0
    except TypeError:
        return bool(raw)


def _resolve_meeting_source(m, task) -> str:
    """解析会议来源：显式字段优先；历史数据按转录是否来自实时语音回退推断。"""
    if m.source in {"realtime", "upload"}:
        return m.source
    if m.task_id and not _has_realtime_transcript(task):
        return "upload"
    return "realtime"


# ----------------------------- 接口 ----------------------------- #

@router.post("/create", summary="创建会议")
async def create_meeting(
        body: CreateMeetingRequest,
        current_user: User = Depends(get_current_user),
):
    """会议发起人创建一场新会议，返回会议ID。"""
    meeting_id = uuid.uuid4().hex
    meeting = Meeting(
        id=meeting_id,
        meeting_name=body.meeting_name or f"{current_user.username}的会议",
        host_user_id=current_user.id,
        user_ids=[current_user.id],
        status=MeetingStatus.ACTIVE.value,
        task_id=None,
        need_summary=body.need_summary,
        source="realtime",
    )
    MeetingDao.add(meeting)
    logger.info(f"创建会议: id={meeting_id} host={current_user.username} name={meeting.meeting_name}")
    return resp_200(data={
        "meeting_id": meeting_id,
        "meeting_name": meeting.meeting_name,
        "host_user_id": current_user.id,
        "need_summary": meeting.need_summary,
    })


@router.get("/ice-servers", summary="获取 WebRTC ICE 服务器配置")
async def get_meeting_ice_servers(
        meeting_id: str = Query(..., min_length=1),
        current_user: User = Depends(get_current_user),
):
    """向活跃会议成员下发短期 TURN 凭据；共享密钥永不发送到浏览器。"""
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting or meeting.status != MeetingStatus.ACTIVE.value:
        raise HTTPException(status_code=403, detail="无权获取该会议的中继凭据")
    try:
        ice_servers = get_ice_servers(current_user.id)
    except IceServerConfigurationError as exc:
        logger.error(f"WebRTC ICE 配置无效: {exc}")
        raise HTTPException(status_code=503, detail="WebRTC 中继服务配置不可用") from exc
    return resp_200(data={"iceServers": ice_servers})


@router.post("/list", summary="我的会议列表")
async def list_meetings(
        body: MeetingListRequest,
        current_user: User = Depends(get_current_user),
):
    """查询当前用户参加的会议列表（分页）。"""
    results, total = MeetingDao.list(
        user_id=current_user.id,
        page_num=body.page_num,
        page_size=body.page_size,
        meeting_name=body.meeting_name,
        status=body.status,
        source=body.source,
    )
    data = []
    for m in results:
        task = TranscriptionDao.get_by_id(t_id=m.task_id) if m.task_id else None
        data.append({
            "id": m.id,
            "meeting_name": m.meeting_name,
            "host_user_id": m.host_user_id,
            "status": m.status,
            "task_id": m.task_id,
            "need_summary": m.need_summary if m.need_summary is not None else True,
            "create_time": m.create_time.strftime("%Y-%m-%d %H:%M:%S") if m.create_time else None,
            "duration_seconds": _resolve_meeting_duration(m, task),
            "source": _resolve_meeting_source(m, task),
        })
    return resp_200(data={"data": data, "total": total})


@router.get("/statistics", summary="会议状态分布统计")
async def meeting_statistics(
        current_user: User = Depends(get_current_user),
):
    """
    统计所有会议的状态数量分布，供前端 DashBoard 数字仪表盘使用。
    返回会议总数，以及解析完成 / 解析中 / 解析异常（含会议进行中）的数量。
    """
    dist = MeetingDao.count_status_distribution(current_user.id)
    total = sum(dist.values())
    return resp_200(data={
        "total": total,
        # 会议进行中（尚未结束、未进入解析）
        "active": dist.get(MeetingStatus.ACTIVE.value, 0),
        # 解析中：会议已结束，正在后台解析（END_AND_ANALYZE）
        "analyzing": dist.get(MeetingStatus.END_AND_ANALYZE.value, 0),
        # 解析完成（FINISH）
        "finished": dist.get(MeetingStatus.FINISH.value, 0),
        # 解析异常（ERROR）
        "error": dist.get(MeetingStatus.ERROR.value, 0),
    })


@router.post("/{meeting_id}/join", summary="加入会议")
async def join_meeting(
        meeting_id: str,
        current_user: User = Depends(get_current_user),
):
    """参会者加入会议：写入 user_ids，返回当前活跃参会者列表（供 WebRTC mesh 建连）。"""
    meeting = MeetingDao.get_by_id(m_id=meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="会议不存在")
    if meeting.status != MeetingStatus.ACTIVE.value:
        raise HTTPException(status_code=400, detail="会议已结束")

    # 加入会议（追加到 user_ids）
    MeetingDao.add_participant(meeting_id, current_user.id)

    # 返回当前活跃参会者（含自己，前端据此发起 WebRTC mesh）
    active = meeting_manager.get_participants(meeting_id)
    if not active:
        # 房间尚未有人连入 WS，从 DB user_ids 查用户信息
        active = []
        for uid in meeting.user_ids:
            u = UserDao.get_by_id(uid)
            if u:
                active.append({"id": u.id, "name": u.username, "avatar": u.avatar})

    return resp_200(data={
        "meeting_id": meeting_id,
        "meeting_name": meeting.meeting_name,
        "host_user_id": meeting.host_user_id,
        "is_host": meeting.host_user_id == current_user.id,
        "participants": active,
        "note": await _get_live_note_async(meeting_id),
    })


@router.get("/{meeting_id}/participants", summary="获取会议活跃参会者")
async def get_participants(
        meeting_id: str,
        current_user: User = Depends(get_current_user),
):
    """获取会议当前活跃参会者列表。"""
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting:
        raise HTTPException(status_code=403, detail="无权访问或会议不存在")

    active = meeting_manager.get_participants(meeting_id)
    return resp_200(data={"participants": active})


@router.get("/{meeting_id}/transcripts", summary="分页获取更早的实时转录")
async def get_meeting_transcript_history(
        meeting_id: str,
        before_sequence: int = Query(..., ge=1),
        limit: int = Query(200, ge=1, le=200),
        current_user: User = Depends(get_current_user),
):
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting or meeting.status != MeetingStatus.ACTIVE.value:
        raise HTTPException(status_code=403, detail="无权访问或会议已结束")
    page = await asyncio.to_thread(
        meeting_manager.get_transcript_page,
        meeting_id,
        before_sequence=before_sequence,
        limit=limit,
    )
    return resp_200(data={"items": page.items, "has_more": page.has_more})


@router.post("/status", summary="批量查询会议状态（轮询）")
async def get_meeting_status(
        body: MeetingStatusRequest,
        current_user: User = Depends(get_current_user),
):
    """
    批量查询会议当前状态，供前端轮询后台解析进度。
    传入 meeting_ids 列表，返回每个会议的状态码、状态描述、关联 task_id。
    """
    meeting_ids = body.meeting_ids
    if not meeting_ids:
        raise HTTPException(status_code=400, detail="meeting_ids 不能为空")

    status_labels = {
        MeetingStatus.ACTIVE.value: "会议进行中",
        MeetingStatus.END_AND_ANALYZE.value: "后台解析中",
        MeetingStatus.FINISH.value: "解析完成",
        MeetingStatus.ERROR.value: "解析异常",
    }

    results = []
    for m_id in meeting_ids:
        meeting = MeetingDao.get_by_id(m_id=m_id, user_id=current_user.id)
        if not meeting:
            continue
        results.append({
            "meeting_id": meeting.id,
            "meeting_name": meeting.meeting_name,
            "status": meeting.status,
            "status_label": status_labels.get(meeting.status, "未知状态"),
            "task_id": meeting.task_id,
            "need_summary": meeting.need_summary if meeting.need_summary is not None else True,
        })

    return resp_200(data=results)


@router.get("/{meeting_id}/result", summary="查询会议解析结果")
async def get_meeting_result(
        meeting_id: str,
        task_id: str | None = Query(None),
        current_user: User = Depends(get_current_user),
):
    """
    根据 meeting_id 和 task_id 查询后台任务解析的详细结果。
    校验用户对 meeting 的访问权限后，通过 TranscriptionDao.get_by_id 获取完整结果。
    """
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting:
        raise HTTPException(status_code=403, detail="无权访问或会议不存在")

    # 未传 task_id 则取 meeting 关联的 task_id
    query_task_id = task_id or meeting.task_id
    if not query_task_id:
        raise HTTPException(status_code=400, detail="会议暂无解析任务")

    # 若传了 task_id，校验与 meeting 绑定的 task_id 一致（防止越权）
    if task_id and task_id != meeting.task_id:
        raise HTTPException(status_code=403, detail="task_id 与会议不匹配")

    transcription = TranscriptionDao.get_by_id(t_id=query_task_id, user_id=current_user.id)
    if not transcription:
        raise HTTPException(status_code=404, detail="解析结果不存在")

    return resp_200(data={
        "meeting_id": meeting.id,
        "meeting_name": meeting.meeting_name,
        "task_id": transcription.id,
        "task_name": transcription.task_name,
        "status": transcription.status,
        "task_result": transcription.task_result,
        "file_url": transcription.file_url,
        "realtime_asr_text": transcription.realtime_asr_text,
        "note": transcription.note,
        "need_summary": meeting.need_summary if meeting.need_summary is not None else True,
        "create_time": transcription.create_time.strftime("%Y-%m-%d %H:%M:%S") if transcription.create_time else None,
        "update_time": transcription.update_time.strftime("%Y-%m-%d %H:%M:%S") if transcription.update_time else None,
    })


@router.put("/{meeting_id}/note", summary="保存会议笔记")
async def update_meeting_note(
        meeting_id: str,
        body: MeetingNoteRequest,
        current_user: User = Depends(get_current_user),
):
    """
    保存当前用户对会议纪要的手写笔记。
    - 会议进行中（ACTIVE 且尚未创建 Transcription）：暂存到 Redis，会议结束时写入 Transcription.note
    - 会议已结束：直接更新 Transcription.note
    """
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting:
        raise HTTPException(status_code=403, detail="无权访问或会议不存在")

    if not meeting.task_id:
        if meeting.status != MeetingStatus.ACTIVE.value:
            raise HTTPException(status_code=400, detail="会议暂无解析任务")
        key = _live_note_key(meeting_id)
        try:
            await asyncio.to_thread(
                redis_client.set, key, body.note, _LIVE_NOTE_TTL_SECONDS
            )
        except Exception as exc:
            logger.error(f"暂存会议 {meeting_id} 笔记失败: {exc}")
            raise HTTPException(status_code=500, detail="笔记保存失败") from exc
        logger.info(f"用户 {current_user.id} 暂存会议 {meeting_id} 笔记")
        return resp_200(data={"note": body.note}, message="笔记已保存")

    transcription = TranscriptionDao.get_by_id(t_id=meeting.task_id, user_id=current_user.id)
    if not transcription:
        raise HTTPException(status_code=404, detail="解析结果不存在")

    transcription.note = body.note
    TranscriptionDao.update(transcription)
    logger.info(f"用户 {current_user.id} 更新会议 {meeting_id} 笔记")
    return resp_200(data={"note": transcription.note}, message="笔记已保存")


@router.post("/{meeting_id}/end", summary="结束会议（仅主持人）")
async def end_meeting(
        meeting_id: str,
        current_user: User = Depends(get_current_user),
):
    """
    主持人结束会议：
    1. 关闭所有参会者连接与 PCM 录音
    2. ffmpeg 合并多路音频为 MP3
    3. 上传 OSS 获取公网 URL
    4. 创建 Transcription 记录（user_ids = 全体参会者）
    5. 触发 Celery 转录任务（整段转写 + 说话人分离 + AI 纪要）
    6. 更新 Meeting 状态 + 关联 task_id
    7. 广播 meeting_ended 给全体参会者
    """
    meeting = MeetingDao.get_by_id(m_id=meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="会议不存在")
    if meeting.host_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅主持人可结束会议")
    if meeting.status != MeetingStatus.ACTIVE.value:
        raise HTTPException(status_code=400, detail="会议已结束")

    # Claim the room and durably leave ACTIVE before any merge/upload await.
    # This prevents a reconnect from creating a new room while the old room is
    # already being finalized in the background.
    claim_generation = _claim_meeting_end(meeting_id)
    if claim_generation is None:
        raise HTTPException(status_code=400, detail="会议正在结束或无活动会议房间")

    # 0. 先广播 meeting_ended（必须在 end_meeting pop 房间之前），
    #    确保剩余参会者收到通知立刻停止音频并退出会议室
    t_id = uuid.uuid4().hex
    meeting_manager.broadcast_meeting_ended(meeting_id, t_id)

    # 1. 关闭所有连接，收集录音信息（完整转录仍保存在 Redis）
    room = meeting_manager.get_room(meeting_id)
    room_started_at = room.started_at if room is not None else None
    participants_info = meeting_manager.end_meeting(
        meeting_id, claim_generation=claim_generation
    )
    logger.info(f"会议 {meeting_id} 收集到 {len(participants_info)} 路录音")

    if not participants_info:
        MeetingDao.update_status(meeting_id, MeetingStatus.ERROR.value)
        raise HTTPException(status_code=400, detail="会议无录音数据")

    # 记录会议时长（以房间时钟为准，无房间时回退转录时间戳）
    if room_started_at is not None:
        MeetingDao.update_duration(meeting_id, int(max(0, time.time() - room_started_at)))

    # 执行共享的结束会议逻辑（使用预生成的 t_id）
    task_id = await _execute_end_meeting(
        meeting_id, participants_info, meeting, task_id=t_id
    )

    if task_id:
        if meeting.need_summary:
            return resp_200(data={"task_id": task_id, "need_summary": True}, message="会议已结束，正在生成纪要")
        else:
            return resp_200(data={"task_id": task_id, "need_summary": False}, message="会议已结束")
    else:
        return resp_200(data={"task_id": None, "need_summary": meeting.need_summary}, message="会议已结束")


@router.put("/{meeting_id}", summary="重命名会议（仅主持人）")
async def rename_meeting(
        meeting_id: str,
        body: MeetingRenameRequest,
        current_user: User = Depends(get_current_user),
):
    """重命名会议，仅主持人可操作。"""
    new_name = (body.meeting_name or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="会议名称不能为空")
    if len(new_name) > 255:
        raise HTTPException(status_code=400, detail="会议名称过长")
    meeting = MeetingDao.get_by_id(m_id=meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="会议不存在")
    if meeting.host_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅主持人可重命名会议")
    if not MeetingDao.update_name(meeting_id, new_name):
        raise HTTPException(status_code=500, detail="重命名失败")
    return resp_200(data={"id": meeting_id, "meeting_name": new_name}, message="重命名成功")


@router.delete("/{meeting_id}", summary="软删除会议（仅主持人）")
async def delete_meeting(
        meeting_id: str,
        current_user: User = Depends(get_current_user),
):
    """
    软删除会议：将 is_delete 设为 -1，同时联动软删除关联的 Transcription。
    仅主持人可操作。
    """
    meeting = MeetingDao.get_by_id(m_id=meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="会议不存在")
    if meeting.host_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅主持人可删除会议")
    if meeting.is_delete == MeetingDelete.DELETED.value:
        raise HTTPException(status_code=400, detail="会议已被删除")

    # 软删除 Meeting
    success = MeetingDao.soft_delete(meeting_id, user_id=current_user.id)
    if not success:
        raise HTTPException(status_code=500, detail="删除会议失败")

    # 联动软删除关联的 Transcription
    if meeting.task_id:
        TranscriptionDao.soft_delete_by_task_id(meeting.task_id)
        logger.info(f"会议 {meeting_id} 已软删除，联动删除转录记录 {meeting.task_id}")
    else:
        logger.info(f"会议 {meeting_id} 已软删除（无关联转录记录）")

    return resp_200(message="会议已删除")


@router.post('/start_task', description="上传语音文件")
async def upload_file(
        audio_file: UploadFile = File(...),
        task_name: str | None = Form(None),
        current_user: User = Depends(get_current_user)
):
    # 获取原始文件扩展名（如 .mp3 / .wav）
    file_ext = os.path.splitext(audio_file.filename)[1] or ".mp3"

    # 生成唯一临时文件名
    temp_filename = f"{uuid.uuid4().hex}{file_ext}"

    # 创建完整临时文件路径
    tmp_path = os.path.join(tempfile.gettempdir(), temp_filename)

    logger.info(f"⬇️ 接口调用成功，开始接收上传语音文件: {audio_file.filename}")

    try:
        # Step 1. 异步写入临时文件
        async with aiofiles.open(tmp_path, "wb") as f:
            while chunk := await audio_file.read(8192):
                await f.write(chunk)

        logger.info(f"✅ 文件已保存到本地临时路径: {tmp_path}")

        # Step 2. 根据临时文件的保存路径 获取公网的文件地址 public_url
        public_url = TmpFilesUploader.upload_from_temp_path(temp_path=tmp_path)

        # 创建任务对象（绑定当前用户为首个有权用户）
        t_id = uuid.uuid4().hex
        TranscriptionDao.add(Transcription(
            id=t_id,
            task_name=task_name,
            user_ids=[current_user.id],
            status=Status.PENDING.value,
            task_result=None,
            is_delete=Delete.NOT.value
        ))

        # 同步创建 Meeting 记录，状态为 END_AND_ANALYZE
        # 上传语音文件场景下，无需实时会议流程，直接进入后台解析
        meeting_id = uuid.uuid4().hex
        MeetingDao.add(Meeting(
            id=meeting_id,
            meeting_name=task_name or f"{current_user.username}的语音会议",
            host_user_id=current_user.id,
            user_ids=[current_user.id],
            status=MeetingStatus.END_AND_ANALYZE.value,
            task_id=t_id,
            need_summary=True,
            source="upload",
        ))
        logger.info(f"已同步创建 Meeting 与 Transcription 对象: meeting_id={meeting_id} task_id={t_id}")

        # Step 3. 将公网的地址传入工作流 交给AI执行任务
        transcription.delay(public_url, t_id)
        return resp_200(data=meeting_id, message="添加成功")

    except Exception as e:
        logger.exception("❌ 文件上传处理失败")
        return {
            "success": False,
            "message": str(e),
        }
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
                logger.info(f"🧹 已删除临时文件: {tmp_path}")
        except Exception as e:
            logger.warning(f"⚠️ 删除临时文件失败: {e}")


@router.websocket("/ws/realtime")
async def websocket_endpoint(
        websocket: WebSocket,
        token: str | None = Query(None),
        meeting_id: str | None = Query(None),
        last_sequence: int | None = Query(None, ge=0),
):
    """
    实时语音转写 WebSocket（会议模式）。
    - 解析 User、加入房间、广播带说话人标签的转写、服务端录制 PCM、路由 WebRTC 信令
    """
    # WebSocket 无法返回标准 401，采用自定义关闭码 4401 表示认证失败
    if not token:
        await websocket.accept()
        await websocket.close(code=4401)
        logger.warning("🔒 WebSocket 连接因未提供 Token 被拒绝")
        return
    try:
        payload = decode_token(token, expected_type=TOKEN_TYPE_ACCESS)
    except HTTPException:
        await websocket.accept()
        await websocket.close(code=4401)
        logger.warning("🔒 WebSocket 连接因 Token 无效或过期被拒绝")
        return

    await websocket.accept()

    if not meeting_id:
        await websocket.close(code=4400)
        logger.warning("🔒 WebSocket 连接因未提供 meeting_id 被拒绝（仅支持会议模式）")
        return

    await _meeting_websocket_loop(
        websocket, meeting_id, payload, last_sequence=last_sequence
    )


async def _meeting_websocket_loop(
    websocket: WebSocket,
    meeting_id: str,
    token_payload: dict,
    *,
    last_sequence: int | None = None,
):
    """会议模式实时转写：加入房间、广播带说话人标签的转写、录制 PCM、路由 WebRTC 信令。"""
    # 1. 从 token 解析用户身份
    user_id = token_payload.get("user_id")
    if user_id is None:
        await websocket.close(code=4401)
        logger.warning("🔒 会议 WS: token 中无 user_id")
        return
    user = UserDao.get_by_id(user_id)
    if not user:
        await websocket.close(code=4401)
        logger.warning(f"🔒 会议 WS: 用户不存在 user_id={user_id}")
        return

    # 2. 校验会议存在且进行中
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=user_id)
    if not meeting:
        # [判断用户是否加入过会议] 用户不在 user_ids 中，说明是第一次进入会议，尝试自动加入
        meeting = MeetingDao.get_by_id(m_id=meeting_id)
        if not meeting:
            await websocket.close(code=4404)
            logger.warning(f"🔒 会议 WS: 会议不存在 meeting_id={meeting_id}")
            return
        MeetingDao.add_participant(meeting_id, user_id)
        meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=user_id)

    if meeting.status != MeetingStatus.ACTIVE.value:
        await websocket.close(code=4403)
        logger.warning(f"🔒 会议 WS: 会议已结束 meeting_id={meeting_id}")
        return

    loop = asyncio.get_running_loop()
    username = user.username

    # 3. 创建 DashScope 会话 + 会议回调
    dashscope_config = settings.get_dashscope_config()
    workspace_id = dashscope_config.get("workspace_id", "")
    ws_url = f'wss://{workspace_id}.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime' if workspace_id else None
    # 所有连接必须先取得同一个房间起点；首位参会者在此原子创建房间，
    # 后加入与重连连接复用该 started_at。
    room = meeting_manager.create_room(meeting_id)
    room_started_at = room.started_at
    callback = MeetingCallback(
        manager=meeting_manager,
        meeting_id=meeting_id,
        user_id=user_id,
        username=username,
        room_started_at=room_started_at,
        websocket=websocket,
    )
    def handle_asr_status(status: str, details: dict):
        """Record provider health without exposing credentials or killing signaling."""
        if status == "connected":
            logger.info(
                f"[Meeting] DashScope 会话已就绪: meeting={meeting_id} user={username}"
            )
        elif status in {"provider_error", "reconnecting", "buffer_overflow"}:
            logger.warning(
                f"[Meeting] ASR 状态: meeting={meeting_id} user={username} "
                f"status={status} phase={details.get('phase')} "
                f"failure={details.get('failure')} dropped={details.get('dropped_chunks')}"
            )

    # Provider connect/update/append are synchronous SDK calls. Keep all of
    # them on a dedicated worker so participant registration and WebRTC
    # signaling are immediate, and buffer startup/reconnect PCM in FIFO order.
    conversation = ResilientRealtimeASRSession(
        OmniRealtimeConversation,
        conversation_kwargs={
            "model": "qwen3-asr-flash-realtime",
            "callback": callback,
            "api_key": dashscope_config.get("api_key"),
            "url": ws_url,
        },
        session_kwargs={
            "output_modalities": [MultiModality.TEXT],
            "enable_input_audio_transcription": True,
            "transcription_params": TranscriptionParams(
                language="zh",
                sample_rate=16000,
                input_audio_format="pcm",
            ),
            "enable_turn_detection": True,
            "turn_detection_type": "server_vad",
        },
        status_callback=handle_asr_status,
        # ScriptProcessor emits roughly four 4096-sample chunks per second.
        # Ten seconds covers normal startup while drop-oldest prevents stale
        # transcript catch-up from drifting far behind live audio.
        max_buffer_chunks=40,
        worker_name=f"meeting-asr-{meeting_id[:8]}-{user_id}",
    )

    try:
        # 4. 先加入房间（开 PCM 录音文件、记 join_offset），不要让外部 ASR
        # 初始化阻塞参与者列表和 WebRTC 协商。
        meeting_manager.add_participant(
            meeting_id=meeting_id,
            websocket=websocket,
            user_id=user_id,
            username=username,
            conversation=conversation,
            loop=loop,
            avatar=user.avatar,
        )

        # 用一次快照同时初始化共享会议时钟和已完成转录。该连接已经注册，
        # 因此快照边界之后的新转录仍会通过实时广播送达客户端。
        state_snapshot = meeting_manager.get_state_snapshot(
            meeting_id, last_sequence=last_sequence
        )
        if state_snapshot is not None:
            await websocket.send_json(state_snapshot)

        # 向新加入者发送当前房间已有参与者列表
        # （解决竞态：后加入者可能错过之前的 participant_joined 广播）
        current_participants = meeting_manager.get_participants(meeting_id)
        await websocket.send_json({
            "type": "participants_list",
            "participants": current_participants,
        })

        # 广播加入事件给其他参会者
        meeting_manager.broadcast_participant_event(meeting_id, user_id, username, joined=True, avatar=user.avatar)

        # 房间和信令已就绪后再异步启动 ASR；启动期间收到的 PCM 会被缓存。
        conversation.start()

        # 5. 接收循环：同时处理二进制(音频)和文本(信令)
        while True:
            msg = await websocket.receive()

            # 处理断连消息（前端 ws.close() 触发），避免下次 receive() 抛 RuntimeError
            if msg.get("type") == "websocket.disconnect":
                break

            if "bytes" in msg:
                data = msg["bytes"]
                if data:
                    capture_session_id = None
                    start_sample = None
                    if data.startswith(b"MPC1"):
                        try:
                            positioned_frame = decode_meeting_pcm_frame(data)
                        except ValueError as exc:
                            logger.warning(
                                f"[Meeting] 丢弃非法时间化 PCM 帧: "
                                f"meeting={meeting_id} user={username} error={exc}"
                            )
                            continue
                        data = positioned_frame.pcm
                        capture_session_id = positioned_frame.capture_session_id
                        start_sample = positioned_frame.start_sample

                    frame_size = len(data)
                    if (
                        frame_size > MAX_MEETING_PCM_FRAME_BYTES
                        or frame_size % 2 != 0
                    ):
                        logger.warning(
                            f"[Meeting] 丢弃非法 PCM 帧: meeting={meeting_id} "
                            f"user={username} bytes={frame_size}"
                        )
                        continue
                    audio_b64 = base64.b64encode(data).decode('ascii')
                    conversation.append_audio(audio_b64)
                    # 同时写入 PCM 录音文件
                    meeting_manager.write_audio_chunk(
                        meeting_id,
                        user_id,
                        data,
                        websocket=websocket,
                        capture_session_id=capture_session_id,
                        start_sample=start_sample,
                    )
                else:
                    break

            elif "text" in msg:
                text_msg = msg["text"]
                try:
                    signal = json.loads(text_msg)
                    to_user_id = signal.get("to_user_id")
                    signal_type = signal.get("signal_type")  # offer / answer / ice
                    signal_data = signal.get("data")
                    if to_user_id is not None and signal_type:
                        meeting_manager.route_signal(
                            meeting_id, user_id, username,
                            to_user_id, signal_type, signal_data,
                            source_websocket=websocket,
                        )
                except json.JSONDecodeError:
                    logger.warning(f"[Meeting] 无效信令消息: {text_msg[:200]}")

    except WebSocketDisconnect:
        logger.info(f"[Meeting] 参会者断开: meeting={meeting_id} user={username}")
    except RuntimeError as e:
        # Starlette: 前端正常 ws.close() 后，下一次 receive() 抛出 RuntimeError，属正常断连
        logger.info(f"[Meeting] 参会者断开 (Normal close): meeting={meeting_id} user={username}, {e}")
    except Exception as e:
        logger.error(f"[Meeting] WS 异常: meeting={meeting_id} user={username}, {e!r}")
    finally:
        # 6. 清理：移除参会者、关 PCM、关 DashScope、广播离开
        _conn, is_last = meeting_manager.remove_participant(
            meeting_id, user_id, websocket=websocket
        )
        # conn=None 表示房间已不存在（可能已被 end_meeting 清理），无需调度 auto_end
        if _conn is None:
            logger.info(
                f"[Meeting] 参会者 {username} 离开，房间已结束: meeting={meeting_id}"
            )
        elif is_last:
            # Give transient disconnects time to reconnect. add_participant
            # cancels this task and increments the room generation; even if a
            # cancellation races with wake-up, the stale generation cannot
            # claim the reconnected room.
            scheduled = meeting_manager.schedule_auto_end(
                meeting_id,
                auto_end_meeting,
                delay_seconds=MEETING_AUTO_END_GRACE_SECONDS,
            )
            if scheduled:
                logger.info(
                    f"[Meeting] 最后一名参会者离开，{MEETING_AUTO_END_GRACE_SECONDS:.0f}s "
                    f"后自动结束: meeting={meeting_id}"
                )
        else:
            logger.info(f"[Meeting] 参会者 {username} 离开，房间仍有其他参会者: meeting={meeting_id}")


def _claim_meeting_end(
        meeting_id: str,
        *,
        expected_generation: int | None = None,
        require_empty: bool = False,
) -> int | None:
    """Claim the in-memory room and persist the non-ACTIVE gate synchronously."""
    claim_generation = meeting_manager.begin_end(
        meeting_id,
        expected_generation=expected_generation,
        require_empty=require_empty,
    )
    if claim_generation is None:
        return None
    try:
        MeetingDao.update_status(meeting_id, MeetingStatus.END_AND_ANALYZE.value)
    except Exception:
        meeting_manager.abort_end(meeting_id, claim_generation)
        raise
    return claim_generation


async def auto_end_meeting(
        meeting_id: str,
        expected_generation: int | None = None,
) -> bool:
    """
    自动结束会议：当最后一名参会者离开房间时调用。

    与房主主动结束的区别：
    - 不做权限校验（非主动调用）

    需要复用 _execute_end_meeting 的合并+上传逻辑。
    返回是否成功触发了转录任务。
    """
    # 查会议（不带 user_id 过滤，因为是系统内部调用）
    meeting = MeetingDao.get_by_id(m_id=meeting_id)
    if not meeting:
        logger.warning(f"[AutoEnd] 会议不存在: {meeting_id}")
        return False
    
    if meeting.status != MeetingStatus.ACTIVE.value:
        logger.info(f"[AutoEnd] 会议已结束或异常，跳过: {meeting_id} status={meeting.status}")
        return False
    
    # The grace timer may be stale after a reconnect. Claiming with its room
    # generation and an empty-room precondition makes that timer a no-op.
    claim_generation = _claim_meeting_end(
        meeting_id,
        expected_generation=expected_generation,
        require_empty=True,
    )
    if claim_generation is None:
        logger.info(
            f"[AutoEnd] 宽限期任务已失效或房间重新有人加入: {meeting_id} "
            f"generation={expected_generation}"
        )
        return False
    
    # 收集录音信息（如果房间还存在，end_meeting 会清理房间录音）
    room = meeting_manager.get_room(meeting_id)
    room_started_at = room.started_at if room is not None else None
    participants_info = meeting_manager.end_meeting(
        meeting_id, claim_generation=claim_generation
    )
    logger.info(f"[AutoEnd] 会议 {meeting_id} 自动结束，收集到 {len(participants_info)} 路录音")

    if room_started_at is not None:
        MeetingDao.update_duration(meeting_id, int(max(0, time.time() - room_started_at)))
    
    if not participants_info:
        logger.warning(f"[AutoEnd] 会议无录音数据，标为异常: {meeting_id}")
        MeetingDao.update_status(meeting_id, MeetingStatus.ERROR.value)
        return False
    
    # 复用 _execute_end_meeting 的合并+上传+任务逻辑
    task_id = await _execute_end_meeting(meeting_id, participants_info, meeting)
    logger.info(f"[AutoEnd] 会议 {meeting_id} 自动结束成功，task_id={task_id}, need_summary={meeting.need_summary}")
    return True


async def _execute_end_meeting(
        meeting_id: str,
        participants_info: list,
        meeting: Meeting,
        realtime_lines: list | None = None,
        task_id: str | None = None,
) -> str | None:
    """
    结束会议的核心逻辑：合并音频、OSS上传、创建Transcription、触发Celery、更新DB。
    供房主主动结束（end_meeting）和最后一人自动结束（auto_end）复用。
    返回 task_id（无需生成纪要时也返回 task_id，但不执行后台任务）。
    """
    # 如果调用方没有传入 realtime_lines（向后兼容），从 Redis 读取完整历史。
    if realtime_lines is None:
        realtime_lines = await asyncio.to_thread(
            _get_realtime_transcript, meeting_id
        )

    # 读取会议进行中暂存的笔记，写入 Transcription.note
    live_note = await _get_live_note_async(meeting_id) or None

    # 房间时钟未记录时，回退用实时转录时间戳推导会议时长
    if meeting.duration_seconds is None:
        derived_duration = _duration_from_transcript(None, realtime_lines)
        if derived_duration is not None:
            MeetingDao.update_duration(meeting_id, derived_duration)

    # 检查是否需要生成纪要
    if not meeting.need_summary:
        # 无需生成纪要：清理 PCM 文件，创建 Transcription 记录保存实时转录文本，不执行后台任务
        logger.info(f"会议 {meeting_id} 无需生成纪要，跳过转录任务")
        # 直接清理PCM音频数据，不生成纪要暂时没有必要将完整语音文件传入OSS
        # 后续如果需要用到完整的语音文件，再将该逻辑重新补充上
        _cleanup_pcm_files(meeting_id, participants_info)
        # 创建 Transcription 记录，保存实时转录文本
        t_id = task_id or uuid.uuid4().hex
        TranscriptionDao.add(Transcription(
            id=t_id,
            task_name=meeting.meeting_name,
            user_ids=meeting.user_ids,
            status=Status.COMPLETE.value,
            task_result=None,
            is_delete=Delete.NOT.value,
            realtime_asr_text=realtime_lines,
            note=live_note,
        ))
        # 数据库成功接管完整历史后再删除 Redis，失败时保留以便重试。
        await asyncio.to_thread(
            meeting_manager.delete_transcript_history, meeting_id
        )
        _clear_live_note(meeting_id)
        # 将实时转录文本存入向量数据库
        if realtime_lines:
            _store_realtime_vectors(meeting_id, realtime_lines)
        MeetingDao.update_status(meeting_id, MeetingStatus.FINISH.value)
        MeetingDao.update_task_id(meeting_id, t_id)
        return t_id

    # 实时转录已经是会议分析主数据。先创建任务并立即分析，耗时的音频
    # 合并/上传作为独立归档任务执行，不再阻塞会议纪要生成。
    t_id = task_id or uuid.uuid4().hex
    TranscriptionDao.add(Transcription(
        id=t_id,
        task_name=meeting.meeting_name,
        user_ids=meeting.user_ids,
        status=Status.PENDING.value,
        task_result=None,
        is_delete=Delete.NOT.value,
        file_url=None,
        realtime_asr_text=realtime_lines,
        note=live_note,
    ))
    # 数据库成功接管完整历史后再删除 Redis，失败时保留以便重试。
    await asyncio.to_thread(
        meeting_manager.delete_transcript_history, meeting_id
    )
    _clear_live_note(meeting_id)

    # 更新 Meeting 状态为 END_AND_ANALYZE，关联 task_id
    MeetingDao.update_status(meeting_id, MeetingStatus.END_AND_ANALYZE.value)
    MeetingDao.update_task_id(meeting_id, t_id)

    # 先投递分析，再投递归档；当前单 worker 部署下也会优先生成纪要。
    transcription.delay(None, t_id)
    archive_meeting_audio.delay(t_id, meeting_id, participants_info)
    logger.info(f"会议 {meeting_id} 分析与音频归档任务已提交: task_id={t_id}")

    return t_id


def _get_realtime_transcript(meeting_id: str) -> list:
    """从 Redis 中读取并格式化完整实时转录历史。"""
    # 读取失败必须向上传播：只有完整历史读取成功并写入 MySQL 后，
    # 才能删除 Redis 数据，否则会把临时故障误判成“无转录”。
    return meeting_manager.get_all_transcript_lines(meeting_id)


def _cleanup_pcm_files(meeting_id: str, participants_info: list):
    """
    会议结束后清理本地 PCM 录音文件。
    合并后的 mp3 已上传 OSS（URL 保存在 Transcription.file_url），无需保留本地原始 PCM。
    audio_merger.merge 内部已清理其生成的临时 WAV 文件，此处只清理服务端录音的 PCM 文件。
    """
    for p in participants_info:
        pcm_path = p.get("audio_file_path")
        if pcm_path and os.path.exists(pcm_path):
            try:
                os.remove(pcm_path)
                logger.info(f"已删除 PCM 文件: {pcm_path}")
            except Exception as e:
                logger.warning(f"删除 PCM 文件失败: {pcm_path}, {e}")


def _store_realtime_vectors(meeting_id: str, realtime_lines: list[str]) -> None:
    """将无需生成纪要时的实时转录文本存入向量数据库。

    仅存储带时间戳的句子和原文分块（无摘要/行动项/主题分段）。
    参考 task/tasks.py 中 _store_meeting_vectors 的入库逻辑。
    """
    collection_name = f"collection_meeting_{meeting_id}"
    db_manager.get_or_create_collection(name=collection_name)
    logger.info(f"实时转录向量集合创建成功，集合名称：{collection_name}")

    prefixed_sentences = [f"[带时间戳的会议记录]{s}" for s in realtime_lines]
    db_manager.add_documents(
        collection_name=collection_name,
        documents=prefixed_sentences,
        metadatas=[{"doc_type": "sentence"} for _ in realtime_lines],
        ids=[uuid.uuid4().hex for _ in realtime_lines],
    )
    logger.info(f"实时转录 sentence 入库: {len(realtime_lines)} 条")

    # 会议原文 chunk（仅提取文本内容，去掉时间戳和发言人前缀）
    # realtime_line 格式: [MM:SS ~ MM:SS] [username]: text
    def _extract_text(line: str) -> str:
        m = re.match(r'^\[[^\]]+\]\s*\[[^\]]+\]:\s*(.*)', line)
        return m.group(1) if m else line
    
    complete_text = "\n".join(_extract_text(line) for line in realtime_lines)
    chunks = Splitter.split_documents([Document(page_content=complete_text)])
    chunk_page_contents = [chunk.page_content for chunk in chunks]
    if chunk_page_contents:
        db_manager.add_documents(
            collection_name=collection_name,
            documents=chunk_page_contents,
            metadatas=[
                {"doc_type": "fine_chunk", "chunk_index": i, "meeting_id": meeting_id}
                for i in range(len(chunk_page_contents))
            ],
            ids=[uuid.uuid4().hex for _ in chunk_page_contents],
        )
        logger.info(f"实时转录 chunk 入库: {len(chunk_page_contents)} 条 (doc_type=fine_chunk)")
