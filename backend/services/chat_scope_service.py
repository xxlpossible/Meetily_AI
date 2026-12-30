"""对话 scope 校验与会话解析（供 /chat/sse/chat 与 /chat/temp/question 复用）。

纯逻辑模块：DAO 可注入（测试用 fake DAO），不直接抛 HTTPException，
由 API 层捕获 ScopeValidationError 转成对应状态码。
"""

from core.database.models.chat_session import ChatScope, ChatSession, ChatSessionDao

MAX_MEETINGS = 5
MAX_KNOWLEDGE = 5

VALID_SCOPES: tuple[str, ...] = (
    ChatScope.GLOBAL.value,
    ChatScope.MEETING_LIVE.value,
    ChatScope.MEETING_MINUTES.value,
)

SINGLE_MEETING_SCOPES: tuple[str, ...] = (
    ChatScope.MEETING_LIVE.value,
    ChatScope.MEETING_MINUTES.value,
)


class ScopeValidationError(ValueError):
    """scope / 数量上限 / 归属权限校验失败。"""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def normalize_scope(scope: str | None) -> str:
    """校验并归一化 scope；非法值抛 400。"""
    value = (scope or ChatScope.GLOBAL.value).strip() or ChatScope.GLOBAL.value
    if value not in VALID_SCOPES:
        raise ScopeValidationError(
            400, f"不支持的会话场景 scope={value}，可选值：{', '.join(VALID_SCOPES)}"
        )
    return value


def dedupe_ids(ids: list[str] | None) -> list[str]:
    """去空、去重、保持顺序。"""
    result: list[str] = []
    for i in ids or []:
        if not isinstance(i, str):
            continue
        i = i.strip()
        if i and i not in result:
            result.append(i)
    return result


def validate_limits(meeting_ids: list[str] | None, knowledge_ids: list[str] | None) -> tuple[list[str], list[str]]:
    """数量上限校验：会议 ≤5、知识库 ≤5；超限抛 400。"""
    m_ids = dedupe_ids(meeting_ids)
    k_ids = dedupe_ids(knowledge_ids)
    if len(m_ids) > MAX_MEETINGS:
        raise ScopeValidationError(400, f"最多只能选择 {MAX_MEETINGS} 个会议（当前 {len(m_ids)} 个）")
    if len(k_ids) > MAX_KNOWLEDGE:
        raise ScopeValidationError(400, f"最多只能选择 {MAX_KNOWLEDGE} 个知识库（当前 {len(k_ids)} 个）")
    return m_ids, k_ids


def validate_scope_requirements(
    scope: str, meeting_id: str | None, meeting_ids: list[str], knowledge_ids: list[str]
) -> tuple[str, list[str]]:
    """校验 scope 必填项与上限，返回 (规范化 scope, 生效的 meeting_ids)。

    - meeting_live / meeting_minutes：meeting_id 必填（可缺省从 meeting_ids 单元素推断）
    - global：meeting_id 忽略，meeting_ids ≤5
    """
    scope = normalize_scope(scope)
    meeting_id = (meeting_id or "").strip() or None
    meeting_ids = dedupe_ids(meeting_ids)
    knowledge_ids = dedupe_ids(knowledge_ids)
    validate_limits(meeting_ids, knowledge_ids)

    if scope in SINGLE_MEETING_SCOPES:
        if not meeting_id:
            if len(meeting_ids) == 1:
                meeting_id = meeting_ids[0]
            else:
                raise ScopeValidationError(400, f"scope={scope} 必须提供 meeting_id")
        # 单会议场景只检索该会议
        meeting_ids = [meeting_id]
    return scope, meeting_ids


def validate_ownership(
    *,
    user_id: int,
    meeting_ids: list[str],
    knowledge_ids: list[str],
    meeting_dao=None,
    knowledge_dao=None,
) -> None:
    """校验所选会议/知识库归属当前用户；不存在或无权均抛 403。"""
    if meeting_ids:
        if meeting_dao is None:
            from core.database.models.meeting import MeetingDao
            meeting_dao = MeetingDao
        for m_id in meeting_ids:
            if meeting_dao.get_by_id(m_id, user_id=user_id) is None:
                raise ScopeValidationError(403, f"会议不存在或无权访问: {m_id}")
    if knowledge_ids:
        if knowledge_dao is None:
            from core.database.models.knowledge import KnowledgeDao
            knowledge_dao = KnowledgeDao
        for k_id in knowledge_ids:
            if knowledge_dao.get_by_id(k_id=k_id, user_id=user_id) is None:
                raise ScopeValidationError(403, f"知识库不存在或无权访问: {k_id}")


