"""会议纪要 REST 接口：查询最新/指定版本、版本列表、切换模板重新生成。

纪要由 Celery 任务 generate_meeting_minutes 异步生成，接口在 regenerate 时
创建 generating 记录并投递任务，前端轮询 GET /minutes/{meeting_id} 获取状态。
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from pydantic import BaseModel

from agent.minutes.schemas import TEMPLATE_LABELS, TEMPLATE_SCHEMAS
from app.api.deps import get_current_user
from app.api.schemas import resp_200
from core.database.models.meeting import Meeting, MeetingDao, MeetingStatus, MinutesTemplate
from core.database.models.minutes import Minutes, MinutesDao, MinutesStatus
from core.database.models.user import User
from task.tasks import generate_meeting_minutes

router = APIRouter(prefix="/minutes", tags=["纪要"])


class RegenerateMinutesRequest(BaseModel):
    template: str = MinutesTemplate.DRUCKER.value


def _serialize(minutes: Minutes) -> dict:
    return {
        "id": minutes.id,
        "meeting_id": minutes.meeting_id,
        "template": minutes.template,
        "template_label": TEMPLATE_LABELS.get(minutes.template, minutes.template),
        "version": minutes.version,
        "content": minutes.content,
        "status": minutes.status,
        "error_message": minutes.error_message,
        "model": minutes.model,
        "create_time": minutes.create_time.strftime("%Y-%m-%d %H:%M:%S") if minutes.create_time else None,
        "update_time": minutes.update_time.strftime("%Y-%m-%d %H:%M:%S") if minutes.update_time else None,
    }


def _serialize_version(minutes: Minutes) -> dict:
    return {
        "id": minutes.id,
        "template": minutes.template,
        "template_label": TEMPLATE_LABELS.get(minutes.template, minutes.template),
        "version": minutes.version,
        "status": minutes.status,
        "error_message": minutes.error_message,
        "create_time": minutes.create_time.strftime("%Y-%m-%d %H:%M:%S") if minutes.create_time else None,
    }


@router.get("/detail/{minutes_id}", summary="查询单条纪要")
async def get_minutes_detail(
    minutes_id: str,
    current_user: User = Depends(get_current_user),
):
    minutes = MinutesDao.get_by_id(minutes_id)
    if minutes is None:
        raise HTTPException(status_code=404, detail="纪要不存在")
    meeting = MeetingDao.get_by_id(m_id=minutes.meeting_id, user_id=current_user.id)
    if meeting is None:
        raise HTTPException(status_code=403, detail="无权访问该纪要")
    return resp_200(data=_serialize(minutes))


@router.get("/{meeting_id}", summary="查询会议最新纪要及版本列表")
async def get_meeting_minutes(
    meeting_id: str,
    template: str | None = Query(None, description="指定模板，默认取会议当前模板"),
    version: int | None = Query(None, ge=1, description="指定版本号（与 template 组合或按当前模板）"),
    current_user: User = Depends(get_current_user),
):
    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting:
        raise HTTPException(status_code=403, detail="无权访问或会议不存在")

    wanted_template = template or meeting.template or MinutesTemplate.DRUCKER.value
    if template is not None and template not in TEMPLATE_SCHEMAS:
        raise HTTPException(status_code=400, detail="未知纪要模板")

    versions = MinutesDao.list_versions(meeting_id)
    if version is not None:
        current = next(
            (v for v in versions if v.template == wanted_template and v.version == version),
            None,
        )
    else:
        current = next((v for v in versions if v.template == wanted_template), None)
        if current is None and template is None and versions:
            current = versions[0]

    return resp_200(data={
        "meeting_id": meeting.id,
        "meeting_template": meeting.template,
        "templates": [
            {"value": value, "label": TEMPLATE_LABELS.get(value, value)}
            for value in TEMPLATE_SCHEMAS
        ],
        "current": _serialize(current) if current else None,
        "versions": [_serialize_version(v) for v in versions],
    })


@router.post("/{meeting_id}/regenerate", summary="切换模板/重新生成纪要")
async def regenerate_meeting_minutes(
    meeting_id: str,
    body: RegenerateMinutesRequest,
    current_user: User = Depends(get_current_user),
):
    template = (body.template or "").strip()
    if template not in TEMPLATE_SCHEMAS:
        raise HTTPException(status_code=400, detail=f"未知纪要模板: {template}")

    meeting = MeetingDao.get_by_id(m_id=meeting_id, user_id=current_user.id)
    if not meeting:
        raise HTTPException(status_code=403, detail="无权访问或会议不存在")
    if meeting.status not in {MeetingStatus.FINISH.value, MeetingStatus.ERROR.value}:
        raise HTTPException(status_code=409, detail="会议尚未结束，暂不能生成纪要")

    if meeting.template != template:
        MeetingDao.update_template(meeting_id, template)

    from agent.minutes.service import MinutesGenerationService
    service = MinutesGenerationService(enqueue_indexing=None)
    minutes, reused = service.prepare(meeting_id, template)
    # 复用残留 generating 记录（如 worker 崩溃遗留）时也重新投递，避免卡死
    if not reused or minutes.status == MinutesStatus.GENERATING.value:
        try:
            generate_meeting_minutes.delay(minutes.id)
        except Exception as exc:  # noqa: BLE001 —— 队列不可用时给出明确错误
            raise HTTPException(status_code=503, detail=f"纪要任务投递失败: {exc}") from exc
        logger.info(
            "用户 {} 触发纪要生成: meeting={} template={} minutes_id={}",
            current_user.id, meeting_id, template, minutes.id,
        )
    return resp_200(data=_serialize(minutes), message="纪要生成中" if not reused else "纪要正在生成中")
