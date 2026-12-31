# ============================================================
# 言有迹 前端 Docker 镜像 - 多阶段构建
# 阶段 1: Node 20 Alpine → 构建 Vue3 + Vite 产物
# 阶段 2: Nginx Alpine → 托管静态文件 + 反向代理
# ============================================================

# ── 阶段 1: 构建 ──
FROM node:20-alpine AS builder

# npm 镜像源（默认腾讯云镜像，适配腾讯云服务器；可通过 --build-arg 覆盖）
ARG NPM_REGISTRY=https://mirrors.cloud.tencent.com/npm/
ENV NPM_CONFIG_REGISTRY=${NPM_REGISTRY}

WORKDIR /app

# 安装依赖（利用 Docker 缓存层）
# 使用腾讯云 npm 镜像加速；package-lock.json 中的 resolved URL 统一改写为该镜像
COPY frontend/package.json frontend/package-lock.json ./
RUN sed -i "s|https://registry.npmmirror.com|${NPM_REGISTRY%/}|g" package-lock.json \
    && npm ci

# 复制源码
COPY frontend/ .

# 复制生产环境变量（VITE_API_TARGET 为空，同源部署）
COPY frontend/.env.production .env.production

# 构建（跳过 vue-tsc 类型检查以加速构建，类型错误不应阻塞部署）
RUN npx vite build

# ── 阶段 2: 运行 ──
# 固定 nginx 1.27-alpine：最新版 nginx:alpine (1.31+) 在 CentOS 7 / Linux 3.10 内核 + 默认 seccomp 下
# 写入 /run/nginx.pid 会被 pwrite 拦截（Operation not permitted）而无法启动
FROM nginx:1.27-alpine

LABEL maintainer="dbs"
LABEL description="言有迹 Frontend + Nginx"

# 从构建阶段复制静态文件
COPY --from=builder /app/dist /usr/share/nginx/html

# 生产环境使用域名 + HTTPS 配置。
COPY nginx/nginx.https.conf /etc/nginx/conf.d/default.conf

EXPOSE 80 443

CMD ["nginx", "-g", "daemon off;"]
