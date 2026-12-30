"""
聊天会话（ChatSession）实体模型。

设计说明：
    ChatSession 记录一次 AI 对话会话的元信息：会话ID、会话名称、关联的会议任务ID列表、
    关联的知识库ID列表、创建者用户ID。
    
    会话在 WebSocket /ws/chat 首次收到消息时自动创建（无需单独的 add 接口）。
    session_name 默认取用户第一条问题的前 20 个字符，可通过 update 接口修改。
"""
from datetime import datetime
from enum import Enum

from sqlalchemy import JSON, Boolean, Column, DateTime, String, desc, text
from sqlalchemy.sql import func
from sqlmodel import Field, SQLModel, select

from core.database.session import session_getter


class ChatScope(str, Enum):
    """会话场景：会中实时问答 / 会后纪要问答 / 全局问答。"""
    MEETING_LIVE = "meeting_live"
    MEETING_MINUTES = "meeting_minutes"
    GLOBAL = "global"


class ChatSessionBase(SQLModel):
    session_id: str = Field(primary_key=True, description="会话ID（前端生成或 WS 传入），主键")
    session_name: str | None = Field(
        default=None, 
        sa_column=Column(String(255), nullable=True, comment="会话名称，默认取用户第一条问题")
    )
    user_id: int = Field(nullable=False, index=True, description="会话创建者用户ID")
    # 关联的会议ID列表，存为 JSON 数组
    meeting_ids: list[str] | None = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, comment="关联的会议ID列表")
    )
    # 关联的知识库ID列表，存为 JSON 数组
    knowledge_ids: list[str] | None = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, comment="关联的知识库ID列表")
    )
    # 会话场景：meeting_live=会中实时问答，meeting_minutes=会后纪要问答，global=全局问答
    scope: str = Field(
        default=ChatScope.GLOBAL.value,
        sa_column=Column(String(16), nullable=False, default=ChatScope.GLOBAL.value,
                         server_default=text("'global'"), comment="会话场景 meeting_live/meeting_minutes/global")
    )
    # 单会议场景（meeting_live/meeting_minutes）绑定的会议ID
    meeting_id: str | None = Field(
        default=None,
        sa_column=Column(String(32), nullable=True, index=True, comment="单会议场景的会议ID")
    )
    enable_thinking: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, default=False, comment="是否启用深度思考")
    )
    is_default: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, default=False, comment="会中默认会话标记")
    )
    create_time: datetime | None = Field(sa_column=Column(
        DateTime, nullable=False, index=True, server_default=text('CURRENT_TIMESTAMP')))
    update_time: datetime | None = Field(
        sa_column=Column(DateTime,
                         nullable=False,
                         server_default=text('CURRENT_TIMESTAMP'),
                         onupdate=text('CURRENT_TIMESTAMP')))


class ChatSession(ChatSessionBase, table=True):
    pass


class ChatSessionDao:
    @classmethod
    def add(cls, session: ChatSession) -> ChatSession:
        with session_getter() as db_session:
            db_session.add(session)
            db_session.commit()
            db_session.refresh(session)
            return session

    @classmethod
    def get_by_session_id(cls, session_id: str, user_id: int | None = None) -> ChatSession | None:
        """按 session_id 查询会话。传入 user_id 时校验权限。"""
        with session_getter() as db_session:
            statement = select(ChatSession).where(ChatSession.session_id == session_id)
            if user_id is not None:
                statement = statement.where(ChatSession.user_id == user_id)
            return db_session.exec(statement).first()

    @classmethod
    def list(cls, user_id: int, page_num: int = 1, page_size: int = 20,
             scope: str | None = None, meeting_id: str | None = None):
        """分页查询当前用户的会话列表，按更新时间倒序；可按 scope/meeting_id 过滤。"""
        with session_getter() as db_session:
            conditions = [ChatSession.user_id == user_id]
            if scope is not None:
                conditions.append(ChatSession.scope == scope)
            if meeting_id is not None:
                conditions.append(ChatSession.meeting_id == meeting_id)
            statement = (
                select(ChatSession)
                .where(*conditions)
                .order_by(desc(ChatSession.update_time))
            )
            offset = (page_num - 1) * page_size
            results = db_session.exec(statement.offset(offset).limit(page_size)).all()

            count_statement = (
                select(func.count())
                .select_from(ChatSession)
                .where(*conditions)
            )
            total_count = db_session.scalar(count_statement) or 0

            return results, total_count

    @classmethod
    def get_default_live_session(cls, user_id: int, meeting_id: str) -> ChatSession | None:
        """查询用户在某会议的会中默认会话（scope=meeting_live & is_default=True）。"""
        with session_getter() as db_session:
            statement = select(ChatSession).where(
                ChatSession.user_id == user_id,
                ChatSession.meeting_id == meeting_id,
                ChatSession.scope == ChatScope.MEETING_LIVE.value,
                ChatSession.is_default == True,  # noqa: E712
            )
            return db_session.exec(statement).first()

    @classmethod
    def get_or_create_default_live(cls, user_id: int, meeting_id: str, session_id: str) -> ChatSession:
        """获取或创建用户在某会议的会中默认会话；session_name 可空，后续补。"""
        existing = cls.get_default_live_session(user_id=user_id, meeting_id=meeting_id)
        if existing:
            return existing
        return cls.add(ChatSession(
            session_id=session_id,
            user_id=user_id,
            scope=ChatScope.MEETING_LIVE.value,
            meeting_id=meeting_id,
            meeting_ids=[meeting_id],
            is_default=True,
        ))

    @classmethod
    def touch(cls, session_id: str) -> bool:
        """更新会话的 update_time（新消息落库时调用，使会话列表按活跃时间排序）。"""
        with session_getter() as db_session:
            session = db_session.exec(
                select(ChatSession).where(ChatSession.session_id == session_id)
            ).first()
            if session is None:
                return False
            session.update_time = datetime.now()
            db_session.add(session)
            db_session.commit()
            return True

    @classmethod
    def update(cls, session: ChatSession) -> ChatSession:
        """
        更新会话信息。
        
        merge() 返回新实例，旧实例不在当前 Session 内，需使用 merge 返回值的 refresh。
        """
        with session_getter() as db_session:
            merged = db_session.merge(session)
            db_session.commit()
            db_session.refresh(merged)
            return merged

    @classmethod
    def delete(cls, session_id: str, user_id: int) -> bool:
        """删除会话。仅创建者可删除。同时删除关联的 ChatMessage 记录。返回是否成功。"""
        with session_getter() as db_session:
            statement = select(ChatSession).where(
                ChatSession.session_id == session_id,
                ChatSession.user_id == user_id,
            )
            session = db_session.exec(statement).first()
            if not session:
                return False
            # 先删除关联的 ChatMessage 记录
            from core.database.models.chatmessage import ChatMessage
            msg_stmt = select(ChatMessage).where(
                ChatMessage.session_id == session_id,
                ChatMessage.user_id == user_id,
            )
            messages = db_session.exec(msg_stmt).all()
            for msg in messages:
                db_session.delete(msg)
            # 删除 Session 本身
            db_session.delete(session)
            db_session.commit()
            return True
