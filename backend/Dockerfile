# ============================================================
# 言有迹 后端 Docker 镜像
# 基于 python:3.11-slim，使用 uv 管理依赖
# ============================================================

FROM python:3.11-slim

LABEL maintainer="dbs"
LABEL description="言有迹 FastAPI Backend"

# 镜像源（默认腾讯云镜像，适配腾讯云服务器；可通过 --build-arg 覆盖）
ARG DEBIAN_MIRROR=mirrors.cloud.tencent.com
ARG PYPI_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple
ARG PYPI_PACKAGE_BASE=https://mirrors.cloud.tencent.com/pypi

# 系统依赖：gcc 用于编译某些 Python 包，libmagic 用于文件类型检测，
# ffmpeg 用于会议录音的多路音频合并/转码（audio_service.py 通过 subprocess 调用）
# 使用腾讯云 Debian 镜像源加速
RUN sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libmagic1 \
    ffmpeg \
    tzdata \
    && ln -snf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime \
    && echo "Asia/Shanghai" > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# 安装 uv（快速 Python 包管理器，使用腾讯云 PyPI 镜像）
RUN pip install --no-cache-dir -i ${PYPI_INDEX_URL} uv

WORKDIR /app

# 设置虚拟环境路径，让 uv 和后续命令都能找到
ENV VIRTUAL_ENV=/app/.venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

# 设置时区为北京时间（UTC+8），修复容器日志时间相差 8 小时的问题
ENV TZ=Asia/Shanghai

# ---- 第一阶段：安装依赖（利用 Docker 缓存层） ----
COPY backend/pyproject.toml backend/uv.lock ./

# 安装 Python 依赖到虚拟环境（不安装 dev 依赖）
# uv.lock 中的包 URL 指向清华源；构建时改写为所选镜像的包下载路径（默认腾讯云）
RUN sed -i "s|https://pypi.tuna.tsinghua.edu.cn/packages|${PYPI_PACKAGE_BASE}/packages|g; s|https://pypi.tuna.tsinghua.edu.cn/simple|${PYPI_INDEX_URL%/}|g" uv.lock \
    && uv sync --frozen --no-dev --index-url ${PYPI_INDEX_URL}

# ---- 第二阶段：复制源码 ----
COPY backend/ .

# 创建数据目录
RUN mkdir -p /app/chroma_db /app/uploads /app/temp

# 启动脚本
COPY backend/docker-entrypoint.sh /app/docker-entrypoint.sh
RUN chmod +x /app/docker-entrypoint.sh

EXPOSE 31818

ENTRYPOINT ["/app/docker-entrypoint.sh"]
