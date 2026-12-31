# task/celery_app.py
import os

from celery import Celery

from settings import settings

# Celery 任务代码中的 loguru 日志写入独立文件（由 compose 的 CELERY_TASK_LOG_FILE 指定）
_celery_task_log_file = os.getenv("CELERY_TASK_LOG_FILE")
if _celery_task_log_file:
    from utils.log_config import add_loguru_file_sink
    add_loguru_file_sink(_celery_task_log_file, level=os.getenv("LOG_LEVEL", "INFO").upper())

# 创建 Celery 应用实例
celery_app = Celery('tasks')

# 配置
celery_app.conf.broker_url = settings.celery_redis_url
celery_app.conf.result_backend = settings.celery_redis_url
celery_app.conf.timezone = 'Asia/Shanghai'
celery_app.conf.enable_utc = False

# 自动发现任务
celery_app.autodiscover_tasks(['task'])

# 启动命令
# 进入 backend 目录 执行 celery -A task worker -l info -P eventlet
