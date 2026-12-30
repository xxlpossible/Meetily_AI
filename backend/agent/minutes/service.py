"""四模板纪要生成服务：落库、版本化、幂等保护、与索引回调解耦。

职责边界：
    - prepare(): 创建（或复用新鲜的）generating 状态的 Minutes 记录；
    - execute(): 调用 MinutesEngine 生成内容并回写 complete / error；
    - generate() = prepare() + execute()（供 Celery worker 同步执行）；
    - regenerate(): 若模板变更则同步更新 Meeting.template，再走 generate()。

本服务不依赖 FastAPI / Celery，所有仓储与回调均可注入，便于单测。
"""
from typing import Callable, Protocol
from uuid import uuid4

from loguru import logger

from agent.minutes.engine import MinutesEngine
from agent.minutes.schemas import TEMPLATE_SCHEMAS
from core.database.models.meeting import MeetingDao, MinutesTemplate
from core.database.models.minutes import Minutes, MinutesDao, MinutesStatus
from core.database.models.transcript_segment import TranscriptSegmentDao

# 同一会议同模板的 generating 记录在该时间窗内视为"生成中"，避免重复投递
GENERATING_DEDUPE_SECONDS = 600


class _MeetingRepository(Protocol):
    def get_by_id(self, m_id: str, user_id: int | None = None): ...
    def update_template(self, m_id: str, template: str): ...


class _MinutesRepository(Protocol):
    def add(self, minutes: Minutes) -> Minutes: ...
    def update(self, minutes: Minutes) -> Minutes: ...
    def get_by_id(self, minutes_id: str, meeting_id: str | None = None): ...
    def get_latest(self, meeting_id: str, template: str | None = None): ...
    def list_versions(self, meeting_id: str): ...
    def next_version(self, meeting_id: str, template: str) -> int: ...
    def get_by_meeting_and_status(self, meeting_id: str, status: str): ...


class _SegmentRepository(Protocol):
    def get_all(self, meeting_id: str): ...


def _is_fresh(minutes: Minutes) -> bool:
    """generating 记录是否仍在去重时间窗内（create_time 缺失时视为新鲜）。"""
    if minutes.create_time is None:
        return True
    from datetime import datetime, timedelta

    return datetime.now() - minutes.create_time < timedelta(seconds=GENERATING_DEDUPE_SECONDS)


class MinutesGenerationService:
    """四模板纪要生成编排服务。"""

    def __init__(
        self,
        *,
        engine: MinutesEngine | None = None,
        meeting_repository=None,
        minutes_repository=None,
        segment_repository=None,
        enqueue_indexing: Callable[[str, str], None] | None = None,
    ):
        self._engine = engine or MinutesEngine()
        self._meetings: _MeetingRepository = meeting_repository or MeetingDao
        self._minutes: _MinutesRepository = minutes_repository or MinutesDao
        self._segments: _SegmentRepository = segment_repository or TranscriptSegmentDao
        self._enqueue_indexing = enqueue_indexing or (lambda meeting_id, minutes_id: None)

    # ------------------------------------------------------------------ #
    # 公开入口
    # ------------------------------------------------------------------ #

    def prepare(self, meeting_id: str, template: str) -> tuple[Minutes, bool]:
        """创建（或复用新鲜的）generating 记录。

        返回 (minutes, reused)。reused=True 表示无需重新投递生成任务。
        """
        if template not in TEMPLATE_SCHEMAS:
            raise ValueError(f"未知纪要模板: {template}")
        meeting = self._meetings.get_by_id(m_id=meeting_id)
        if meeting is None:
            raise ValueError(f"会议不存在: {meeting_id}")

        for candidate in self._minutes.get_by_meeting_and_status(
            meeting_id, MinutesStatus.GENERATING.value
        ):
            if candidate.template == template and _is_fresh(candidate):
                return candidate, True

        minutes = Minutes(
            id=uuid4().hex,
            meeting_id=meeting_id,
            template=template,
            version=self._minutes.next_version(meeting_id, template),
            status=MinutesStatus.GENERATING.value,
            model=getattr(self._engine, "model_name", None),
        )
        self._minutes.add(minutes)
        logger.info(
            "纪要记录已创建: meeting={} template={} version={} minutes_id={}",
            meeting_id, template, minutes.version, minutes.id,
        )
        return minutes, False

    def execute(self, minutes: Minutes) -> Minutes:
        """对已存在的 generating 记录执行生成并回写结果。"""
        meeting_id = minutes.meeting_id
        template = minutes.template
        segments = self._segments.get_all(meeting_id)
        usable = [seg for seg in segments if (getattr(seg, "text", None) or "").strip()]
        if not usable:
            minutes.status = MinutesStatus.ERROR.value
            minutes.error_message = "会议无有效转录内容"
            self._minutes.update(minutes)
            logger.warning("纪要生成跳过（无转录）: meeting={} minutes_id={}", meeting_id, minutes.id)
            return minutes

        try:
            content, model_name = self._engine.generate(meeting_id, template, usable)
        except Exception as exc:  # noqa: BLE001 —— 失败落库为 error 状态，供前端重试
            logger.exception("纪要生成失败: meeting={} template={}", meeting_id, template)
            minutes.status = MinutesStatus.ERROR.value
            minutes.error_message = str(exc)[:1000] or exc.__class__.__name__
            self._minutes.update(minutes)
            return minutes

        minutes.content = content
        minutes.model = model_name
        minutes.error_message = None
        minutes.status = MinutesStatus.COMPLETE.value
        updated = self._minutes.update(minutes)

        try:
            self._enqueue_indexing(meeting_id, minutes.id)
        except Exception:  # noqa: BLE001 —— 索引失败不能撤销已生成的纪要
            logger.exception("纪要字段索引入队失败: meeting={} minutes_id={}", meeting_id, minutes.id)
        logger.info(
            "纪要生成完成: meeting={} template={} version={} model={}",
            meeting_id, template, minutes.version, model_name,
        )
        return updated

    def generate(self, meeting_id: str, template: str, force: bool = False) -> Minutes:
        """同步生成一条新纪要（幂等：已有新鲜 generating 记录则直接返回）。

        force=True 时若复用到的 generating 记录（可能因 worker 崩溃遗留）也直接执行生成，
        避免会议结束流程误判为 ERROR 或重生成链路卡死。
        """
        minutes, reused = self.prepare(meeting_id, template)
        if reused and not force:
            return minutes
        return self.execute(minutes)

    def regenerate(self, meeting_id: str, template: str, force: bool = True) -> Minutes:
        """切换模板 / 重新生成：模板不同则同步更新 Meeting.template。"""
        if template not in TEMPLATE_SCHEMAS:
            raise ValueError(f"未知纪要模板: {template}")
        meeting = self._meetings.get_by_id(m_id=meeting_id)
        if meeting is None:
            raise ValueError(f"会议不存在: {meeting_id}")
        if meeting.template != template:
            self._meetings.update_template(meeting_id, template)
        return self.generate(meeting_id, template, force=force)
