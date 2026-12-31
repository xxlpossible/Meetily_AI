"""
会议管理 REST 接口：创建 / 加入 / 参与者列表 / 结束 / 列表。

路由前缀 /api/v1/meeting（router.py 的 /api/v1 + 本文件 /meeting）。
"""
import asyncio
import base64
import json
import os
import re
import secrets
import string
import tempfile
import time
import uuid
from datetime import datetime

import aiofiles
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
from core.database.models.meeting import (
    Meeting,
    MeetingDao,
    MeetingDelete,
    MeetingStatus,
    MinutesTemplate,
)
from core.cache.redis import redis_client
from core.database.models.minutes import Minutes, MinutesDao, MinutesStatus
from core.database.models.transcript_segment import TranscriptSegment, TranscriptSegmentDao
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
from services.qwen_streaming_asr import QwenStreamingASRClient, build_realtime_asr_url
from services.resilient_realtime_asr import ResilientRealtimeASRSession
from services.transcript_history_store import TranscriptHistoryStore
from settings import settings
from task.tasks import archive_meeting_audio, transcription
from app.api.deps import get_current_user
from utils.security import TOKEN_TYPE_ACCESS, decode_token
from utils.webrtc_ice import IceServerConfigurationError, get_ice_servers
from core.storage.uploader import TmpFilesUploader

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
    # 会议名称选填：不传时服务端生成默认名称 {创建人}_{创建日期}_{随机四位字符}
    meeting_name: str | None = None
    template: str = MinutesTemplate.DRUCKER.value  # 会议纪要模板 drucker/cornell/stakeholder/okr


_DEFAULT_NAME_ALPHABET = string.ascii_letters + string.digits


def _generate_default_meeting_name(username: str | None) -> str:
    """默认会议名称：{创建人}_{创建日期}_{随机四位字符（字母或数字）}。

    例：zhangsan_2026-12-30_a3K9
    """
    creator = (username or "user").strip() or "user"
    date_part = datetime.now().strftime("%Y-%m-%d")
    suffix = "".join(secrets.choice(_DEFAULT_NAME_ALPHABET) for _ in range(4))
    return f"{creator}_{date_part}_{suffix}"


_MEETING_NUMBER_PATTERN = re.compile(r"^\d{9}$")


def _generate_meeting_number() -> str:
    """生成 9 位纯数字会议号（首位非 0，保证始终为 9 位），全局唯一（含已软删除记录，避免唯一索引冲突）。"""
    for _ in range(20):
        number = str(secrets.randbelow(900_000_000) + 100_000_000)
        if not MeetingDao.exists_meeting_number(number):
            return number
    raise HTTPException(status_code=500, detail="会议号生成失败，请重试")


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


def _duration_from_segments(meeting_id: str) -> int | None:
    """从 transcript_segment 的最大 end_ms 推导会议时长（秒）。"""
    try:
        segments = TranscriptSegmentDao.get_all(meeting_id)
    except Exception:  # noqa: BLE001 —— 时长推导失败不影响响应
        return None
    max_end = max((int(seg.end_ms or seg.start_ms or 0) for seg in segments), default=0)
    return max_end // 1000 if max_end > 0 else None


def _format_ms(ms: int | None) -> str:
    """毫秒时间戳格式化为 MM:SS（用于 sentences_with_time 展示）。"""
    total = max(0, int(ms or 0)) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _serialize_minutes(minutes: Minutes) -> dict:
    """纪要记录的对外结构（与 /minutes 接口保持一致）。"""
    from agent.minutes.schemas import TEMPLATE_LABELS

    return {
        "id": minutes.id,
        "meeting_id": minutes.meeting_id,
        "template": minutes.template,
        "template_label": TEMPLATE_LABELS.get(minutes.template, minutes.template),
        "version": minutes.version,
        "content": minutes.content,
        "status": minutes.status,
        "is_generating": minutes.status == MinutesStatus.GENERATING.value,
        "error_message": minutes.error_message,
        "model": minutes.model,
        "create_time": minutes.create_time.strftime("%Y-%m-%d %H:%M:%S") if minutes.create_time else None,
        "update_time": minutes.update_time.strftime("%Y-%m-%d %H:%M:%S") if minutes.update_time else None,
    }