def _apply_session_updates(
    session: ChatSession,
    *,
    knowledge_ids: list[str] | None,
    meeting_ids: list[str] | None,
    enable_thinking: bool | None,
    session_name: str | None,
    session_dao,
) -> ChatSession:
    """把请求中携带的配置同步到会话（仅在有变化时更新）。"""
    changed = False
    if knowledge_ids is not None and (session.knowledge_ids or []) != knowledge_ids:
        session.knowledge_ids = knowledge_ids
        changed = True
    if meeting_ids is not None and (session.meeting_ids or []) != meeting_ids:
        session.meeting_ids = meeting_ids
        changed = True
    if enable_thinking is not None and bool(session.enable_thinking) != bool(enable_thinking):
        session.enable_thinking = bool(enable_thinking)
        changed = True
    if session_name and not session.session_name:
        session.session_name = session_name
        changed = True
    if changed:
        session = session_dao.update(session)
    return session


def resolve_chat_session(
    *,
    session_id: str,
    user_id: int,
    scope: str,
    meeting_id: str | None,
    meeting_ids: list[str] | None = None,
    knowledge_ids: list[str] | None = None,
    enable_thinking: bool | None = None,
    session_name: str | None = None,
    session_dao=None,
) -> ChatSession:
    """解析/创建会话并落库。

    - scope=meeting_live：走 get_or_create_default_live（每用户每会议唯一默认会话）；
      若已有默认会话，实际生效的 session_id 以返回值为准
    - scope=global / meeting_minutes：以 session_id 为主键，不存在则创建，存在则校验归属
    - knowledge_ids / meeting_ids 传 None 表示本次请求未指定，保留会话原值；传列表则覆盖
    """
    if session_dao is None:
        session_dao = ChatSessionDao

    if scope == ChatScope.MEETING_LIVE.value and meeting_id:
        session = session_dao.get_or_create_default_live(user_id, meeting_id, session_id)
        return _apply_session_updates(
            session,
            knowledge_ids=knowledge_ids,
            meeting_ids=[meeting_id],
            enable_thinking=enable_thinking,
            session_name=session_name,
            session_dao=session_dao,
        )

    existing = session_dao.get_by_session_id(session_id)
    if existing is not None:
        if existing.user_id != user_id:
            raise ScopeValidationError(403, "无权访问该会话")
        return _apply_session_updates(
            existing,
            knowledge_ids=knowledge_ids,
            meeting_ids=meeting_ids if scope == ChatScope.GLOBAL.value else None,
            enable_thinking=enable_thinking,
            session_name=session_name,
            session_dao=session_dao,
        )

    session = ChatSession(
        session_id=session_id,
        session_name=session_name or "新会话",
        user_id=user_id,
        scope=scope,
        meeting_id=meeting_id if scope in SINGLE_MEETING_SCOPES else None,
        meeting_ids=(
            list(meeting_ids) if (scope == ChatScope.GLOBAL.value and meeting_ids is not None)
            else ([meeting_id] if meeting_id else [])
        ),
        knowledge_ids=list(knowledge_ids) if knowledge_ids is not None else [],
        enable_thinking=bool(enable_thinking),
        is_default=False,
    )
    return session_dao.add(session)


def resolve_live_default_session(
    *,
    user_id: int,
    meeting_id: str,
    session_id: str | None,
    knowledge_ids: list[str] | None = None,
    enable_thinking: bool | None = None,
    session_name: str | None = None,
    session_dao=None,
):
    """会中问答（temp/question）：获取或创建默认会话，返回 (session, 是否新建)。

    未传 session_id 时由服务端生成候选 id；若该会议已有默认会话则直接复用。
    """
    if session_dao is None:
        session_dao = ChatSessionDao
    existing = session_dao.get_default_live_session(user_id, meeting_id)
    candidate_id = session_id or (existing.session_id if existing else None)
    if candidate_id is None:
        import uuid
        candidate_id = uuid.uuid4().hex
    session = session_dao.get_or_create_default_live(user_id, meeting_id, candidate_id)
    created = existing is None
    session = _apply_session_updates(
        session,
        knowledge_ids=knowledge_ids,
        meeting_ids=[meeting_id],
        enable_thinking=enable_thinking,
        session_name=session_name,
        session_dao=session_dao,
    )
    return session, created
