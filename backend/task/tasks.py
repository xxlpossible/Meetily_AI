# task/tasks.py
import os

from langchain_core.documents import Document
from dashscope.common.constants import TaskStatus
from loguru import logger

from core.database.models.knowledge_file import (
    FileState,
    KnowledgeFileDao,
    KnowledgeType,
)
from core.database.models.transcription import Status, TranscriptionDao
from agent.meeting.agent import MeetingAgent
from agent.meeting.models import MeetingAnalysisRequest
from agent.meeting.tools.asr import format_asr_output
from utils.file_loader import FileLoader
from services.document_service import get_knowledge_type
from services import audio_service as audio_merger
from services.meeting_indexing_service import MeetingIndexingService
from services.meeting_processing_service import MeetingProcessingService
from services.dashscope_file_asr import DashScopeASRService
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


def _split_meeting_text(text: str) -> list[str]:
    if not text.strip():
        return []
    chunks = Splitter.split_documents([Document(page_content=text)])
    return [chunk.page_content for chunk in chunks]


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def index_meeting_vectors(self, task_id: str):
    """
    Index a completed meeting independently from analysis completion.
    将经过Agent处理的解析内容进行向量化
    """
    from core.database.models.meeting import MeetingDao

    meeting = MeetingDao.get_by_task_id(task_id)
    if meeting is None:
        raise ValueError(f"meeting not found for transcription task: {task_id}")
    service = MeetingIndexingService(
        meeting_repository=MeetingDao,
        transcription_repository=TranscriptionDao,
        vector_store=db_manager,
        split_text=_split_meeting_text,
    )
    result = service.index(meeting.id)
    logger.info(
        "会议向量索引完成: meeting_id={} documents={}",
        meeting.id,
        result["document_count"],
    )
    return result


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
        task = TranscriptionDao.get_by_id(task_id)
        if task is None:
            raise ValueError(f"transcription task not found: {task_id}")
        task.file_url = public_url
        TranscriptionDao.update(task)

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

    task = TranscriptionDao.get_by_id(task_id)
    if task is not None:
        task.status = Status.ERROR.value
        task.task_result = {"status": "complete_with_errors", "error_message": message}
        TranscriptionDao.update(task)
    meeting = MeetingDao.get_by_task_id(task_id)
    if meeting is not None:
        MeetingDao.update_status(meeting.id, MeetingStatus.ERROR.value)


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
    existing_result = task.task_result or {}
    existing_provider_task_id = existing_result.get("provider_task_id")
    if existing_result.get("status") == "asr_waiting" and existing_provider_task_id:
        # Celery may redeliver/retry this starter after DashScope accepted the
        # request. Resume polling instead of creating a duplicate provider job.
        _schedule_meeting_file_asr_poll(
            task_id,
            existing_provider_task_id,
            attempt=0,
        )
        logger.info(
            "文件 ASR 已存在，恢复状态轮询: task_id={} provider_task_id={}",
            task_id,
            existing_provider_task_id,
        )
        return {
            "status": "already_submitted",
            "provider_task_id": existing_provider_task_id,
        }
    # 这是提交至ASR后，返回的ASR任务ID
    provider_task_id = DashScopeASRService().submit(
        file_urls=[public_url],
        language_hints=["zh", "en"],
        diarization_enabled=True,
    )
    task.task_result = {
        "status": "asr_waiting",
        "provider_task_id": provider_task_id,
    }
    TranscriptionDao.update(task)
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
    # 判断任务是否存在、是否已经提前完成
    task = TranscriptionDao.get_by_id(task_id)
    if task is None:
        raise ValueError(f"transcription task not found: {task_id}")
    if task.status == Status.COMPLETE.value and (task.task_result or {}).get(
        "status"
    ) == "complete":
        return task.task_result

    # 如果没有完成，则等待
    try:
        output = DashScopeASRService().fetch(provider_task_id)
    except Exception as exc:
        if attempt >= ASR_MAX_POLL_ATTEMPTS - 1:
            message = f"ASR polling failed until timeout: {exc}"
            _mark_transcription_error(task_id, message)
            return {"status": "complete_with_errors", "error_message": message}
        _schedule_meeting_file_asr_poll(
            task_id,
            provider_task_id,
            attempt=attempt + 1,
        )
        logger.warning("ASR 查询暂时失败，将重试: task_id={} error={}", task_id, exc)
        return {"status": "waiting", "provider_status": "FETCH_ERROR"}
    provider_status = str(output.get("task_status") or "").upper()
    # 查询到任务完成且成功
    if provider_status == TaskStatus.SUCCEEDED:
        transcript = format_asr_output(output)
        from core.database.models.meeting import MeetingDao

        service = MeetingProcessingService(
            transcription_repository=TranscriptionDao,
            meeting_repository=MeetingDao,
            agent_factory=MeetingAgent,
            enqueue_indexing=lambda finished_task_id: index_meeting_vectors.delay(
                finished_task_id
            ),
        )
        # 启动Agent进行文本解析
        return service.process(
            task_id,
            request=MeetingAnalysisRequest.from_transcript(
                sentences_with_time=transcript["sentences_with_time"],
                complete_text=transcript["complete_text"],
            ),
        )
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

    _schedule_meeting_file_asr_poll(
        task_id,
        provider_task_id,
        attempt=attempt + 1,
    )
    return {"status": "waiting", "provider_status": provider_status}


