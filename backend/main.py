from utils.env import load_project_env

# 必须在所有业务模块导入之前加载项目根目录下的 .env，
# 否则 settings.py 等模块在 import 时无法读取环境变量
load_project_env()

from utils.log_config import setup_fastapi_logging

# 日志文件（backend.log）必须在导入业务模块/启动 uvicorn 前初始化
setup_fastapi_logging()

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.router import router
from app.middleware.cors import setup_cors


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


def create_app():
    """Create the FastAPI app and include the router."""

    fastapi_app = FastAPI(
        title="言有迹 API",
        description="言有迹 —— 实时会议与问答平台",
        version="1.0.0",
        lifespan=lifespan
    )

    setup_cors(fastapi_app)
    fastapi_app.include_router(router)

    return fastapi_app


app = create_app()

if __name__ == '__main__':
    import uvicorn

    uvicorn.run(
        app,
        host='0.0.0.0',
        port=31818,
        workers=1,
        ws_ping_timeout=60,
        ws_ping_interval=120,
        log_config=None,  # 禁用 uvicorn 自带日志配置，统一走 loguru 文件输出
    )
