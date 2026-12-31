"""统一日志配置工具：将 FastAPI（loguru + uvicorn）日志持久化到文件。

约定：
    - LOG_DIR 环境变量指定日志目录；Docker 中为 /app/logs（compose 挂载宿主机 ./logs）
    - 本地默认 backend/logs
    - 输出 backend.log，按大小滚动（20 MB）并保留 14 天压缩归档
"""
import logging
import os
import sys
from pathlib import Path

from loguru import logger

_LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()


def resolve_log_dir() -> Path:
    """日志目录：优先 LOG_DIR，否则 backend/logs（Docker 下为 /app/logs）。"""
    configured = os.getenv("LOG_DIR")
    if configured:
        path = Path(configured)
    else:
        path = Path(__file__).resolve().parent.parent / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def add_loguru_file_sink(file_name: str, *, level: str | None = None) -> Path:
    """为 loguru 增加文件输出（滚动 + 压缩），返回日志文件路径。"""
    log_dir = resolve_log_dir()
    log_path = log_dir / file_name
    logger.add(
        str(log_path),
        level=level or _LOG_LEVEL,
        encoding="utf-8",
        rotation="20 MB",
        retention="14 days",
        compression="gz",
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    return log_path


class _InterceptHandler(logging.Handler):
    """将标准 logging（uvicorn 等）转发到 loguru。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def setup_fastapi_logging() -> Path:
    """配置 FastAPI 主进程日志：控制台 + backend.log 文件，并接管 uvicorn 日志。"""
    logger.remove()
    logger.add(sys.stderr, level=_LOG_LEVEL, backtrace=False, diagnose=False)
    log_path = add_loguru_file_sink("backend.log")

    # uvicorn / fastapi 标准 logging 统一转发到 loguru（含访问日志）
    intercept = _InterceptHandler()
    root = logging.getLogger()
    root.handlers = [intercept]
    root.setLevel(_LOG_LEVEL)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        target = logging.getLogger(name)
        target.handlers = [intercept]
        target.propagate = False

    # SQLAlchemy echo 日志过于冗长，仅保留 WARNING 及以上，避免日志文件被 SQL 淹没
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

    logger.info("FastAPI 日志文件已就绪: {}", log_path)
    return log_path
