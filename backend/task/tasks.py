# task/tasks.py
import os

from dashscope.common.constants import TaskStatus
from loguru import logger

from agent.minutes.service import MinutesGenerationService
from core.database.models.knowledge_file import (
    FileState,
    KnowledgeFileDao,
    KnowledgeType,
)
from core.database.models.meeting import MeetingDao, MeetingStatus, MinutesTemplate
from core.database.models.minutes import MinutesDao, MinutesStatus
from core.database.models.transcript_segment import TranscriptSegment, TranscriptSegmentDao
from core.database.models.transcription import Status, TranscriptionDao
from services.document_service import get_knowledge_type
from services import audio_service as audio_merger
from services.meeting_indexing_service import MeetingIndexingService
from services.meeting_processing_service import MeetingProcessingService
from services.dashscope_file_asr import DashScopeASRService, parse_asr_sentences
from rag.embedding import db_manager
from rag.splitter import Splitter
from core.storage.uploader import TmpFilesUploader

from .celery_app import celery_app


ASR_POLL_INTERVAL_SECONDS = 5
ASR_MAX_POLL_ATTEMPTS = 240
ASR_ACTIVE_PROVIDER_STATUSES = frozenset(
    {TaskStatus.PENDING, TaskStatus.RUNNING}
)
ASR_FAILED_PROVIDER_STATUSES = frozenset(
    {TaskStatus.FAILED, TaskStatus.CANCELED, TaskStatus.UNKNOWN}
)


def _schedule_meeting_file_asr_poll(
    task_id: str,
    provider_task_id: str,
    attempt: int,
) -> None:
    poll_meeting_file_asr.apply_async(
        args=[task_id, provider_task_id, attempt],
        countdown=ASR_POLL_INTERVAL_SECONDS,
    )


def _enqueue_minutes_indexing(meeting_id: str, minutes_id: str) -> None:
    """纪要生成后：索引纪要字段 + 全量重建会议转录句/turn_block。"""
    index_minutes_fields.delay(meeting_id, minutes_id)
    try:
        index_meeting_vectors.delay(meeting_id)
    except Exception:  # noqa: BLE001 —— 转录索引失败不影响纪要入库
        logger.exception("会议转录向量重建入队失败: meeting={}", meeting_id)


def _minutes_service() -> MinutesGenerationService:
    return MinutesGenerationService(enqueue_indexing=_enqueue_minutes_indexing)