@celery_app.task
def transcription(
        public_url: str | None = None,
        t_id: str | None = None
):
    """语音转录后台任务"""
    from core.database.models.meeting import MeetingDao
    logger.info("START 后台任务开始")

    try:
        task = TranscriptionDao.get_by_id(t_id=t_id)
        if task is None:
            raise ValueError(f"transcription task not found: {t_id}")
        # 如果realtime_asr_text为空，就说明是上传的语音文件，需要使用ASR进行语音文件转文字
        if not task.realtime_asr_text:
            audio_url = public_url or task.file_url
            if not audio_url:
                raise ValueError("uploaded-file transcription requires a public audio URL")
            # 提交语音文件转文字的后台任务，语音文件已经提前上传至OSS生成public_url
            submit_meeting_file_asr.delay(t_id, audio_url)
            logger.info("文件 ASR 已异步提交: task_id={}", t_id)
            return {"status": "asr_submitted"}

        service = MeetingProcessingService(
            transcription_repository=TranscriptionDao,
            meeting_repository=MeetingDao,
            agent_factory=MeetingAgent,
            enqueue_indexing=lambda task_id: index_meeting_vectors.delay(task_id),
        )
        result = service.process(
            t_id,
            request=MeetingAnalysisRequest.from_realtime(
                task.realtime_asr_text
            )
        )
        if result.get("status") == "complete":
            logger.info("会议解析Agent执行成功，向量索引已异步提交")
        else:
            logger.error(
                "会议解析Agent执行失败，报错信息：{}",
                result.get("error_message", "ERROR"),
            )

    except Exception as e:
        logger.error(f"后台任务执行过程发生错误，请检查：{e}")
        try:
            task = TranscriptionDao.get_by_id(t_id=t_id)
            if task:
                task.status = Status.ERROR.value
                TranscriptionDao.update(task)
            from core.database.models.meeting import MeetingDao, MeetingStatus
            meeting = MeetingDao.get_by_task_id(t_id)
            if meeting:
                MeetingDao.update_status(meeting.id, MeetingStatus.ERROR.value)
                logger.info(f"会议 {meeting.id} 转录任务异常，状态更新为 ERROR")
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
    :param knowledge_id: 知识库ID，对应 ChromaDB 集合名 collection_kb_{knowledge_id}
    :param file_id: 文件ID，KnowledgeFile 记录主键，用于回写解析状态
    """
    logger.info(f"[知识库解析] 开始 file_id={file_id}, knowledge_id={knowledge_id}, suffix={file_suffix}")
    try:
        # 防御：任务被消费前文件可能已被删除（如用户在解析中删除文件）
        kf = KnowledgeFileDao.get_by_id(file_id=file_id)
        if kf is None or kf.del_flag != 0:
            logger.warning(f"[知识库解析] 文件记录不存在或已删除，跳过解析 file_id={file_id}")
            return

        # 判断知识类型：0文本 1语音 2图片
        ktype = get_knowledge_type(f".{file_suffix}")

        loader = FileLoader()
        docs = loader.load_document(file_path=file_path, file_type=file_suffix)

        # 语音转录为纯文本，用通用递归分块；文本/图片（OCR 可能含 Markdown 表格）用 MD 分块
        if ktype == KnowledgeType.AUDIO.value:
            chunks = Splitter.split_documents(docs)
        else:
            chunks = Splitter.split_markdown_documents(docs)

        metadata_list = []
        content_list = []
        for chunk in chunks:
            chunk.metadata.update({
                "knowledge_id": knowledge_id,
                "file_id": file_id,
                "type": ktype,  # 知识类型写入 metadata，方便向量库查询过滤
            })
            metadata_list.append(chunk.metadata)
            content_list.append(chunk.page_content)

        # 向量入库
        db_manager.add_documents(
            metadatas=metadata_list,
            collection_name=f"collection_kb_{knowledge_id}",
            documents=content_list,
            ids=[f"{file_id}_{i}" for i in range(len(content_list))]
        )

        # 更新状态为成功，写入分块数
        KnowledgeFileDao.update_state(
            file_id=file_id,
            state=FileState.SUCCESS.value,
            chunks_counts=len(content_list),
        )
        logger.info(f"[知识库解析] 成功 file_id={file_id}, chunks={len(content_list)}")

    except Exception as e:
        logger.exception(f"[知识库解析] 失败 file_id={file_id}")
        # 更新状态为失败，保存失败原因供前端展示
        try:
            KnowledgeFileDao.update_state(
                file_id=file_id,
                state=FileState.FAILED.value,
                fail_reason=str(e)[:1000],  # 截断，避免超长异常信息撑爆字段
            )
        except Exception as update_err:
            logger.error(f"[知识库解析] 写入失败状态时再次出错 file_id={file_id}: {update_err}")

    finally:
        # 无论成功/失败，都清理临时上传文件
        try:
            if file_path and os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"[知识库解析] 已清理临时文件：{file_path}")
        except Exception as e:
            logger.warning(f"[知识库解析] 清理临时文件失败：{e}")