def _resolve_meeting_duration(m, task=None) -> int:
    """解析会议时长：优先使用落库字段，其次活跃房间时钟，最后回退转录句时间戳。"""
    if m.duration_seconds is not None:
        return max(0, int(m.duration_seconds))
    if m.status == MeetingStatus.ACTIVE.value:
        room = meeting_manager.get_room(m.id)
        if room is not None:
            return max(0, int(time.time() - room.started_at))
    derived = _duration_from_segments(m.id)
    if derived is not None:
        return derived
    return 0


def _resolve_meeting_source(m, task=None) -> str:
    """解析会议来源：显式字段优先，缺省按实时会议处理。"""
    if m.source in {"realtime", "upload"}:
        return m.source
    return "realtime"


# ----------------------------- 接口 ----------------------------- #

@router.post("/create", summary="创建会议")
async def create_meeting(
        body: CreateMeetingRequest,
        current_user: User = Depends(get_current_user),
):
    """会议发起人创建一场新会议，返回会议ID。"""
    template = body.template or MinutesTemplate.DRUCKER.value
    if template not in {item.value for item in MinutesTemplate}:
        raise HTTPException(status_code=400, detail=f"未知纪要模板: {template}")
    meeting_id = uuid.uuid4().hex
    meeting_number = _generate_meeting_number()
    meeting_name = (body.meeting_name or "").strip() or _generate_default_meeting_name(current_user.username)
    meeting = Meeting(
        id=meeting_id,
        meeting_name=meeting_name,
        meeting_number=meeting_number,
        host_user_id=current_user.id,
        user_ids=[current_user.id],
        status=MeetingStatus.ACTIVE.value,
        task_id=None,
        template=template,
        source="realtime",
    )
    MeetingDao.add(meeting)
    logger.info(
        f"创建会议: id={meeting_id} number={meeting_number} "
        f"host={current_user.username} name={meeting.meeting_name}"
    )
    return resp_200(data={
        "meeting_id": meeting_id,
        "meeting_number": meeting_number,
        "meeting_name": meeting.meeting_name,
        "host_user_id": current_user.id,
        "template": meeting.template,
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
            "meeting_number": m.meeting_number,
            "host_user_id": m.host_user_id,
            "status": m.status,
            "task_id": m.task_id,
            "template": m.template or MinutesTemplate.DRUCKER.value,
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


class JoinMeetingByNumberRequest(BaseModel):
    meeting_number: str


async def _build_join_payload(meeting: Meeting, current_user: User) -> dict:
    """加入会议并构造响应：写入 user_ids，返回当前活跃参会者列表（供 WebRTC mesh 建连）。"""
    # 加入会议（追加到 user_ids）
    MeetingDao.add_participant(meeting.id, current_user.id)

    # 返回当前活跃参会者（含自己，前端据此发起 WebRTC mesh）
    active = meeting_manager.get_participants(meeting.id)
    if not active:
        # 房间尚未有人连入 WS，从 DB user_ids 查用户信息
        active = []
        latest = MeetingDao.get_by_id(m_id=meeting.id) or meeting
        for uid in latest.user_ids or []:
            u = UserDao.get_by_id(uid)
            if u:
                active.append({"id": u.id, "name": u.username, "avatar": u.avatar})

    return {
        "meeting_id": meeting.id,
        "meeting_number": meeting.meeting_number,
        "meeting_name": meeting.meeting_name,
        "host_user_id": meeting.host_user_id,
        "is_host": meeting.host_user_id == current_user.id,
        "participants": active,
        "note": await _get_live_note_async(meeting.id),
    }


@router.post("/join-by-number", summary="通过会议号加入会议")
async def join_meeting_by_number(
        body: JoinMeetingByNumberRequest,
        current_user: User = Depends(get_current_user),
):
    """根据 9 位数字会议号查找会议并加入，返回真实会议ID与参会者信息。"""
    meeting_number = (body.meeting_number or "").strip()
    if not _MEETING_NUMBER_PATTERN.match(meeting_number):
        raise HTTPException(status_code=400, detail="会议号应为 9 位数字")
    meeting = MeetingDao.get_by_number(meeting_number)
    if not meeting:
        raise HTTPException(status_code=404, detail="会议号不存在")
    if meeting.status != MeetingStatus.ACTIVE.value:
        raise HTTPException(status_code=400, detail="会议已结束")
    return resp_200(data=await _build_join_payload(meeting, current_user))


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
    return resp_200(data=await _build_join_payload(meeting, current_user))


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


@router.get("/{meeting_id}/transcripts", summary="分页获取更早的转录句")
async def get_meeting_transcript_history(
        meeting_id: str,
        before_sequence: int = Query(..., ge=1),
        limit: int = Query(200, ge=1, le=200),
        current_user: User = Depends(get_current_user),
):
    """会议进行中从 Redis 实时历史分页；会议结束后从 transcript_segment 表分页。"""
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting:
        raise HTTPException(status_code=403, detail="无权访问或会议不存在")
    if meeting.status == MeetingStatus.ACTIVE.value:
        page = await asyncio.to_thread(
            meeting_manager.get_transcript_page,
            meeting_id,
            before_sequence=before_sequence,
            limit=limit,
        )
        return resp_200(data={"items": page.items, "has_more": page.has_more})

    rows = await asyncio.to_thread(
        TranscriptSegmentDao.get_by_meeting,
        meeting_id,
        before_sequence,
        limit + 1,
    )
    has_more = len(rows) > limit
    rows = rows[-limit:] if has_more else rows
    items = [
        {
            "sequence": seg.sequence,
            "speaker_id": seg.speaker_id,
            "speaker_name": seg.speaker_name,
            "text": seg.text,
            "start_ms": seg.start_ms,
            "end_ms": seg.end_ms,
            "word_timestamps": seg.word_timestamps,
            "is_final": True,
            "elapsed_seconds": int((seg.end_ms or 0) // 1000),
            "speech_start_seconds": float((seg.start_ms or 0) / 1000),
        }
        for seg in rows
    ]
    return resp_200(data={"items": items, "has_more": has_more})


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
            "template": meeting.template or MinutesTemplate.DRUCKER.value,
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

    # 转录句来自 transcript_segment（事实源），纪要来自 minutes 表最新版本
    segments = TranscriptSegmentDao.get_by_meeting(meeting.id)
    sentences_with_time = [
        f"[ {_format_ms(seg.start_ms)} ~ {_format_ms(seg.end_ms)} ] "
        f"{seg.speaker_name or seg.speaker_id or '未知发言人'} : {seg.text}"
        for seg in segments
    ]
    latest_minutes = MinutesDao.get_latest(meeting.id)

    return resp_200(data={
        "meeting_id": meeting.id,
        "meeting_name": meeting.meeting_name,
        "task_id": transcription.id,
        "task_name": transcription.task_name,
        "status": transcription.status,
        "template": meeting.template or MinutesTemplate.DRUCKER.value,
        "minutes": _serialize_minutes(latest_minutes) if latest_minutes else None,
        "segments": [
            {
                "sequence": seg.sequence,
                "speaker_id": seg.speaker_id,
                "speaker_name": seg.speaker_name,
                "text": seg.text,
                "start_ms": seg.start_ms,
                "end_ms": seg.end_ms,
                "word_timestamps": seg.word_timestamps,
            }
            for seg in segments
        ],
        "sentences_with_time": sentences_with_time,
        "file_url": transcription.file_url,
        "note": transcription.note,
        "error_message": transcription.error_message,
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

    # 定向更新 note，避免整对象 merge 覆盖并发归档的 file_url 或任务状态
    TranscriptionDao.update_note(meeting.task_id, body.note)
    logger.info(f"用户 {current_user.id} 更新会议 {meeting_id} 笔记")
    return resp_200(data={"note": body.note}, message="笔记已保存")


@router.post("/{meeting_id}/end", summary="结束会议（仅主持人）")
async def end_meeting(
        meeting_id: str,
        current_user: User = Depends(get_current_user),
):
    """
    主持人结束会议：
    1. 广播 meeting_ended 给全体参会者
    2. 关闭所有参会者连接并收集 PCM 录音信息
    3. 创建 Transcription 记录并关联 task_id，Meeting 置 END_AND_ANALYZE
    4. 投递 Celery：按所选模板生成纪要（并重建向量索引）+ 异步归档音频（合并/上传 OSS/回填 file_url）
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
        # 无 PCM 录音（如仅连接未采集音频）：已落库的转录句仍可生成纪要
        if TranscriptSegmentDao.get_max_sequence(meeting_id) > 0:
            logger.warning(f"会议 {meeting_id} 无录音数据但有转录句，继续生成纪要（不归档音频）")
            if room_started_at is not None:
                MeetingDao.update_duration(meeting_id, int(max(0, time.time() - room_started_at)))
            task_id = await _execute_end_meeting(
                meeting_id, [], meeting, task_id=t_id
            )
            return resp_200(data={"task_id": task_id, "template": meeting.template}, message="会议已结束，正在生成纪要")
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
        return resp_200(data={"task_id": task_id, "template": meeting.template}, message="会议已结束，正在生成纪要")
    else:
        return resp_200(data={"task_id": None, "template": meeting.template}, message="会议已结束")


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

    # 清理转录句与纪要（硬删，避免孤儿数据）
    try:
        TranscriptSegmentDao.delete_by_meeting(meeting_id)
        MinutesDao.delete_by_meeting(meeting_id)
    except Exception as exc:  # noqa: BLE001 —— 清理失败不影响软删结果
        logger.warning(f"会议 {meeting_id} 清理转录句/纪要失败: {exc}")

    return resp_200(message="会议已删除")


@router.post('/start_task', description="上传语音文件")
async def upload_file(
        audio_file: UploadFile = File(...),
        task_name: str | None = Form(None),
        template: str | None = Form(None),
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
        template = template or MinutesTemplate.DRUCKER.value
        if template not in {item.value for item in MinutesTemplate}:
            raise HTTPException(status_code=400, detail=f"未知纪要模板: {template}")
        TranscriptionDao.add(Transcription(
            id=t_id,
            task_name=task_name,
            user_ids=[current_user.id],
            status=Status.PENDING.value,
            is_delete=Delete.NOT.value,
            # 上传音频的 OSS 公共 URL 落库，详情页可直接回放并可做文字跟随
            file_url=public_url,
        ))

        # 同步创建 Meeting 记录，状态为 END_AND_ANALYZE
        # 上传语音文件场景下，无需实时会议流程，直接进入后台解析
        meeting_id = uuid.uuid4().hex
        MeetingDao.add(Meeting(
            id=meeting_id,
            meeting_name=(task_name or "").strip() or _generate_default_meeting_name(current_user.username),
            host_user_id=current_user.id,
            user_ids=[current_user.id],
            status=MeetingStatus.END_AND_ANALYZE.value,
            task_id=t_id,
            template=template,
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

    # 3. 创建 Qwen-Audio-ASR-Streaming 会话 + 会议回调
    dashscope_config = settings.get_dashscope_config()
    try:
        ws_url = build_realtime_asr_url(dashscope_config)
    except ValueError as exc:
        logger.error(f"[Meeting] 实时 ASR 端点配置错误: {exc}")
        await websocket.close(code=4500)
        return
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
                f"[Meeting] Qwen ASR 会话已就绪: meeting={meeting_id} user={username}"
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
        QwenStreamingASRClient,
        conversation_kwargs={
            "callback": callback,
            "api_key": dashscope_config.get("api_key"),
            "url": ws_url,
            "model": settings.realtime_asr_model,
            "sample_rate": 16000,
            "audio_format": "pcm",
            "vad_model": settings.realtime_asr_vad_model,
            "max_sentence_silence": settings.realtime_asr_max_sentence_silence,
            "language_hints": ["zh", "en"],
        },
        session_kwargs={},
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
        # 无 PCM 录音但有转录句：仍生成纪要（音频归档跳过）
        if TranscriptSegmentDao.get_max_sequence(meeting_id) > 0:
            logger.warning(f"[AutoEnd] 会议 {meeting_id} 无录音数据但有转录句，继续生成纪要")
            if room_started_at is not None:
                MeetingDao.update_duration(meeting_id, int(max(0, time.time() - room_started_at)))
            task_id = await _execute_end_meeting(meeting_id, [], meeting)
            logger.info(f"[AutoEnd] 会议 {meeting_id} 自动结束（无音频）: task_id={task_id}")
            return True
        logger.warning(f"[AutoEnd] 会议无录音数据，标为异常: {meeting_id}")
        MeetingDao.update_status(meeting_id, MeetingStatus.ERROR.value)
        return False
    
    # 复用 _execute_end_meeting 的合并+上传+任务逻辑
    task_id = await _execute_end_meeting(meeting_id, participants_info, meeting)
    logger.info(f"[AutoEnd] 会议 {meeting_id} 自动结束成功，task_id={task_id}, template={meeting.template}")
    return True


async def _execute_end_meeting(
        meeting_id: str,
        participants_info: list,
        meeting: Meeting,
        task_id: str | None = None,
) -> str | None:
    """
    结束会议的核心逻辑：创建 Transcription、触发 Celery（纪要生成 + 音频归档）、更新 DB。
    所有会议结束一律生成纪要、一律归档音频（供详情页回放与文字跟随）。
    供房主主动结束（end_meeting）和最后一人自动结束（auto_end）复用。
    """
    # 读取会议进行中暂存的笔记，写入 Transcription.note
    live_note = await _get_live_note_async(meeting_id) or None

    # 房间时钟未记录时，回退用已落库的转录句时间戳推导会议时长
    if meeting.duration_seconds is None:
        derived_duration = _duration_from_segments(meeting_id)
        if derived_duration is not None:
            MeetingDao.update_duration(meeting_id, derived_duration)

    # 转录句已由实时回调逐句落库 transcript_segment；
    # 先创建转录记录并立即投递纪要生成，耗时的音频合并/上传作为独立归档任务执行。
    t_id = task_id or uuid.uuid4().hex
    TranscriptionDao.add(Transcription(
        id=t_id,
        task_name=meeting.meeting_name,
        user_ids=meeting.user_ids,
        status=Status.PENDING.value,
        is_delete=Delete.NOT.value,
        file_url=None,
        note=live_note,
    ))
    _clear_live_note(meeting_id)

    # 更新 Meeting 状态为 END_AND_ANALYZE，关联 task_id
    MeetingDao.update_status(meeting_id, MeetingStatus.END_AND_ANALYZE.value)
    MeetingDao.update_task_id(meeting_id, t_id)

    # 先投递纪要生成，再投递归档（无录音时跳过归档）；当前部署下也会优先生成纪要。
    transcription.delay(None, t_id)
    if participants_info:
        archive_meeting_audio.delay(t_id, meeting_id, participants_info)
    logger.info(f"会议 {meeting_id} 纪要与音频归档任务已提交: task_id={t_id}")

    return t_id