def _processing_service() -> MeetingProcessingService:
    return MeetingProcessingService(
        transcription_repository=TranscriptionDao,
        meeting_repository=MeetingDao,
        minutes_service=_minutes_service(),
        segment_repository=TranscriptSegmentDao,
    )


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def index_meeting_vectors(self, meeting_id: str, since_sequence: int | None = None):
    """索引会议转录句与对话窗口块（meeting_segments 集合）。

    输入为会议ID（不再基于 Transcription.task_result）。
    since_sequence 非空时为会中增量索引（仅索引新句，不重建 turn_block）。
    """
    service = MeetingIndexingService(vector_store=db_manager)
    result = service.index(meeting_id, since_sequence=since_sequence)
    logger.info(
        "会议向量索引完成: meeting_id={} since={} documents={}",
        meeting_id,
        since_sequence,
        result["document_count"],
    )
    return result


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def index_minutes_fields(self, meeting_id: str, minutes_id: str):
    """把纪要结构化字段逐条写入 meeting_segments（doc_type=minutes_field）。"""
    service = MeetingIndexingService(vector_store=db_manager)
    result = service.index_minutes_fields(meeting_id, minutes_id)
    logger.info(
        "纪要字段索引完成: meeting_id={} minutes_id={} documents={}",
        meeting_id,
        minutes_id,
        result["document_count"],
    )
    return result


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 2},
)
def generate_meeting_minutes(self, minutes_id: str):
    """异步执行一条已创建的 generating 纪要记录（重新生成/切换模板用）。"""
    minutes = MinutesDao.get_by_id(minutes_id)
    if minutes is None:
        raise ValueError(f"minutes not found: {minutes_id}")
    if minutes.status != MinutesStatus.GENERATING.value:
        return {
            "status": minutes.status,
            "minutes_id": minutes.id,
            "meeting_id": minutes.meeting_id,
        }

    service = _minutes_service()
    updated = service.execute(minutes)

    # 纪要此前失败导致会议 ERROR 时，生成成功即恢复为 FINISH
    if updated.status == MinutesStatus.COMPLETE.value:
        meeting = MeetingDao.get_by_id(m_id=updated.meeting_id)
        if meeting is not None and meeting.status == MeetingStatus.ERROR.value:
            MeetingDao.update_status(meeting.id, MeetingStatus.FINISH.value)
            if meeting.task_id:
                TranscriptionDao.update_status(
                    meeting.task_id, Status.COMPLETE.value, error_message=None
                )

    return {
        "status": updated.status,
        "minutes_id": updated.id,
        "meeting_id": updated.meeting_id,
        "template": updated.template,
        "version": updated.version,
    }


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def archive_meeting_audio(
    self,
    task_id: str,
    meeting_id: str,
    participants_info: list[dict],
):
    """
    Merge and upload realtime audio without blocking meeting analysis.
    将会议的PCM音频使用ffmpeg进行合并
    """
    existing_task = TranscriptionDao.get_by_id(task_id)
    if existing_task is None:
        raise ValueError(f"transcription task not found: {task_id}")
    if existing_task.file_url:
        return {
            "status": "complete",
            "meeting_id": meeting_id,
            "file_url": existing_task.file_url,
        }

    merged_path = None
    try:
        merged_path = audio_merger.merge(participants_info)
        public_url = TmpFilesUploader.upload_from_temp_path(temp_path=merged_path)
        # 仅回填 file_url，避免与并发的纪要生成任务整对象互相覆盖字段
        updated = TranscriptionDao.update_file_url(task_id, public_url)
        if updated is None:
            raise ValueError(f"transcription task not found: {task_id}")

        for participant in participants_info:
            pcm_path = participant.get("audio_file_path")
            if pcm_path and os.path.exists(pcm_path):
                try:
                    os.remove(pcm_path)
                except OSError as exc:
                    logger.warning("PCM 归档后清理失败: path={} error={}", pcm_path, exc)
        logger.info("会议音频归档完成: meeting_id={}", meeting_id)
        return {"status": "complete", "meeting_id": meeting_id, "file_url": public_url}
    finally:
        if merged_path and os.path.exists(merged_path):
            os.remove(merged_path)


def _mark_transcription_error(task_id: str, message: str) -> None:
    from core.database.models.meeting import MeetingDao, MeetingStatus

    TranscriptionDao.update_status(task_id, Status.ERROR.value, error_message=message[:1000])
    meeting = MeetingDao.get_by_task_id(task_id)
    if meeting is not None:
        MeetingDao.update_status(meeting.id, MeetingStatus.ERROR.value)


def _store_uploaded_asr_segments(meeting_id: str, segments: list[dict]) -> list[int]:
    """把上传音频 ASR 句子写入 transcript_segment，返回用于证据引用的 sequence 列表。"""
    existing_max = TranscriptSegmentDao.get_max_sequence(meeting_id)
    if existing_max > 0:
        # 幂等：若上次已落库过，则不再重复插入
        return [existing_max]
    rows: list[TranscriptSegment] = []
    for index, item in enumerate(segments, start=1):
        rows.append(
            TranscriptSegment(
                meeting_id=meeting_id,
                sequence=index,
                speaker_id=str(item.get("speaker") or "Speaker_0"),
                speaker_name=str(item.get("speaker") or "Speaker_0"),
                text=item.get("text") or "",
                start_ms=int(item.get("begin_ms") or 0),
                end_ms=int(item.get("end_ms") or 0),
                word_timestamps=None,
                is_final=True,
            )
        )
    if rows:
        TranscriptSegmentDao.bulk_add(rows)
    return [row.sequence for row in rows]


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def submit_meeting_file_asr(self, task_id: str, public_url: str):
    """
    Start uploaded-file ASR once and ensure provider polling is scheduled.

    Celery retries after provider acceptance reuse the persisted provider task ID,
    avoiding a second ASR submission while still recovering a missed poll schedule.
    """
    task = TranscriptionDao.get_by_id(task_id)
    if task is None:
        raise ValueError(f"transcription task not found: {task_id}")
    if task.provider_task_id:
        # Celery may redeliver/retry this starter after DashScope accepted the
        # request. Resume polling instead of creating a duplicate provider job.
        _schedule_meeting_file_asr_poll(task_id, task.provider_task_id, attempt=0)
        logger.info(
            "文件 ASR 已存在，恢复状态轮询: task_id={} provider_task_id={}",
            task_id,
            task.provider_task_id,
        )
        return {
            "status": "already_submitted",
            "provider_task_id": task.provider_task_id,
        }
    provider_task_id = DashScopeASRService().submit(
        file_urls=[public_url],
        language_hints=["zh", "en"],
        diarization_enabled=True,
    )
    TranscriptionDao.update_provider_task_id(task_id, provider_task_id)
    _schedule_meeting_file_asr_poll(task_id, provider_task_id, attempt=0)
    return {"status": "submitted", "provider_task_id": provider_task_id}


