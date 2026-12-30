"""
会议纪要（Minutes）实体模型。

设计说明：
    会议结束一律生成纪要，按四种模板（drucker/cornell/stakeholder/okr）
    产出结构化 JSON（content），同会议同模板可多次生成，用 version 递增版本化。
    status 生命周期：generating → complete / error。
    越权防护由调用层负责（先校验会议参与权限再操作本表）。
"""
from datetime import datetime
from enum import Enum

from sqlalchemy import JSON, Column, DateTime, Integer, String, Text, UniqueConstraint, desc, text
from sqlalchemy.sql import func
from sqlmodel import Field, SQLModel, select

from core.database.session import session_getter


class MinutesStatus(str, Enum):
    GENERATING = "generating"
    COMPLETE = "complete"
    ERROR = "error"


class Minutes(SQLModel, table=True):
    __tablename__ = "minutes"
    __table_args__ = (UniqueConstraint("meeting_id", "template", "version",
                                       name="uk_minutes_meeting_template_version"),)

    id: str = Field(
        sa_column=Column(String(32), primary_key=True, comment="纪要ID(uuid hex)")
    )
    meeting_id: str = Field(
        sa_column=Column(String(32), nullable=False, index=True, comment="所属会议ID")
    )
    template: str = Field(
        sa_column=Column(String(16), nullable=False, comment="纪要模板 drucker/cornell/stakeholder/okr")
    )
    version: int = Field(
        default=1,
        sa_column=Column(Integer, nullable=False, default=1, comment="同会议同模板版本号")
    )
    content: dict | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True, comment="模板结构化纪要")
    )
    status: str = Field(
        default=MinutesStatus.GENERATING.value,
        sa_column=Column(String(16), nullable=False, default=MinutesStatus.GENERATING.value,
                         server_default=text("'generating'"), comment="generating/complete/error")
    )
    error_message: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True, comment="生成失败原因")
    )
    model: str | None = Field(
        default=None,
        sa_column=Column(String(64), nullable=True, comment="生成使用的模型")
    )
    create_time: datetime | None = Field(sa_column=Column(
        DateTime, nullable=False, server_default=text('CURRENT_TIMESTAMP')))
    update_time: datetime | None = Field(
        sa_column=Column(DateTime,
                         nullable=False,
                         server_default=text('CURRENT_TIMESTAMP'),
                         onupdate=text('CURRENT_TIMESTAMP')))


class MinutesDao:
    @classmethod
    def add(cls, minutes: Minutes) -> Minutes:
        with session_getter() as session:
            session.add(minutes)
            session.commit()
            session.refresh(minutes)
            return minutes

    @classmethod
    def update(cls, minutes: Minutes) -> Minutes:
        with session_getter() as session:
            merged = session.merge(minutes)
            session.commit()
            session.refresh(merged)
            return merged

    @classmethod
    def get_latest(cls, meeting_id: str, template: str | None = None) -> Minutes | None:
        """取会议最新一条纪要；指定 template 时取该模板最新版本。"""
        with session_getter() as session:
            statement = select(Minutes).where(Minutes.meeting_id == meeting_id)
            if template is not None:
                statement = statement.where(Minutes.template == template)
            statement = statement.order_by(desc(Minutes.create_time), desc(Minutes.version))
            return session.exec(statement).first()

    @classmethod
    def list_versions(cls, meeting_id: str) -> list[Minutes]:
        """会议全部纪要版本，create_time 倒序。"""
        with session_getter() as session:
            statement = (
                select(Minutes)
                .where(Minutes.meeting_id == meeting_id)
                .order_by(desc(Minutes.create_time), desc(Minutes.version))
            )
            return list(session.exec(statement).all())

    @classmethod
    def get_by_id(cls, minutes_id: str, meeting_id: str | None = None) -> Minutes | None:
        """按主键查询纪要；传入 meeting_id 时校验归属。"""
        with session_getter() as session:
            statement = select(Minutes).where(Minutes.id == minutes_id)
            if meeting_id is not None:
                statement = statement.where(Minutes.meeting_id == meeting_id)
            return session.exec(statement).first()

    @classmethod
    def next_version(cls, meeting_id: str, template: str) -> int:
        """同会议同模板下一个版本号：max(version)+1，无记录返回 1。"""
        with session_getter() as session:
            max_version = session.scalar(
                select(func.max(Minutes.version))
                .where(Minutes.meeting_id == meeting_id, Minutes.template == template)
            )
            return (max_version or 0) + 1

    @classmethod
    def get_by_meeting_and_status(cls, meeting_id: str, status: str) -> list[Minutes]:
        """按会议与状态查询纪要列表（如恢复 generating 中的任务）。"""
        with session_getter() as session:
            statement = (
                select(Minutes)
                .where(Minutes.meeting_id == meeting_id, Minutes.status == status)
                .order_by(desc(Minutes.create_time))
            )
            return list(session.exec(statement).all())

    @classmethod
    def delete_by_meeting(cls, meeting_id: str) -> int:
        """硬删除会议全部纪要（会议删除联动用），返回删除行数。"""
        with session_getter() as session:
            statement = select(Minutes).where(Minutes.meeting_id == meeting_id)
            rows = session.exec(statement).all()
            for row in rows:
                session.delete(row)
            session.commit()
            return len(rows)
