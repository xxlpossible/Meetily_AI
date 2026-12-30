import json
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from loguru import logger

from app.api.schemas import resp_200
from app.api.request import (
    ChatMessageAdd,
    ChatMessageQuery,
    ChatMessageUpdate,
    ChatSSERequest,
    UserTempQA,
)
from core.database.models.chat_session import ChatScope, ChatSessionDao
from core.database.models.chatmessage import ChatMessageDao
from core.database.models.user import User
from services.chat_scope_service import (
    ScopeValidationError,
    dedupe_ids,
    resolve_chat_session,
    resolve_live_default_session,
    validate_limits,
    validate_ownership,
    validate_scope_requirements,
)
from services.chat_service import persist_chat_message, stream_chat_messages
from app.api.deps import get_current_user

router = APIRouter(prefix='/chat', tags=['chat'])


def _generate_session_name(question: str) -> str:
    """
    根据用户第一条问题生成会话名称。

    规则：
    - 去除首尾空白
    - 过滤特殊字符，仅保留中文、英文、数字、空格
    - 截取前 20 个字符，超出部分加省略号
    """
    if not question:
        return "新会话"

    cleaned = question.strip()
    cleaned = re.sub(r'[^\u4e00-\u9fa5a-zA-Z0-9\s]', '', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()

    if not cleaned:
        return "新会话"

    max_len = 20
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len] + "…"


def _raise_http(exc: ScopeValidationError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post('/sse/chat', summary="SSE 流式聊天")
async def chat_sse(
    body: ChatSSERequest,
    current_user: User = Depends(get_current_user)
):
    """
    SSE 事件流（start/streaming/done/error）：
    - event: start     data: {"status":"start","question":"...","session_id":"..."}
    - event: streaming data: {"status":"streaming","text":"token 片段"}
    - event: done      data: {"status":"done","text":"完整回答","sources":[...]}
    - event: error     data: {"status":"error","message":"错误信息","partial":"..."}

    请求体：question / session_id / scope(global|meeting_live|meeting_minutes) /
            meeting_id / meeting_ids(≤5) / knowledge_ids(≤5) / enable_thinking
    - scope=meeting_live：会中默认会话（每用户每会议唯一，get_or_create_default_live）
    - scope=meeting_minutes：单会议纪要，meeting_id 必填
    - scope=global：多会议（≤5）+ 多知识库（≤5）
    """
    user_id = current_user.id
    try:
        scope, meeting_ids = validate_scope_requirements(
            body.scope, body.meeting_id, body.meeting_ids or [], body.knowledge_ids or []
        )
        knowledge_ids = dedupe_ids(body.knowledge_ids)
        meeting_id = body.meeting_id if scope in ("meeting_live", "meeting_minutes") else None
        if scope in ("meeting_live", "meeting_minutes") and not meeting_id:
            meeting_id = meeting_ids[0] if meeting_ids else None
        validate_ownership(
            user_id=user_id,
            meeting_ids=meeting_ids,
            knowledge_ids=knowledge_ids,
        )
        session_exists = (
            ChatSessionDao.get_by_session_id(body.session_id, user_id=user_id) is not None
        )
        session = resolve_chat_session(
            session_id=body.session_id,
            user_id=user_id,
            scope=scope,
            meeting_id=meeting_id,
            meeting_ids=meeting_ids,
            knowledge_ids=knowledge_ids,
            enable_thinking=body.enable_thinking,
            session_name=_generate_session_name(body.question),
        )
    except ScopeValidationError as exc:
        _raise_http(exc)

    effective_session_id = session.session_id
    logger.info(
        f"SSE 会话已就绪: session_id={effective_session_id}, scope={scope}, "
        f"meeting_id={meeting_id}, meetings={len(meeting_ids)}, kbs={len(knowledge_ids)}"
    )

    # 重试去重：同一 client_msg_id 已落库过用户消息时不再重复落库
    skip_user_persist_turn: int | None = None
    if session_exists and body.client_msg_id:
        try:
            last_messages, _ = ChatMessageDao.get_session_messages(
                session_id=effective_session_id, user_id=user_id, page_num=1, page_size=500
            )
            for m in reversed(last_messages):
                if m.role == "user" and (m.content or "").strip() == body.question.strip():
                    skip_user_persist_turn = m.turn_index
                    break
        except Exception as exc:  # noqa: BLE001 —— 去重失败不影响主流程
            logger.warning(f"SSE 重试去重检查失败: {exc}")

    async def event_generator():
        """将核心对话逻辑的消息转换为 SSE 格式"""
        async for msg in stream_chat_messages(
            question=body.question,
            session_id=effective_session_id,
            user_id=user_id,
            scope=scope,
            meeting_id=meeting_id,
            meeting_ids=meeting_ids,
            knowledge_ids=knowledge_ids,
            enable_thinking=body.enable_thinking,
            existing_user_turn_index=skip_user_persist_turn,
        ):
            status = msg.get('status', 'unknown')
            yield f"event: {status}\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲
        }
    )