@celery_app.task(bind=True)
def poll_meeting_file_asr(
    self,
    task_id: str,
    provider_task_id: str,
    attempt: int = 0,
):
    """Poll once and reschedule, freeing the worker between provider checks."""
    task = TranscriptionDao.get_by_id(task_id)
    if task is None:
        raise ValueError(f"transcription task not found: {task_id}")
    if task.status == Status.COMPLETE.value:
        return {"status": "complete", "task_id": task_id}

    try:
        output = DashScopeASRService().fetch(provider_task_id)
    except Exception as exc:
        if attempt >= ASR_MAX_POLL_ATTEMPTS - 1:
            message = f"ASR polling failed until timeout: {exc}"
            _mark_transcription_error(task_id, message)
            return {"status": "complete_with_errors", "error_message": message}
        _schedule_meeting_file_asr_poll(task_id, provider_task_id, attempt=attempt + 1)
        logger.warning("ASR 查询暂时失败，将重试: task_id={} error={}", task_id, exc)
        return {"status": "waiting", "provider_status": "FETCH_ERROR"}
    provider_status = str(output.get("task_status") or "").upper()
    if provider_status == TaskStatus.SUCCEEDED:
        parsed = parse_asr_sentences(output)
        meeting = MeetingDao.get_by_task_id(task_id)
        if meeting is None:
            raise ValueError(f"meeting not found for transcription task: {task_id}")
        _store_uploaded_asr_segments(meeting.id, parsed["segments"])
        logger.info(
            "上传音频 ASR 完成并落库: meeting={} segments={}",
            meeting.id,
            len(parsed["segments"]),
        )
        return _processing_service().process(task_id)
    if provider_status in ASR_FAILED_PROVIDER_STATUSES:
        message = f"ASR provider task ended with status {provider_status}"
        _mark_transcription_error(task_id, message)
        return {"status": "complete_with_errors", "error_message": message}
    if provider_status not in ASR_ACTIVE_PROVIDER_STATUSES:
        message = f"ASR provider returned unsupported status {provider_status or '<missing>'}"
        _mark_transcription_error(task_id, message)
        return {"status": "complete_with_errors", "error_message": message}
    if attempt >= ASR_MAX_POLL_ATTEMPTS - 1:
        message = "ASR provider task timed out after 20 minutes"
        _mark_transcription_error(task_id, message)
        return {"status": "complete_with_errors", "error_message": message}

    _schedule_meeting_file_asr_poll(task_id, provider_task_id, attempt=attempt + 1)
    return {"status": "waiting", "provider_status": provider_status}


