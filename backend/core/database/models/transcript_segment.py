"""
转录句（TranscriptSegment）实体模型。

设计说明：
    每条记录对应会议时间轴上的一句最终定稿转录（实时路径只写 final 句）。
    sequence 为会议内句序号（从 1 开始），由 Redis 分配后传入；
    start_ms/end_ms 为会议时间轴毫秒，供前端音频文字跟随；
    word_timestamps 为词级时间戳 JSON 数组 [{text, begin_ms, end_ms}]。
    越权防护由调用层负责（先校验会议参与权限再操作本表）。
"""
from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, Column, DateTime, Integer, String, UniqueConstraint
from sqlalchemy import Text as TextType
from sqlalchemy import text as sa_text
from sqlalchemy.sql import func
from sqlmodel import Field, SQLModel, select

from core.database.session import session_getter


class TranscriptSegment(SQLModel, table=True):
    __tablename__ = "transcript_segment"
    __table_args__ = (UniqueConstraint("meeting_id", "sequence", name="uk_transcript_segment_meeting_seq"),)

    id: int | None = Field(
        default=None,
        sa_column=Column(BigInteger, primary_key=True, autoincrement=True)
    )
    meeting_id: str = Field(
        sa_column=Column(String(32), nullable=False, index=True, comment="所属会议ID")
    )
    sequence: int = Field(
        sa_column=Column(Integer, nullable=False, comment="会议内句序号从1开始")
    )
    speaker_id: str | None = Field(
        default=None,
        sa_column=Column(String(64), nullable=True, comment="说话人ID")
    )
    speaker_name: str | None = Field(
        default=None,
        sa_column=Column(String(255), nullable=True, comment="说话人显示名")
    )
    # 字段名 text 与 sqlalchemy.text 同名，故类型/函数用 TextType/sa_text 别名
    text: str = Field(sa_column=Column(TextType, nullable=False, comment="句文本"))
    start_ms: int | None = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True, comment="句起点毫秒(会议时间轴)")
    )
    end_ms: int | None = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True, comment="句终点毫秒(会议时间轴)")
    )
    word_timestamps: list[dict] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True, comment="[{text,begin_ms,end_ms}]")
    )
    is_final: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, default=True, comment="是否为最终定稿句")
    )
    create_time: datetime | None = Field(sa_column=Column(
        DateTime, nullable=True, server_default=sa_text('CURRENT_TIMESTAMP')))


class TranscriptSegmentDao:
    @classmethod
    def add(cls, segment: TranscriptSegment) -> TranscriptSegment:
        with session_getter() as session:
            session.add(segment)
            session.commit()
            session.refresh(segment)
            return segment

    @classmethod
    def bulk_add(cls, segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
        """单事务批量写入转录句。"""
        if not segments:
            return []
        with session_getter() as session:
            session.add_all(segments)
            session.commit()
            for segment in segments:
                session.refresh(segment)
            return segments

    @classmethod
    def get_by_meeting(cls, meeting_id: str, before_sequence: int | None = None,
                       limit: int = 200) -> list[TranscriptSegment]:
        """
        按 sequence 分页查询会议转录句，返回正序列表。
        before_sequence 为空：从第 1 句开始正序取 limit 条；
        before_sequence 非空：取其之前的最近 limit 条（倒序取后翻转为正序），用于向上翻页。
        """
        with session_getter() as session:
            statement = select(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id)
            if before_sequence is None:
                statement = statement.order_by(TranscriptSegment.sequence.asc()).limit(limit)
                return list(session.exec(statement).all())
            statement = (
                statement.where(TranscriptSegment.sequence < before_sequence)
                .order_by(TranscriptSegment.sequence.desc())
                .limit(limit)
            )
            rows = list(session.exec(statement).all())
            rows.reverse()
            return rows

    @classmethod
    def get_all(cls, meeting_id: str) -> list[TranscriptSegment]:
        """按 sequence 升序返回会议全部转录句（纪要生成用）。"""
        with session_getter() as session:
            statement = (
                select(TranscriptSegment)
                .where(TranscriptSegment.meeting_id == meeting_id)
                .order_by(TranscriptSegment.sequence.asc())
            )
            return list(session.exec(statement).all())

    @classmethod
    def get_max_sequence(cls, meeting_id: str) -> int:
        """会议内最大句序号，无记录返回 0（重启后恢复 Redis 计数器用）。"""
        with session_getter() as session:
            return session.scalar(
                select(func.max(TranscriptSegment.sequence))
                .where(TranscriptSegment.meeting_id == meeting_id)
            ) or 0

    @classmethod
    def get_recent(cls, meeting_id: str, limit: int) -> list[TranscriptSegment]:
        """最近 N 句，按 sequence 正序返回（会中问答上下文用）。"""
        with session_getter() as session:
            statement = (
                select(TranscriptSegment)
                .where(TranscriptSegment.meeting_id == meeting_id)
                .order_by(TranscriptSegment.sequence.desc())
                .limit(limit)
            )
            rows = list(session.exec(statement).all())
            rows.reverse()
            return rows

    @classmethod
    def delete_by_meeting(cls, meeting_id: str) -> int:
        """硬删除会议全部转录句（会议删除联动用），返回删除行数。"""
        with session_getter() as session:
            statement = select(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id)
            rows = session.exec(statement).all()
            for row in rows:
                session.delete(row)
            session.commit()
            return len(rows)
