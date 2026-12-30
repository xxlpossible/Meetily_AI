# Meetily 生产环境部署指南

> **当前生产配置说明：** 正式入口为 `https://meeting.meetilyai.cn`（旧 `meetilyai.cn` / `www.meetilyai.cn` 已弃用，不做跳转），会议 STUN/TURN 使用 `turn.meetilyai.cn`。数据库名为 `meetily_db`。本文是部署、域名和 HTTPS 配置的统一维护入口。

> 从零开始，将 Meetily（实时会议与问答平台）部署到云服务器。
> 适用配置：**4核4G**，公网 IP **106.52.186.56**，操作系统 **CentOS 7.6（裸机，未预装任何软件）**。
> CentOS 7 已 EOL，官方 yum 源已下线，必须先按下文切换到 vault 归档源。

---

## 目录

- [1. 服务器与 DNS 准备](#1-服务器与-dns-准备)
- [2. 裸机初始化（CentOS 7.6）](#2-裸机初始化centos-76)
- [3. Docker 基础概念（新手必读）](#3-docker-基础概念新手必读)
- [4. 安装 Docker 环境](#4-安装-docker-环境)
- [5. 上传项目代码](#5-上传项目代码)
- [6. 配置环境变量](#6-配置环境变量)
- [7. 启动服务](#7-启动服务)
- [8. 验证部署](#8-验证部署)
- [9. 运维管理](#9-运维管理)
- [10. 4核4G 内存优化说明](#10-4核4g-内存优化说明)
- [11. 故障排查 FAQ](#11-故障排查-faq)
- [12. 数据备份与迁移](#12-数据备份与迁移)
- [13. 域名与 HTTPS 上线](#13-域名与-https-上线)

---

## 1. 服务器与 DNS 准备

### 1.1 目标服务器

| 配置项 | 内容 |
|--------|------|
| 公网 IP | `106.52.186.56` |
| 规格 | 4核4G |
| 操作系统 | CentOS 7.6（裸机，无 Docker/git） |
| 正式域名 | `meeting.meetilyai.cn` |
| TURN 域名 | `turn.meetilyai.cn` |

本项目用 Docker 部署一切，宿主机只需要装 git 和 Docker，不要在宿主机另装 MySQL/Nginx/Redis，避免端口冲突和资源浪费。

### 1.2 DNS 要求（部署前完成）

在 `meetilyai.cn` 的 DNS 控制台添加/更新以下 A 记录，两条都必须直接指向 `106.52.186.56`：

| 主机记录 | 类型 | 记录值 | 用途 |
|----------|------|--------|------|
| `meeting` | A | `106.52.186.56` | 网站正式入口（HTTPS/WSS） |
| `turn` | A | `106.52.186.56` | STUN/TURN 服务 |

注意：

- 旧 `@` / `www` 记录不再使用，不需要配置跳转。
- `turn` 子域必须 DNS-only/直连，不能经过 CDN 或 HTTP 代理。
- 域名需已完成所需备案；DNS 未生效前不要申请证书。

解析生效后验证：

```bash
getent ahostsv4 meeting.meetilyai.cn
getent ahostsv4 turn.meetilyai.cn
```

两条输出都应为 `106.52.186.56`。

### 1.3 安全组与防火墙端口

云控制台安全组入方向只开放业务所需端口：

| 端口 | 协议 | 建议来源 | 用途 |
|------|------|----------|------|
| 22 | TCP | 管理员固定 IP | SSH 管理 |
| 80 | TCP | `0.0.0.0/0` | HTTP 跳转和证书验证 |
| 443 | TCP | `0.0.0.0/0` | HTTPS 与 WSS |
| 3478 | TCP/UDP | `0.0.0.0/0` | STUN/TURN |
| 49152-49183 | UDP | `0.0.0.0/0` | TURN relay |

不要向公网开放 31818、3306 或 6379；FastAPI、MySQL 和 Redis 只通过 Docker 内部网络访问。

CentOS 7 默认使用 firewalld，如果处于启用状态，同步放行（Docker 发布端口通常走 iptables DOCKER 链，但为保险起见一并放行）：

```bash
sudo systemctl status firewalld
# 若 active，则执行：
sudo firewall-cmd --permanent --add-port=80/tcp
sudo firewall-cmd --permanent --add-port=443/tcp
sudo firewall-cmd --permanent --add-port=3478/tcp
sudo firewall-cmd --permanent --add-port=3478/udp
sudo firewall-cmd --permanent --add-port=49152-49183/udp
sudo firewall-cmd --reload
sudo firewall-cmd --list-ports
```

---

## 2. 裸机初始化（CentOS 7.6）

新服务器是裸机：没有 git、没有 Docker，且 CentOS 7 已于 2024-06-30 EOL，`mirror.centos.org` 已下线，直接 `yum install` 会报 "Could not resolve host / 404"。必须先修复 yum 源。

### 2.1 SSH 登录

```bash
ssh root@106.52.186.56
```

### 2.2 修复 yum 源（切换到 vault 归档源）

**方式 A：官方 vault 源（推荐先试）**

```bash
# 备份原配置
mkdir -p /etc/yum.repos.d/backup
cp /etc/yum.repos.d/CentOS-*.repo /etc/yum.repos.d/backup/

# 注释 mirrorlist、启用 baseurl 并指向 vault.centos.org
sed -i 's/^mirrorlist=/#mirrorlist=/g' /etc/yum.repos.d/CentOS-*.repo
sed -i 's|^#\?baseurl=http://mirror.centos.org|baseurl=http://vault.centos.org|g' /etc/yum.repos.d/CentOS-*.repo

yum clean all && yum makecache
```

**方式 B：阿里云 vault 镜像（国内服务器更快）**

```bash
sed -i 's/^mirrorlist=/#mirrorlist=/g' /etc/yum.repos.d/CentOS-*.repo
sed -i 's|^#\?baseurl=http://mirror.centos.org|baseurl=https://mirrors.aliyun.com/centos-vault|g' /etc/yum.repos.d/CentOS-*.repo

yum clean all && yum makecache
```

> 注意：不要换成仍在更新的 `mirrors.aliyun.com/centos/7/`——该路径已随 EOL 移除，必须使用 `centos-vault` 归档路径。若某个 repo 文件仍解析失败，检查其中是否残留 `$releasever` 之外的其他 mirror 地址。

### 2.3 安装基础工具与时区、swap

```bash
# git 与常用工具（Docker 安装还会用到 yum-utils）
yum install -y git curl wget vim yum-utils net-tools

# 时区
timedatectl set-timezone Asia/Shanghai

# 配置 2G swap，兜底内存峰值，防止 OOM
dd if=/dev/zero of=/swapfile bs=1M count=2048
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
free -h
```

### 2.4 创建非 root 用户（可选但推荐）

```bash
adduser meetily
passwd meetily
usermod -aG wheel meetily
```

后续步骤以 root 或具备 sudo 权限的用户执行均可。

---

## 3. Docker 基础概念（新手必读）

如果你不熟悉 Docker，先花 5 分钟理解这三个核心概念，后面的部署流程会非常顺畅。

### 3.1 一句话理解

| 概念 | 类比 | 说明 |
|------|------|------|
| **镜像 (Image)** | 建筑图纸 | 只读模板，定义了程序运行需要的一切（系统、依赖、代码） |
| **容器 (Container)** | 盖好的房子 | 镜像的运行实例，程序在容器里运行，容器之间互相隔离 |
| **Volume (数据卷)** | 保险柜 | 独立于容器和镜像的持久化存储，数据存在宿主机硬盘上 |

### 3.2 镜像 (Image) = 设计图纸

**镜像是只读的、不可变的模板。** 由 `Dockerfile` 构建而来。

你的项目有两个自制镜像：

| 镜像 | 构建来源 | 包含内容 |
|------|---------|---------|
| `meetily-backend` | `backend/Dockerfile` | Python 3.11 + FastAPI + ChromaDB + 你的代码 |
| `meetily-nginx` | `frontend/Dockerfile` | Nginx + 前端编译好的 HTML/JS/CSS |

其余镜像直接从 Docker Hub 下载，不需要自己构建：

| 镜像 | 来源 |
|------|------|
| `mysql:8.0` | Docker Hub 官方 |
| `redis:7-alpine` | Docker Hub 官方 |
| `coturn/coturn` | Docker Hub 官方 |

**特点**：图纸不能改，要改就得画新图纸（重新 `docker build`）。

### 3.3 容器 (Container) = 盖好的房子

**容器是镜像的运行实例。** 拿到图纸盖一栋房子，里面的程序开始运行。

```bash
docker compose up -d
# 效果：用镜像(图纸)创建容器(房子)，程序开始运行
```

**关键特点**：
- 从同一张图纸可以创建多个一模一样的容器
- 容器内部和外界是**隔离**的（有自己的文件系统、网络、进程）
- 容器可以随时删除重建，不会影响镜像

以 `meetily-backend` 容器为例：

```
┌──────────────────────────────────────┐
│  容器 meetily-backend (一座房子)       │
│                                      │
│  文件系统 (来自镜像 + Volume 挂载):     │
│    /app/main.py         ← 镜像自带    │
│    /app/config.yaml     ← 宿主机挂载   │
│    /app/chroma_db/      ← Volume 挂载 │
│                                      │
│  进程:                               │
│    uvicorn 正在运行，监听 31818 端口    │
│                                      │
│  网络:                               │
│    通过 meetily-net 网络              │
│    可以访问 mysql:3306                │
│    可以访问 redis:6379                │
└──────────────────────────────────────┘
```

### 3.4 Volume (数据卷) = 保险柜

**Volume 是独立于容器和镜像的持久化存储。** 容器删了，Volume 还在；镜像重构建了，Volume 还在。

```yaml
# docker-compose.yml 中定义
volumes:
  mysql_data:/var/lib/mysql
# ↑ 保险柜名字     ↑ 容器内的挂载点
```

**核心规则**：

```
容器删了        →  Volume 还在    ✅
镜像重构建了     →  Volume 还在    ✅
服务器重启了     →  Volume 还在    ✅
docker volume rm →  才真正删除     ❌ (需手动执行)
```

### 3.5 代码更新时发生了什么

```
git pull (代码变了)
    │
    ▼
docker compose up -d --build
    │
    ├── docker build → 画新图纸 (镜像更新)
    ├── 拆掉旧房子 (删除旧容器)，保险柜不受影响
    └── 用新图纸盖新房子，接上原来的保险柜，数据全在
```

**所以你完全不用担心数据丢失**。只要不手动敲 `docker volume rm`，数据永远在宿主机硬盘上。

### 3.6 你的服务器上最终的样子

```
你的服务器 (106.52.186.56)
│
├── /home/meetily/meetily/           ← 代码 + 配置文件 (宿主机)
│   ├── docker-compose.yml           ← 导演，定义整体架构
│   ├── .env                         ← 密钥，注入到容器
│   ├── .secrets/coturn_shared_secret← TURN 共享密钥（不进 Git）
│   ├── backend/config.yaml          ← 挂载进容器，可随时改
│   └── ...
│
├── Docker 容器 (运行中的房子)
│   ├── meetily-backend    ← FastAPI 在运行
│   ├── meetily-celery     ← 后台任务在运行（threads 池，并发 2）
│   ├── meetily-nginx      ← 网页在服务
│   ├── meetily-mysql      ← 数据库在运行（meetily_db）
│   ├── meetily-redis      ← 缓存在运行
│   └── meetily-coturn     ← STUN/TURN 中继在运行
│
└── Docker Volume (保险柜，数据持久化)
    ├── meetily-mysql-data/            ← MySQL 数据文件
    ├── meetily-redis-data/            ← Redis AOF 文件
    ├── meetily-chroma-data/           ← 向量数据库文件
    ├── meetily-checkpoints-data/      ← LangGraph 状态
    ├── meetily-uploads-data/          ← 用户上传的文件
    ├── meetily-knowledge-uploads-data/← 知识库文件
    ├── meetily-meeting-audio-data/    ← 会议录音
    └── meetily-certbot-webroot/       ← ACME 验证文件
```

> **记住一句话**：镜像是图纸，容器是房子，Volume 是保险柜。房子可以拆了重盖，保险柜永远在。

---

## 4. 安装 Docker 环境

裸机没有任何 Docker 组件，使用阿里云 Docker CE yum 源安装（CentOS 7 专用步骤）。

### 4.1 安装 Docker CE + Compose 插件

```bash
# 添加 docker-ce 阿里云 repo
sudo yum-config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo

# 安装 Docker 引擎与 compose 插件
sudo yum install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# 开机自启并立即启动
sudo systemctl enable --now docker
```

### 4.2 配置 Docker（非 root 用户 + 镜像加速）

```bash
# 将当前用户加入 docker 组（免 sudo 运行 docker 命令）
sudo usermod -aG docker $USER
newgrp docker

# 配置 Docker 镜像加速与日志上限
sudo mkdir -p /etc/docker
sudo tee /etc/docker/daemon.json <<-'EOF'
{
  "registry-mirrors": ["https://docker.1ms.run"],
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "10m",
    "max-file": "3"
  }
}
EOF

sudo systemctl daemon-reload
sudo systemctl restart docker
```

> 国内可用的 Docker Hub 加速地址时常变化；若拉取失败，参考 `docs/TROUBLESHOOTING.md` 第 2 节，用代理镜像站逐条拉取后 `docker tag`。

### 4.3 验证安装

```bash
docker --version
docker compose version
docker run hello-world
```

---

## 5. 上传项目代码

### 5.1 Git 克隆（推荐）

```bash
cd /home/meetily
git clone https://github.com/xxlpossible/Meetily_AI.git meetily
cd meetily
```

### 5.2 切换项目到正确的分支

```bash
cd /home/meetily/meetily
git checkout main           # 或你的部署分支
git branch --show-current   # 查看你当前的分支
```

---

## 6. 配置环境变量

### 6.1 复制并编辑生产环境变量

```bash
cd /home/meetily/meetily

# 复制模板
cp .env.production .env

# 编辑 .env，填入真实配置
vim .env
```

如果还没有 Coturn 密钥，在项目目录执行（已存在则不要重新生成）：

```bash
mkdir -p .secrets
openssl rand -hex 32 > .secrets/coturn_shared_secret
chmod 600 .secrets/coturn_shared_secret
```

### 6.2 必填配置项

以下是**必须填写**的配置项（在 `.env` 中找到并替换）：

| 环境变量 | 说明 | 获取方式 |
|----------|------|----------|
| `MYSQL_ROOT_PASSWORD` | MySQL root 密码 | 自行设置强密码（纯字母数字，见故障排查第 1 节） |
| `MYSQL_DATABASE` | 数据库名 | 模板默认 `meetily_db`，保持不动 |
| `JWT_SECRET_KEY` | JWT 签名密钥 | `openssl rand -hex 32` 生成 |
| `OSS_ACCESS_KEY_ID` | 阿里云 OSS AccessKey | [RAM 访问控制](https://ram.console.aliyun.com) |
| `OSS_ACCESS_KEY_SECRET` | 阿里云 OSS SecretKey | 同上 |
| `OSS_BUCKET_NAME` | OSS Bucket 名称 | [OSS 控制台](https://oss.console.aliyun.com) |
| `LLM_MODEL` / `LLM_BASE_URL` / `LLM_API_KEY` | 纪要与对话统一模型（默认 `deepseek-v4.1-flash-1214`） | 对应平台获取；未配置时逐字段回退 `CHAT_MODEL_*` |
| `DECISION_MODEL_*` | 意图路由决策模型 | 百炼工作空间；未配置时回退 `DASHSCOPE_*` |
| `REALTIME_ASR_*` | 实时 ASR 模型/VAD/句末静音 | 模板已给默认值，按需调整 |
| `DASHSCOPE_API_KEY` | 阿里云 DashScope API Key | [DashScope 控制台](https://dashscope.console.aliyun.com) |
| `TRANSCRIPTION_*` | 上传录音的文件 ASR 接口 | 对应平台获取 |
| `EMBEDDINGS_API_KEY` | Embedding 模型 API Key | SiliconFlow 等平台获取 |
| `RERANK_API_KEY` | Rerank 模型 API Key | 同上 |

长会议切块参数保持模板默认即可：`MEETING_CHUNK_CHARACTER_LIMIT=100000`、`MEETING_CHUNK_OVERLAP_SEGMENTS=1`。

### 6.3 生产环境域名、CORS 与 WebRTC 配置

正式域名部署时，在服务器 `.env` 中使用以下配置：

```ini
CORS_ORIGINS=https://meeting.meetilyai.cn

COTURN_REALM=turn.meetilyai.cn
COTURN_EXTERNAL_IP=106.52.186.56
WEBRTC_STUN_URLS=stun:turn.meetilyai.cn:3478
WEBRTC_TURN_URLS=turn:turn.meetilyai.cn:3478?transport=udp,turn:turn.meetilyai.cn:3478?transport=tcp
WEBRTC_REQUIRE_TURN=true
COTURN_CREDENTIAL_TTL_SECONDS=86400
COTURN_MIN_PORT=49152
COTURN_MAX_PORT=49183
```

注意：

- `COTURN_EXTERNAL_IP` 必须填写纯数字的公网 IPv4（`106.52.186.56`），不能填写域名。
- `COTURN_REALM` 沿用 `turn.meetilyai.cn`，但该子域的 A 记录必须指向新 IP `106.52.186.56`（见 1.2 节）。
- 不要把 HTTP 来源留在正式环境的 `CORS_ORIGINS` 中；旧域名不再保留。
- `.secrets/coturn_shared_secret` 创建后应持续复用，不要在每次部署时重新生成。
- 安全组必须开放 Coturn 使用的 3478 TCP/UDP 和 49152-49183 UDP，详见第 1.3 节。

### 6.4 config.yaml 说明

`config.yaml` 默认已配置为 Docker 地址，密码通过 `${MYSQL_ROOT_PASSWORD}` 从 `.env` 动态注入：

```yaml
database_url:
  "mysql+pymysql://root:${MYSQL_ROOT_PASSWORD:-123456}@mysql:3306/meetily_db?charset=utf8mb4"
redis_url: "redis://redis:6379/7"
celery_redis_url: "redis://redis:6379/9"
```

- **部署到服务器**：无需任何修改，`docker compose up -d` 即可
- **本地开发**：设置环境变量 `LOCAL_DEV=true`，`settings.py` 会自动将 `mysql`/`redis` 替换为 `127.0.0.1`

### 6.5 部署后如何修改 config.yaml

**config.yaml 通过 Volume 挂载，部署后可以直接在服务器上编辑：**

```bash
cd /home/meetily/meetily

# 直接编辑宿主机上的 config.yaml
vim backend/config.yaml

# 重启服务使修改生效
docker compose restart backend celery-worker
```

**原理**：docker-compose.yml 中配置了 `./backend/config.yaml:/app/config.yaml:ro`，宿主机文件覆盖容器内镜像自带的同名文件；`:ro` 表示容器内只读。

**一般你不需要改 config.yaml**，因为：
- 数据库/Redis 地址：部署后不会变
- 密码：通过 `.env` 中的 `MYSQL_ROOT_PASSWORD` 注入，改 `.env` 就行
- 所有 LLM 模型 API Key：已在 `.env` 中配置，不写在 config.yaml 里

### 6.6 部署后修改 .env 密钥

```bash
cd /home/meetily/meetily

# 编辑 .env（改密钥、API Key 等）
vim .env

# 重启容器使新配置生效
docker compose down
docker compose up -d
```

> **原理**：`.env` 文件在宿主机上，docker-compose 通过 `env_file` 在每次启动容器时重新注入环境变量。**不需要进入容器内部改任何文件。**

---

## 7. 启动服务

### 7.1 构建并启动所有容器

```bash
cd /home/meetily/meetily

# 构建镜像并启动（首次需要 5-10 分钟）
docker compose up -d --build
```

构建过程中会：
1. 拉取基础镜像（python:3.11-slim、node:20-alpine、nginx:alpine、mysql:8.0、redis:7-alpine、coturn/coturn）
2. 安装 Python 依赖（uv sync）
3. 构建前端静态文件（npm ci + vite build）
4. 按依赖顺序启动容器

> **首次上线顺序提示**：HTTPS 证书尚未签发时 nginx 会因证书文件缺失而启动失败。可先按第 13 节完成 certbot standalone 签发，再 `docker compose up -d --build`；或先 `docker compose up -d mysql redis backend celery-worker coturn` 起后端，签完证书再起 nginx。

### 7.2 查看启动状态

```bash
# 查看所有容器状态
docker compose ps

# 期望输出（所有容器 STATUS 为 Up）：
# NAME               STATUS
# meetily-nginx      Up
# meetily-backend    Up
# meetily-celery     Up
# meetily-mysql      Up (healthy)
# meetily-redis      Up
# meetily-coturn     Up (healthy)
```

### 7.3 查看日志

```bash
docker compose logs -f            # 所有服务
docker compose logs -f backend    # 只看后端
docker compose logs -f mysql      # 只看 MySQL
docker compose logs --tail=50 backend
```

---

## 8. 验证部署

### 8.1 访问前端

在浏览器中访问：`https://meeting.meetilyai.cn`

应能看到 Meetily 的登录/注册页面。

### 8.2 验证 API

```bash
# 在服务器上测试健康检查（nginx 提供）
curl https://meeting.meetilyai.cn/health

# HTTP 应 301 跳转到 HTTPS
curl -I http://meeting.meetilyai.cn
```

### 8.3 验证数据库连接

```bash
# 进入 MySQL 容器
docker compose exec mysql mysql -u root -p

# 查看数据库
SHOW DATABASES;
USE meetily_db;
SHOW TABLES;
EXIT;
```

### 8.4 验证 Redis

```bash
docker compose exec redis redis-cli PING
# 输出：PONG
```

---

## 9. 运维管理

### 9.1 常用命令（Docker 命令速查手册）

所有命令均在项目根目录（含 `docker-compose.yml` 的目录）执行。

**服务生命周期管理**

```bash
docker compose up -d                 # 后台启动所有服务（首次会构建镜像）
docker compose up -d backend         # 只启动（或重建）指定服务
docker compose stop                  # 停止所有容器（不删除，保留数据）
docker compose stop celery-worker    # 只停止指定容器
docker compose start                 # 启动已停止的容器
docker compose restart               # 重启所有服务（不重新构建镜像）
docker compose restart backend       # 只重启后端（改 config.yaml 后常用）
docker compose down                  # 停止并删除所有容器（保留数据卷）
docker compose down -v               # 停止并删除容器 + 数据卷（⚠️ 会清空数据，慎用）
```

**查看状态与日志**

```bash
docker compose ps                    # 查看所有容器运行状态
docker stats                         # 实时查看容器 CPU / 内存占用
docker compose logs -f backend       # 实时跟踪后端日志（排错最常用）
docker compose logs -f celery-worker # 实时跟踪 Celery 任务日志
docker compose logs --tail=50 backend
docker compose logs --since 30m backend
```

**进入容器 / 执行命令**

```bash
docker compose exec backend bash
docker compose exec celery-worker bash
docker compose exec mysql mysql -u root -p -e "SELECT 1"
docker compose exec redis redis-cli PING
docker compose exec backend ping -c 1 mysql   # 测试容器间网络
```

**重新构建 / 更新代码**

```bash
docker compose up -d --build                          # 代码更新后重建
docker compose up -d --build --no-deps backend        # 只重建后端
docker compose up -d --build --no-deps celery-worker
docker compose up -d --force-recreate backend         # 镜像没变，只改 compose 时用
docker compose pull                                   # 拉取最新基础镜像
```

> **什么时候用 `--build` / `--force-recreate` / `restart`？**
>
> | 命令 | 场景 |
> |------|------|
> | `docker compose restart backend` | 只改了宿主机上的 config.yaml / .env（无需重新构建镜像） |
> | `docker compose up -d --build` | 改了业务代码 / Dockerfile（需要重新构建镜像） |
> | `docker compose up -d --force-recreate backend` | 改了 docker-compose.yml 的卷挂载、端口、环境变量（镜像未变） |

**数据卷管理**

```bash
docker volume ls | grep meetily
docker volume inspect meetily-chroma-data -f '{{.Mountpoint}}'
```

> **常见坑**：本项目 backend 与 celery-worker **必须共用同一个 `meetily-chroma-data` 卷**（挂载到 `/app/chroma_db`），否则 Celery 解析写入的向量，backend 查询不到，导致 `get_file_chunks` 返回 404。修改 docker-compose.yml 后需执行 `docker compose up -d --force-recreate` 才能让卷挂载生效。

**清理与维护**

```bash
docker system df                   # 查看磁盘占用情况
docker system prune                # 清理停止的容器、悬空镜像、无用网络
docker image prune                 # 清理悬空镜像
```

> ⚠️ **数据安全提醒**：`down -v`、`volume prune` 会永久删除数据卷。日常停止用 `docker compose stop`，删除容器用 `docker compose down`（均保留数据卷）。

### 9.2 更新代码后重新部署

**重要**：不需要在本地打包镜像再上传！正确流程是「上传代码 → 服务器上构建」。

```bash
cd /home/meetily/meetily

# ① 拉取远程仓库最新信息（不改动本地代码）
git fetch origin

# ② 切换/更新到目标分支
git checkout main
git pull origin main

# ③ 重新构建并启动（Docker 会利用缓存加速）
docker compose up -d --build
```

> git 命令只更新服务器磁盘上的**源码文件**，运行中的容器仍是旧代码，必须执行第 ③ 步才会生效。

Docker 分层缓存机制：
- `pyproject.toml` / `package.json` 没变 → 依赖层直接复用缓存
- 只改了业务代码 → 仅重建源码层（很快）
- 改了依赖 → 自动重建依赖层（稍慢，约 2-5 分钟）

**零停机更新后端（不影响用户访问）**：

```bash
git pull
docker compose up -d --build --no-deps backend celery-worker
```

### 9.3 修改密钥和配置信息

所有敏感信息通过 `.env` 文件管理，**不会被打包进 Docker 镜像**（`.dockerignore` 排除了 `.env`）。修改宿主机上的 `.env` / `backend/config.yaml` 后按第 6.5 / 6.6 节重启对应服务即可，永远不需要进入容器内部改文件。

### 9.4 MySQL 和 Redis 的服务地址

**部署后各服务在 Docker 内部网络中的地址：**

| 服务 | 容器内部地址 | 对外暴露 |
|------|-------------|----------|
| MySQL | `mysql:3306` | ❌ 仅 Docker 内网 |
| Redis | `redis:6379` | ❌ 仅 Docker 内网 |
| 后端 API | `backend:31818` | ❌ 仅 Docker 内网 |
| Nginx | 80/443 | ✅ 公网 |
| Coturn | 3478 + relay UDP | ✅ 公网（独立 turn-net） |

**自动接入机制**：Docker Compose 创建了 `meetily-net` 虚拟网络，所有内部容器**直接用服务名（如 `mysql`、`redis`）即可互相访问**。远程维护数据库时使用 SSH 隧道，不要把 3306 暴露给公网。

### 9.5 代码更新是否会丢失数据？

**不会丢失任何数据！** 数据全部在 Docker Volume 中：

| 数据 | 存储方式 | 更新代码后 |
|------|---------|-----------|
| MySQL 数据库 | Volume `meetily-mysql-data` | ✅ 完好无损 |
| Redis 缓存 | Volume `meetily-redis-data` | ✅ 完好无损 |
| ChromaDB 向量库 | Volume `meetily-chroma-data` | ✅ 完好无损 |
| LangGraph 状态 | Volume `meetily-checkpoints-data` | ✅ 完好无损 |
| 用户上传文件 | Volume `meetily-uploads-data` 等 | ✅ 完好无损 |
| 应用代码 | 镜像内 | 被新版本替换 |

只有手动 `docker volume rm` 才会删除数据。

### 9.6 设置 Docker 开机自启

```bash
sudo systemctl enable docker   # 第 4.1 节已设置，确认即可
# 容器配置了 restart: unless-stopped，会自动重启
```

### 9.7 监控资源使用

```bash
docker stats     # 容器资源占用
free -h          # 系统内存与 swap
df -h            # 磁盘使用
top              # 进程监控（可选 yum install -y htop）
```

---

## 10. 4核4G 内存优化说明

### 10.1 各服务内存分配（与 docker-compose.yml 一致）

| 服务 | 内存上限 | 预留内存 | swap 上限 |
|------|----------|----------|-----------|
| Nginx | 64MB | 32MB | - |
| FastAPI 后端 | 768MB | 384MB | 1024MB |
| Celery Worker | 768MB | 384MB | 1024MB |
| MySQL 8.0 | 512MB | 320MB | 640MB |
| Redis 7 | 128MB | 96MB | 160MB |
| Coturn | 64MB | 32MB | - |
| **合计上限** | **~2.25GB** | - | - |

> 4核4G 下限额合计约 2.25GB，为宿主机系统、Docker 守护进程和文件缓存保留约 1.7GB 余量；另有 2GB swap 兜底极端峰值（见第 2.3 节）。

### 10.2 MySQL 优化

```yaml
# docker-compose.yml 中已配置：
--innodb-buffer-pool-size=268435456   # 256M InnoDB 缓冲池
--max-connections=30                  # 最大连接数
--performance-schema=OFF              # 关闭性能监控省内存
```

### 10.3 Celery 并发

```yaml
# celery-worker 使用 threads 池、并发 2：
--concurrency=2
--pool=threads
```

任务以 IO 等待为主（ASR 轮询、LLM/Embedding API 调用）；SQLModel session 按调用创建，Chroma `PersistentClient` 为进程内单例（chromadb 线程安全），threads 池可行。768MB 限额允许两个任务的内存峰值叠加。

### 10.4 Redis 持久化

```yaml
--appendonly yes
--appendfsync everysec
--maxmemory 96mb
--maxmemory-policy allkeys-lru   # 内存满时淘汰最少使用的 key
```

### 10.5 系统级优化

已配置 2GB swap（见第 2.3 节），极端情况下可防止 OOM。backend/celery 容器保留 `MALLOC_ARENA_MAX=2` 与 `MALLOC_TRIM_THRESHOLD_=65536`，抑制原生扩展的内存驻留。

---

## 11. 故障排查 FAQ

更多历史踩坑记录见 [docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md)。

### Q1：`yum install` 报 Could not resolve host / 404

CentOS 7 已 EOL，官方源已下线。按第 2.2 节切换到 vault.centos.org 或阿里云 centos-vault 镜像。

### Q2：`docker compose up -d` 后容器一直重启

```bash
docker compose logs --tail=50 <容器名>

# 常见原因：
# 1. .env 文件未配置或配置错误
# 2. 证书未签发导致 nginx 启动失败（见第 13 节）
# 3. MySQL 未就绪时后端已启动（docker-entrypoint.sh 会等待 120 秒）
# 4. 端口冲突（80/443 被宿主机其他进程占用）
```

### Q3：MySQL 连接失败

```bash
docker compose logs mysql | grep "ready for connections"
docker compose exec mysql mysql -u root -p -e "SELECT 1"
# 如果密码不对，检查 .env 中的 MYSQL_ROOT_PASSWORD（不要用特殊字符）
```

### Q4：前端页面 502 Bad Gateway

```bash
docker compose ps backend
docker compose logs --tail=50 backend
# 常见原因：LLM API Key 等配置错误导致启动失败；backend 尚未就绪
```

### Q5：容器内无法访问外网

```bash
docker compose exec backend ping -c 1 baidu.com
# 如果失败，重启 Docker
sudo systemctl restart docker
docker compose up -d
```

### Q6：磁盘空间不足

```bash
df -h
docker system prune -a
# 注意：不要随手加 --volumes，会删除未挂载的数据卷！
```

### Q7：构建时 `uv sync` 失败

```bash
# 检查 PyPI 源连通性；必要时在 backend/Dockerfile 的 uv sync 前添加：
# ENV UV_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
```

### Q8：内存不足导致容器被 Kill

```bash
dmesg | grep -i oom
docker inspect <容器名> | grep -A5 "State"
# 确认 swap 已启用（free -h）；必要时调整 docker-compose.yml 中各服务 mem_limit
```

---

## 12. 数据备份与迁移

### 12.1 备份 MySQL 数据

```bash
# 导出整个数据库
docker compose exec mysql mysqldump -u root -p meetily_db > backup_$(date +%Y%m%d).sql

# 自动备份脚本（crontab 每日凌晨 2 点）
cat > /home/meetily/backup.sh << 'EOF'
#!/bin/bash
BACKUP_DIR="/home/meetily/backups"
mkdir -p $BACKUP_DIR
DATE=$(date +%Y%m%d_%H%M%S)
docker compose -f /home/meetily/meetily/docker-compose.yml exec -T mysql \
  mysqldump -u root -p${MYSQL_ROOT_PASSWORD} meetily_db > ${BACKUP_DIR}/mysql_${DATE}.sql
# 保留最近 7 天的备份
find ${BACKUP_DIR} -name "mysql_*.sql" -mtime +7 -delete
EOF

chmod +x /home/meetily/backup.sh
(crontab -l 2>/dev/null; echo "0 2 * * * /home/meetily/backup.sh") | crontab -
```

### 12.2 备份 Docker 数据卷

```bash
tar -czf meetily_volumes_$(date +%Y%m%d).tar.gz \
  /var/lib/docker/volumes/meetily-mysql-data \
  /var/lib/docker/volumes/meetily-redis-data \
  /var/lib/docker/volumes/meetily-chroma-data \
  /var/lib/docker/volumes/meetily-checkpoints-data \
  /var/lib/docker/volumes/meetily-uploads-data \
  /var/lib/docker/volumes/meetily-knowledge-uploads-data \
  /var/lib/docker/volumes/meetily-meeting-audio-data
```

### 12.3 迁移到新服务器

```bash
# 在旧服务器上
cd /home/meetily/meetily
docker compose down
tar -czf meetily_backup.tar.gz .env .secrets docker-compose.yml
# 备份数据卷（见上节）

# 传输到新服务器
scp meetily_backup.tar.gz root@<新IP>:/home/meetily/
scp meetily_volumes_*.tar.gz root@<新IP>:/home/meetily/

# 在新服务器上（先按第 2/4 节完成裸机初始化）
cd /home/meetily
tar -xzf meetily_backup.tar.gz -C meetily/
tar -xzf meetily_volumes_*.tar.gz -C /  # 恢复数据卷
cd meetily
docker compose up -d
```

迁移后记得更新 DNS A 记录、`.env` 中的 `COTURN_EXTERNAL_IP`，并在新服务器重新签发证书。

---

## 13. 域名与 HTTPS 上线

本节以正式域名 `meeting.meetilyai.cn` 为例。最终访问关系如下：

- `http://meeting.meetilyai.cn` → 301 → `https://meeting.meetilyai.cn`
- `https://meeting.meetilyai.cn` → 前端 + API + WSS
- `turn.meetilyai.cn` → STUN/TURN 服务（3478 + relay UDP）

旧 `meetilyai.cn` / `www.meetilyai.cn` 已弃用，不配置跳转。

开始前确认：DNS 两条 A 记录已生效（1.2 节）、安全组/防火墙已放行（1.3 节）、域名已备案。

### 13.1 安装 certbot（CentOS 7 使用 pip + venv 方式）

CentOS 7 的 EPEL certbot 版本过旧且依赖冲突多，推荐用 Python venv 安装官方 certbot：

```bash
# 基础 Python3（vault 源提供 3.6，足够运行 certbot）
sudo yum install -y python3 python3-pip

# 独立 venv，避免污染系统 Python
sudo python3 -m venv /opt/certbot
sudo /opt/certbot/bin/pip install --upgrade pip
sudo /opt/certbot/bin/pip install certbot
sudo ln -sf /opt/certbot/bin/certbot /usr/bin/certbot

certbot --version
```

### 13.2 首次签发证书（standalone）

首次签发时 nginx 尚未运行（或先停掉），让 certbot 独占 80 端口：

```bash
cd /home/meetily/meetily

# 如果 nginx 已在运行，先释放 80 端口
docker compose stop nginx 2>/dev/null || true

sudo certbot certonly \
  --standalone \
  --cert-name meeting.meetilyai.cn \
  -d meeting.meetilyai.cn \
  --email <你的邮箱> \
  --agree-tos \
  --no-eff-email
```

尖括号只表示占位符，实际邮箱地址不要包含 `<` 或 `>`。签发失败时先 `docker compose start nginx` 恢复服务，再排查 DNS 和 80 端口。

验证证书及文件权限：

```bash
sudo certbot certificates
sudo test -r /etc/letsencrypt/live/meeting.meetilyai.cn/fullchain.pem
sudo test -r /etc/letsencrypt/live/meeting.meetilyai.cn/privkey.pem
```

`/etc/letsencrypt/live/` 下的文件是指向 `archive/` 的符号链接，因此项目已在 `docker-compose.yml` 中只读挂载整个 `/etc/letsencrypt`，不要改成仅挂载两个证书文件。

### 13.3 检查 Nginx 配置并上线

当前项目已经完成 HTTPS 配置：

- `frontend/Dockerfile` 使用 `nginx/nginx.https.conf`，并声明 80/443 端口。
- `docker-compose.yml` 发布 80/443，只读挂载 `/etc/letsencrypt`，并挂载 `certbot_webroot` 卷到 `/var/www/certbot` 供 ACME 验证。
- `nginx/nginx.https.conf` 负责 ACME challenge、HTTP 301 跳转、HTTPS、API 和 WebSocket 代理（仅 `meeting.meetilyai.cn`，无 www 跳转块）。

执行配置校验和部署：

```bash
cd /home/meetily/meetily

docker compose config -q
docker compose build nginx

# 确保后端已运行，以便临时 Nginx 容器可以解析 backend 服务名
docker compose up -d backend
docker compose run --rm --no-deps nginx nginx -t

docker compose up -d --build
docker compose exec nginx nginx -t
docker compose ps
```

所有容器应为 `Up` 或 `healthy`。如果 Nginx 未启动：

```bash
docker compose logs --tail=100 nginx
```

### 13.4 验证域名、HTTPS 和 WebSocket 入口

```bash
curl -I http://meeting.meetilyai.cn
curl -I https://meeting.meetilyai.cn
curl https://meeting.meetilyai.cn/health
```

预期结果：

- HTTP 返回 301，跳转到 `https://meeting.meetilyai.cn`。
- HTTPS 正常返回，`/health` 返回 `OK`。
- 前端 API 使用同源 `/api/v1`，会议 WebSocket 使用 `wss://meeting.meetilyai.cn`。

检查证书有效期和 SAN：

```bash
openssl s_client \
  -connect meeting.meetilyai.cn:443 \
  -servername meeting.meetilyai.cn </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -issuer -dates -ext subjectAltName
```

证书的 SAN 必须包含 `DNS:meeting.meetilyai.cn`。完成网页登录、API 请求和跨网络会议测试后再视为上线成功。

### 13.5 配置证书自动续期（webroot，无需停机）

nginx 的 80 端口已保留 `/.well-known/acme-challenge/` location（webroot `/var/www/certbot`，对应 `meetily-certbot-webroot` 卷），续期时不需要停止 nginx。

先确认宿主机上的卷路径：

```bash
docker volume inspect meetily-certbot-webroot -f '{{.Mountpoint}}'
# 通常为 /var/lib/docker/volumes/meetily-certbot-webroot/_data
```

用 webroot 方式做一次续期演练（首次 standalone 签发后切换验证方式）：

```bash
sudo certbot certonly \
  --webroot \
  -w /var/lib/docker/volumes/meetily-certbot-webroot/_data \
  --cert-name meeting.meetilyai.cn \
  -d meeting.meetilyai.cn \
  --dry-run
```

演练通过后，把该 webroot 路径写入续期配置（`sudo vim /etc/letsencrypt/renewal/meeting.meetilyai.cn.conf`，在 `[renewalparams]` 中设置 `authenticator = webroot`、`webroot_path = /var/lib/docker/volumes/meetily-certbot-webroot/_data`，并添加 `[[webroot_map]]` 段将 `meeting.meetilyai.cn` 映射到同一路径）。

续期成功后需要让 nginx 重新加载证书，创建 post hook：

```bash
sudo mkdir -p /etc/letsencrypt/renewal-hooks/post
sudo tee /etc/letsencrypt/renewal-hooks/post/meetily-reload-nginx.sh <<'EOF'
#!/bin/sh
/usr/bin/docker exec meetily-nginx nginx -s reload
EOF
sudo chmod 755 /etc/letsencrypt/renewal-hooks/post/meetily-reload-nginx.sh
```

CentOS 7 没有 certbot 自带的 systemd timer，用 crontab 定时续期：

```bash
(crontab -l 2>/dev/null; echo "0 3 * * * /usr/bin/certbot renew --quiet") | crontab -

# 验证完整续期流程
sudo certbot renew --dry-run
docker compose ps nginx
curl -I https://meeting.meetilyai.cn
```

如果 `docker` 不在 `/usr/bin/docker`（`command -v docker` 确认），同步修改 hook 脚本中的路径。

### 13.6 回滚与故障排查

| 问题 | 排查方式 |
|------|----------|
| 域名未解析或解析错误 | `getent ahostsv4 meeting.meetilyai.cn`，核对 DNS 记录和 TTL |
| 证书申请失败 | 检查 80/TCP、安全组、DNS；运行 `sudo certbot certificates` |
| 443 端口不通 | 检查安全组/firewalld，并运行 `sudo ss -lntp \| grep ':443'` |
| Nginx 启动失败 | `docker compose logs --tail=100 nginx`，检查证书路径和 `nginx -t` |
| API 返回 502 | `docker compose ps backend` 和 `docker compose logs --tail=100 backend` |
| 会议跨网络无法连接 | 检查 `turn` DNS、3478 TCP/UDP、relay UDP 端口和 Coturn 日志 |
| 自动续期失败 | `sudo certbot renew --dry-run`，检查 webroot 卷路径和 hook 中的 Docker 路径 |

如果 HTTPS Nginx 无法启动，先查看日志并修复证书或配置问题。普通 `docker compose down` 不会删除数据卷；不要执行 `docker compose down -v`。

---

## 附录 A：项目架构图

```
┌──────────────────────────────────────────────────┐
│                   用户浏览器                        │
└─────────────────┬────────────────────────────────┘
                  │ HTTPS :443 / WSS
                  ▼
┌──────────────────────────────────────────────────┐
│              Nginx (meetily-nginx)                 │
│  ┌──────────────────┐  ┌────────────────────────┐ │
│  │ 静态文件 (dist/)  │  │ /api/* 反向代理          │ │
│  │ History 路由兜底   │  │ WebSocket Upgrade 头    │ │
│  └──────────────────┘  └───────────┬────────────┘ │
└────────────────────────────────────┼──────────────┘
                                     │
                  ┌──────────────────┼──────────────────┐
                  ▼                  ▼                  ▼
┌─────────────────────┐ ┌─────────────────────┐ ┌─────────────────────┐
│   backend :31818     │ │  celery-worker      │ │   mysql :3306       │
│  FastAPI + Uvicorn   │ │  Celery threads 池  │ │   MySQL 8.0         │
│  + ChromaDB (本地)   │ │  Concurrency=2      │ │   buffer_pool=256M  │
│  + LangGraph SQLite  │ └─────────┬───────────┘ │   meetily_db        │
└──────────┬──────────┘           │             └─────────────────────┘
           │                      │
           └──────────┬───────────┘
                      ▼
          ┌─────────────────────┐      ┌─────────────────────┐
          │   redis :6379       │      │  coturn :3478       │
          │   Redis 7 (AOF)     │      │  STUN/TURN 中继     │
          │   maxmemory=96MB    │      │  独立 turn-net      │
          └─────────────────────┘      └─────────────────────┘
```

## 附录 B：端口说明

| 端口 | 服务 | 对外暴露 | 说明 |
|------|------|----------|------|
| 80 | Nginx | ✅ | HTTP 跳转及 Let's Encrypt 验证 |
| 443 | Nginx | ✅ | HTTPS 与 WSS 正式入口 |
| 3478 | Coturn | ✅ | STUN/TURN（TCP/UDP） |
| 49152-49183 | Coturn | ✅ | TURN relay（UDP） |
| 31818 | FastAPI | ❌ | 仅 Docker 内部网络访问 |
| 3306 | MySQL | ❌ | 仅 Docker 内部网络访问 |
| 6379 | Redis | ❌ | 仅 Docker 内部网络访问 |

> 生产环境安全组不要开放 31818、3306 或 6379。远程维护数据库时优先使用 SSH 隧道，不要临时把数据库端口暴露给整个公网。

## 附录 C：目录结构（部署相关）

```
meetily/
├── docker-compose.yml          # Docker Compose 编排文件（六服务，4核4G 限额）
├── .dockerignore               # Docker 构建忽略规则
├── .env.production             # 生产环境变量模板
├── .env                        # 生产环境变量（需手动创建）
├── .secrets/
│   └── coturn_shared_secret    # TURN 共享密钥（服务器生成，不进 Git）
├── nginx/
│   ├── nginx.conf              # 纯 HTTP 配置（仅供回滚参考）
│   └── nginx.https.conf        # 当前正式 HTTPS 配置（meeting.meetilyai.cn）
├── backend/
│   ├── Dockerfile              # 后端镜像构建文件
│   ├── docker-entrypoint.sh    # 启动脚本（等待 MySQL + 初始化 + 启动）
│   ├── config.yaml             # 数据库/Redis 地址配置（meetily_db）
│   ├── sql/meetily_db.sql      # 建库建表脚本
│   ├── main.py                 # FastAPI 入口
│   └── ...
└── frontend/
    ├── Dockerfile              # 前端多阶段构建文件
    └── ...
```

---

> **文档维护**：如部署过程中遇到问题，请记录并更新本文档的 FAQ 部分。