@celery_app.task
def transcription(public_url: str | None = None, t_id: str | None = None):
    """会议转录后续处理任务。

    - 上传音频：transcript_segment 尚无记录，提交文件 ASR（带说话人分离），
      完成后由轮询任务批量落库并生成纪要；
    - 实时会议：transcript_segment 已由实时回调逐句写入，直接按模板生成纪要。
    """
    logger.info("START 后台任务开始")
    try:
        task = TranscriptionDao.get_by_id(t_id=t_id)
        if task is None:
            raise ValueError(f"transcription task not found: {t_id}")
        meeting = MeetingDao.get_by_task_id(t_id)
        if meeting is None:
            raise ValueError(f"meeting not found for transcription task: {t_id}")

        has_segments = TranscriptSegmentDao.get_max_sequence(meeting.id) > 0
        if not has_segments:
            audio_url = public_url or task.file_url
            if not audio_url:
                raise ValueError("uploaded-file transcription requires a public audio URL")
            submit_meeting_file_asr.delay(t_id, audio_url)
            logger.info("文件 ASR 已异步提交: task_id={}", t_id)
            return {"status": "asr_submitted"}

        result = _processing_service().process(t_id)
        if result.get("status") == "complete":
            logger.info("会议纪要生成成功，向量索引已异步提交")
        else:
            logger.error("会议纪要生成失败：{}", result.get("error_message", "ERROR"))
        return result
    except Exception as e:
        logger.exception(f"后台任务执行过程发生错误，请检查：{e}")
        try:
            _mark_transcription_error(t_id, str(e))
        except Exception as update_err:
            logger.error(f"更新 Transcription 和 Meeting 为失败状态时出错: {update_err}")
    finally:
        logger.info("FINISH 后台任务结束")


@celery_app.task
def parse_knowledge_file(
        file_path: str,
        file_suffix: str,
        knowledge_id: str,
        file_id: str,
):
    """
    知识库文件解析后台任务。

    由 knowledge.py 的 /upload 接口在创建 KnowledgeFile 记录（state=0）后通过
    parse_knowledge_file.delay(...) 触发。本任务在 Celery worker 中异步执行：
        1. 加载文档（MarkItDown / 语音转录 / 图片 OCR）；
        2. 按知识类型分块（语音走通用分块，文本/图片走 Markdown 分块）；
        3. 向量入库；
        4. 更新 KnowledgeFile.state 为成功(1) / 失败(2)；
        5. finally 清理临时文件。

    :param file_path: 持久化上传目录中的文件绝对路径，任务结束后由本任务删除
    :param file_suffix: 文件扩展名（不含点），如 pdf / docx / mp3
    :param knowledge_id: 知识库ID（写入统一集合 kb_chunks，metadata.knowledge_id 标识归属）
    :param file_id: 文件ID，KnowledgeFile 记录主键，用于回写解析状态
    """
    logger.info(f"[知识库解析] 开始 file_id={file_id}, knowledge_id={knowledge_id}, suffix={file_suffix}")
    try:
        kf = KnowledgeFileDao.get_by_id(file_id=file_id)
        if kf is None or kf.del_flag != 0:
            logger.warning(f"[知识库解析] 文件记录不存在或已删除，跳过解析 file_id={file_id}")
            return

        ktype = get_knowledge_type(f".{file_suffix}")

        from utils.file_loader import FileLoader
        loader = FileLoader()
        docs = loader.load_document(file_path=file_path, file_type=file_suffix)

        # 统一集合 kb_chunks：结构感知分块 + small-to-big 父子块（text/图片/语音同一路径）
        from services.kb_indexing_service import KbIndexingService
        index_result = KbIndexingService(vector_store=db_manager).index_file(
            knowledge_id=knowledge_id,
            file_id=file_id,
            docs=docs,
            ktype=int(ktype),
        )

        KnowledgeFileDao.update_state(
            file_id=file_id,
            state=FileState.SUCCESS.value,
            chunks_counts=index_result["chunks_counts"],
        )
        logger.info(
            f"[知识库解析] 成功 file_id={file_id}, chunks={index_result['chunks_counts']}, "
            f"parents={index_result['parent_count']}"
        )

    except Exception as e:
        logger.exception(f"[知识库解析] 失败 file_id={file_id}")
        try:
            KnowledgeFileDao.update_state(
                file_id=file_id,
                state=FileState.FAILED.value,
                fail_reason=str(e)[:1000],
            )
        except Exception as update_err:
            logger.error(f"[知识库解析] 写入失败状态时再次出错 file_id={file_id}: {update_err}")

    finally:
        try:
            if file_path and os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"[知识库解析] 已清理临时文件：{file_path}")
        except Exception as e:
            logger.warning(f"[知识库解析] 清理临时文件失败：{e}")
