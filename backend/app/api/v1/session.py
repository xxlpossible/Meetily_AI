"""
会话管理 REST 接口：list / update / delete。

会话在首条聊天消息（/chat/sse/chat 或 /chat/temp/question）时自动创建，无 add 接口。
- need_kb 已移除（知识库按 knowledge_ids 非空决定）
- scope：global 全局对话 / meeting_live 会中 / meeting_minutes 纪要页
"""

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel

from app.api.schemas import resp_200
from core.database.models.chat_session import ChatSessionDao
from core.database.models.user import User
from app.api.deps import get_current_user

router = APIRouter(prefix="/session", tags=["session"])


class SessionListResponse(BaseModel):
    """会话列表响应项"""
    session_id: str
    session_name: str | None
    scope: str
    meeting_id: str | None
    is_default: bool
    enable_thinking: bool
    meeting_ids: list[str] | None
    knowledge_ids: list[str] | None
    user_id: int
    create_time: str | None
    update_time: str | None


class SessionUpdateRequest(BaseModel):
    """更新会话请求体"""
    session_id: str
    session_name: str | None = None
    meeting_ids: list[str] | None = None
    knowledge_ids: list[str] | None = None
    enable_thinking: bool | None = None


class SessionListRequest(BaseModel):
    """会话列表查询体。

    scope / meeting_id 可选：
    - 对话页只查全局会话 → scope="global"
    - 纪要页会话列表 → meeting_id=<会议ID>（返回该会议 meeting_live 默认会话 + meeting_minutes 会话）
    - 都未传 → 返回全部会话
    """
    page_num: int = 1
    page_size: int = 20
    scope: str | None = None
    meeting_id: str | None = None


def _serialize_session(s) -> dict:
    return {
        "session_id": s.session_id,
        "session_name": s.session_name,
        "user_id": s.user_id,
        "scope": getattr(s, "scope", "global") or "global",
        "meeting_id": getattr(s, "meeting_id", None),
        "is_default": bool(getattr(s, "is_default", False)),
        "enable_thinking": bool(getattr(s, "enable_thinking", False)),
        "meeting_ids": s.meeting_ids or [],
        "knowledge_ids": s.knowledge_ids or [],
        "create_time": str(s.create_time) if s.create_time else None,
        "update_time": str(s.update_time) if s.update_time else None,
    }


@router.post("/list", summary="获取当前用户的会话列表")
async def list_sessions(
    body: SessionListRequest,
    current_user: User = Depends(get_current_user),
):
    """
    分页查询当前用户的 AI 对话会话列表，按更新时间倒序。
    仅返回自己创建的会话；支持 scope / meeting_id 过滤（未传返回全部）。
    """
    items, total = ChatSessionDao.list(
        user_id=current_user.id,
        page_num=body.page_num,
        page_size=body.page_size,
        scope=body.scope,
        meeting_id=body.meeting_id,
    )
    serialized = [_serialize_session(s) for s in items]
    return resp_200(data={
        "items": serialized,
        "total": total,
        "page_num": body.page_num,
        "page_size": body.page_size,
    })


@router.post("/update", summary="更新会话信息")
async def update_session(
    body: SessionUpdateRequest,
    current_user: User = Depends(get_current_user),
):
    """
    更新会话的名称、关联会议/知识库或思考开关。
    - session_id 必填，仅会话创建者可更新。
    - 提供的字段会覆盖原有值（全量替换）。
    """
    session = ChatSessionDao.get_by_session_id(
        session_id=body.session_id,
        user_id=current_user.id,
    )
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在或无权访问")

    if body.session_name is not None:
        session.session_name = body.session_name
    if body.meeting_ids is not None:
        session.meeting_ids = body.meeting_ids
    if body.knowledge_ids is not None:
        session.knowledge_ids = body.knowledge_ids
    if body.enable_thinking is not None:
        session.enable_thinking = body.enable_thinking

    ChatSessionDao.update(session)
    logger.info(f"用户 {current_user.id} 更新会话: {body.session_id}")
    return resp_200(data=_serialize_session(session))


@router.delete("/delete", summary="删除会话")
async def delete_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
):
    """
    删除指定的 AI 对话会话（物理删除）。
    - 仅会话创建者可删除。
    - 同步删除关联的 ChatMessage 记录（ChatSessionDao.delete 内部处理）。
    - 不再清理 Chroma 记忆（跨会话向量记忆已移除，历史对话直接读 MySQL）。
    """
    deleted = ChatSessionDao.delete(session_id=session_id, user_id=current_user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在或无权访问")
    logger.info(f"用户 {current_user.id} 删除会话: {session_id}")
    return resp_200(message="会话已删除", data={"session_id": session_id})