@router.post('/temp/question', description="会中问答（持久化默认会话，NDJSON 流式）")
async def temp_chat(body: UserTempQA, current_user: User = Depends(get_current_user)):
    """
    会中实时问答（旧路径保留，改造为持久化默认会话 + 统一 RAG 链路）。

    请求体：{meeting_id, question, knowledge_ids?, session_id?, enable_thinking?}
    - 内部 get_or_create_default_live(user_id, meeting_id) 保证每用户每会议唯一默认会话
    - 未传 session_id 时由服务端生成，并在首个事件返回：
      {"event":"session","session_id":"..."}

    NDJSON 事件（每行一个 JSON）：
    - {"event":"session","session_id":"..."}                会话标识（首行）
    - {"delta":"token 片段"}                                逐 token 输出
    - {"event":"done","sources":[...]}                      完成（附引用来源）
    - {"status":"error","message":"..."}                    异常
    """
    user_id = current_user.id
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    meeting_id = (body.meeting_id or "").strip()
    if not meeting_id:
        raise HTTPException(status_code=400, detail="meeting_id 不能为空")

    try:
        _, knowledge_ids = validate_limits(None, body.knowledge_ids or [])
        validate_ownership(
            user_id=user_id,
            meeting_ids=[meeting_id],
            knowledge_ids=knowledge_ids,
        )
        session, _created = resolve_live_default_session(
            user_id=user_id,
            meeting_id=meeting_id,
            session_id=body.session_id,
            knowledge_ids=knowledge_ids if body.knowledge_ids is not None else None,
            enable_thinking=body.enable_thinking,
            session_name=_generate_session_name(question) if _created else None,
        )
    except ScopeValidationError as exc:
        _raise_http(exc)

    effective_session_id = session.session_id
    # 生效的知识库：请求显式传了就用请求值，否则沿用会话已保存的
    effective_knowledge_ids = knowledge_ids if body.knowledge_ids is not None else list(session.knowledge_ids or [])
    # 生效的思考开关：请求显式传了就用请求值，否则沿用会话已保存的
    effective_thinking = (
        bool(body.enable_thinking)
        if body.enable_thinking is not None
        else bool(session.enable_thinking)
    )

    # 重试去重：同一 client_msg_id（或相同问题）已落库过用户消息时不再重复落库
    skip_user_persist_turn: int | None = None
    if body.client_msg_id:
        try:
            last_messages, _ = ChatMessageDao.get_session_messages(
                session_id=effective_session_id, user_id=user_id, page_num=1, page_size=500
            )
            for m in reversed(last_messages):
                if m.role == "user" and (m.content or "").strip() == question.strip():
                    skip_user_persist_turn = m.turn_index
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"temp 重试去重检查失败: {exc}")

    async def stream_response():
        yield json.dumps(
            {"event": "session", "session_id": effective_session_id}, ensure_ascii=False
        ) + "\n"
        async for msg in stream_chat_messages(
            question=question,
            session_id=effective_session_id,
            user_id=user_id,
            scope=ChatScope.MEETING_LIVE.value,
            meeting_id=meeting_id,
            meeting_ids=[meeting_id],
            knowledge_ids=effective_knowledge_ids,
            enable_thinking=effective_thinking,
            existing_user_turn_index=skip_user_persist_turn,
        ):
            status = msg.get("status")
            if status == "streaming":
                yield json.dumps({"delta": msg.get("text", "")}, ensure_ascii=False) + "\n"
            elif status == "done":
                yield json.dumps(
                    {"event": "done", "sources": msg.get("sources", [])}, ensure_ascii=False
                ) + "\n"
            elif status == "error":
                yield json.dumps(
                    {"status": "error", "message": msg.get("message", "对话失败")},
                    ensure_ascii=False,
                ) + "\n"
            # start 事件在 NDJSON 协议中由 session 事件替代

    return StreamingResponse(
        stream_response(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post('/list', summary="获取聊天记录列表")
async def get_chat_message_list(
    body: ChatMessageQuery,
    current_user: User = Depends(get_current_user)
):
    """
    分页查询指定会话的聊天记录（每条含 sources 引用来源列表）。

    安全过滤：仅返回当前用户有权访问的消息（session_id + user_id 双重过滤）。
    排序方式：按 turn_index 升序（对话时间线），便于前端直接遍历渲染。
    """
    if not body.session_id:
        raise HTTPException(status_code=400, detail="session_id 不能为空")

    messages, total = ChatMessageDao.get_session_messages(
        session_id=body.session_id,
        user_id=current_user.id,
        page_num=body.page_num,
        page_size=body.page_size,
    )

    items = []
    for m in messages:
        item = {
            "chat_id": m.chat_id,
            "session_id": m.session_id,
            "role": m.role,
            "content": m.content,
            "turn_index": m.turn_index,
            "user_id": m.user_id,
            "sources": m.sources or [],
            "create_time": str(m.create_time) if m.create_time else None,
            "update_time": str(m.update_time) if m.update_time else None,
        }
        items.append(item)

    return resp_200(data={
        "items": items,
        "total": total,
        "session_id": body.session_id,
    })


@router.post('/add', summary="添加单条聊天记录")
async def insert_chat_message(chat_message: ChatMessageAdd, current_user: User = Depends(get_current_user)):
    """
    添加一条聊天记录（用户输入或助手输出）。仅写 MySQL（不再双写 Chroma 记忆）。
    仅允许向自己的会话追加消息。
    """
    if not chat_message.session_id:
        raise HTTPException(status_code=400, detail="session_id 不能为空")
    session = ChatSessionDao.get_by_session_id(chat_message.session_id)
    if session is not None and session.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权操作该会话")
    persist_chat_message(
        session_id=chat_message.session_id,  # pyright: ignore[reportArgumentType]
        user_id=current_user.id,
        role=chat_message.role or "user",
        content=chat_message.content or "",
        turn_index=chat_message.turn_index or 0,
    )
    return resp_200()


@router.post('/update', summary="更新聊天记录")
async def update_message(chat_message: ChatMessageUpdate, current_user: User = Depends(get_current_user)):
    chat = ChatMessageDao.get_chat_by_chat_id(
        chat_id=chat_message.chat_id,
        user_id=current_user.id
    )
    if chat is None:
        raise HTTPException(status_code=403, detail="无权操作或未查询到该聊天")
    chat.content = chat_message.content
    ChatMessageDao.update(chat)
    return resp_200()


@router.delete('/delete', summary="删除聊天记录")
async def delete_message(chat_id: int, current_user: User = Depends(get_current_user)):
    deleted = ChatMessageDao.delete(chat_id=chat_id, user_id=current_user.id)
    if not deleted:
        raise HTTPException(status_code=403, detail="无权操作或未查询到该聊天")
    return resp_200(message="删除成功")
