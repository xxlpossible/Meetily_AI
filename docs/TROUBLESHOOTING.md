# Meetily 部署踩坑记录

本文档记录了项目实际部署过程中遇到的各类问题和解决方案，供后续排查参考。

---

## 目录

- [1. MySQL 密码不要使用特殊字符](#1-mysql-密码不要使用特殊字符)
- [2. Docker 镜像拉取失败](#2-docker-镜像拉取失败)
- [3. apt-get update 构建卡死](#3-apt-get-update-构建卡死)
- [4. uv sync 安装的包无法被 python 找到](#4-uv-sync-安装的包无法被-python-找到)
- [5. set -e 导致循环提前退出](#5-set--e-导致循环提前退出)
- [6. config.yaml 跨行值被 grep 截断](#6-configyaml-跨行值被-grep-截断)
- [7. 前端注册请求缺少 confirmPassword 字段](#7-前端注册请求缺少-confirmpassword-字段)
- [8. Celery 容器执行了 Backend 的 entrypoint](#8-celery-容器执行了-backend-的-entrypoint)
- [9. Docker 容器中路径推算错误](#9-docker-容器中路径推算错误)
- [10. 缺少 Volume 导致文件无法持久化](#10-缺少-volume-导致文件无法持久化)
- [11. 构建镜像写入磁盘慢](#11-构建镜像写入磁盘慢)
- [12. Celery 与 backend 未共用 ChromaDB 卷，导致向量"写入了却查不到"](#12-celery-与-backend-未共用-chromadb-卷导致向量写入了却查不到)
- [13. 容器日志时间相差 8 小时（时区问题）](#13-容器日志时间相差-8-小时时区问题)
- [14. MeetingRoom 三人会议缺少音频、转录延迟与音文不同步](#14-meetingroom-三人会议缺少音频转录延迟与音文不同步)

---

## 1. MySQL 密码不要使用特殊字符

**问题**：MySQL 密码设置为 `meetily@0311&` 时，`&` 被 shell 解析为后台运行符号，`@` 在 URL 中被误解析，导致连接失败。

**错误日志**：
```
连接 MySQL 失败: Can't connect to MySQL server on '0311&@mysql'
```

**解决方案**：使用纯字母数字密码，如 `meetily2026`。修改 `.env` 后需要重建 MySQL 数据卷：

```bash
sed -i 's/MYSQL_ROOT_PASSWORD=.*/MYSQL_ROOT_PASSWORD=meetily2026/' .env
docker compose down
docker volume rm meetily-mysql-data
docker compose up -d --build
```

---

## 2. Docker 镜像拉取失败

**问题**：国内服务器从 Docker Hub 拉取镜像极慢或超时。

**解决方案**：使用代理镜像站逐条拉取后打标签：

```bash
docker pull docker.1ms.run/library/mysql:8.0
docker tag docker.1ms.run/library/mysql:8.0 mysql:8.0
# 其他镜像同理
```

---

## 3. apt-get update 构建卡死

**问题**：Docker 构建时 `apt-get update` 从 `deb.debian.org` 下载极慢（17 分钟+）。

**解决方案**：在 `backend/Dockerfile` 中替换为阿里云源：

```dockerfile
RUN sed -i 's/deb.debian.org/mirrors.aliyun.com/g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && ...
```

---

## 4. uv sync 安装的包无法被 python 找到

**问题**：`docker-entrypoint.sh` 中执行 `python sql/init_db.py` 报 `ModuleNotFoundError: No module named 'pymysql'`。

**原因**：`uv sync` 将包安装到 `/app/.venv/`，但系统 `python` 没有指向虚拟环境。

**解决方案**：在 `backend/Dockerfile` 中添加环境变量：

```dockerfile
ENV VIRTUAL_ENV=/app/.venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"
```

---

## 5. set -e 导致循环提前退出

**问题**：Python socket 连接 MySQL 失败返回非 0 时，`set -e` 使整个脚本退出，不会重试。

**解决方案**：去掉 `set -e`，改用 `&& break` 逻辑：

```bash
while [ $RETRY -lt $MAX_RETRIES ]; do
    python -c "..." && break
    RETRY=$((RETRY + 1))
    sleep 1
done
```

---

## 6. config.yaml 跨行值被 grep 截断

**问题**：`grep 'database_url' config.yaml` 只匹配到键名行，未取到下一行的 URL 值，导致 `DB_HOST` 和 `DB_PORT` 为空。

**错误日志**：
```
MySQL target: database_url::database_url:
```

**解决方案**：使用 `grep -A1` 取匹配行和下一行：

```bash
DB_URL=$(grep -A1 'database_url' /app/config.yaml | tail -1 | sed 's/.*"\(.*\)".*/\1/')
```

---

## 7. 前端注册请求缺少 confirmPassword 字段

**问题**：注册接口返回 400，后端 Pydantic 校验 `confirmPassword` 为 None。

**原因**：`LoginView.vue` 调用 `authStore.register()` 时未传 `confirmPassword`。

**解决方案**：补传字段：

```typescript
await authStore.register({
  username: registerForm.username,
  password: registerForm.password,
  confirmPassword: registerForm.confirmPassword,  // 补上
})
```

---

## 8. Celery 容器执行了 Backend 的 entrypoint

**问题**：`docker compose logs celery-worker` 显示 Uvicorn 日志，Celery 和 Backend 日志混在一起。

**原因**：Dockerfile 中 `ENTRYPOINT` 对所有容器生效，Celery 容器也执行了 `docker-entrypoint.sh`。

**解决方案**：在 `docker-compose.yml` 中为 celery-worker 覆盖 entrypoint：

```yaml
celery-worker:
  entrypoint: []
  command: celery -A task.celery_app worker --loglevel=info --concurrency=4 --pool=eventlet
```

---

## 9. Docker 容器中路径推算错误

**问题**：`knowledge_file.py`、`oss.py`、`checkpoints.py` 中通过 `__file__` + `dirname` 推算 backend 根目录，在 Docker 中路径多一层 `/app/` 前缀。

**原因**：Dockerfile 中 `COPY backend/ .` 将 `backend/` 内容扁平化到 `/app/`，导致 `backend/app/` 变成 `/app/app/`。

**解决方案**：改为自动向上查找包含 `config.yaml` 的目录：

```python
def _find_backend_dir():
    current = Path(__file__).resolve().parent
    for _ in range(6):
        if (current / "config.yaml").exists():
            return current
        current = current.parent
    raise RuntimeError("无法定位 backend 根目录")
```

---

## 10. 缺少 Volume 导致文件无法持久化

**问题**：`knowledge_uploads` 和 `meeting_audio` 目录未挂载 Volume，文件写入容器内部，重启丢失。

**解决方案**：在 `docker-compose.yml` 中为 backend 和 celery-worker 添加共享 Volume：

```yaml
volumes:
  - knowledge_uploads_data:/app/data/knowledge_uploads
  - meeting_audio_data:/app/data/meeting_audio
```

---

## 11. 构建镜像写入磁盘慢

**问题**：首次构建时 `exporting layers` → `unpacking` 耗时 3-5 分钟。

**原因**：阿里云免费试用 ECS 使用 ESSD Entry 云盘，IOPS 较低。

**解决方案**：正常现象，后续构建有缓存，仅变更层需要写入。升级 ESSD PL1 可提速。

---

## 12. Celery 与 backend 未共用 ChromaDB 卷，导致向量"写入了却查不到"

**问题**：知识库文件上传后，Celery 日志显示解析成功、向量已入库（如"成功往向量库中存入 127 条文档"），`knowledge_file` 表中 `state=1`（成功），但前端查看文件分块 `get_file_chunks` 接口仍返回 404。

**错误日志（celery-worker）**：
```
[知识库解析] 成功 file_id=89fae799faf644f986958f4d7e17be00, chunks=127
```

**错误日志（backend）**：
```
rag.embedding:get_by_file_id_and_knowledge_id:155 - 已从集合 collection_kb_xxx 查询文件片段: 89fae799...
GET /api/v1/knowledge/get_file_chunks?file_id=...&knowledge_id=... 404 Not Found
```

**原因**：backend 与 celery-worker **没有共用同一个 ChromaDB 数据卷**。

代码中向量库持久化路径写死在 `rag/embedding.py`：
```python
_DEFAULT_PERSIST_DIR = Path(__file__).resolve().parent.parent / "chroma_db"
```
在容器内即 `/app/chroma_db`。而 `docker-compose.yml` 中只有 backend 挂了 `chroma_data:/app/chroma_db`，celery-worker 没有挂载，于是：
- Celery 把向量写入**自己容器独立的匿名 `/app/chroma_db`**（隔离目录）
- backend 查询时读的是**共享卷 `chroma_data`**（空的）

两个"同名"目录其实是不同位置，互相看不见，所以向量写进去了但查询不到。

**解决方案**：在 `docker-compose.yml` 的 `celery-worker` 服务中补上 `chroma_data` 卷挂载，与 backend 保持一致：

```yaml
celery-worker:
  volumes:
    - ./backend/config.yaml:/app/config.yaml:ro
    - chroma_data:/app/chroma_db        # ← 关键，与 backend 共用同一份向量库
    - uploads_data:/app/uploads
    - knowledge_uploads_data:/app/data/knowledge_uploads
    - meeting_audio_data:/app/data/meeting_audio
```

**验证**：修改卷挂载必须 `--force-recreate`（`restart` 不会重新挂载卷）：
```bash
# 确认两个容器挂载的是同一个卷
docker inspect meetily-celery | grep chroma
docker inspect meetily-backend | grep chroma
# 两者都应显示 "chroma_data:/app/chroma_db"（即 meetily-chroma-data）

# 重建容器使挂载生效
docker compose up -d --force-recreate celery-worker
```

**修复后注意**：之前 Celery 写入的数据在旧容器的匿名目录里，重建容器后已丢失，需**重新上传并解析一次文件**，才能让 `get_file_chunks` 正常返回分块。

---

## 13. 容器日志时间相差 8 小时（时区问题）

**问题**：北京时间已是晚上 22:20，但服务器 / Docker 容器日志显示时间却是 14:20，所有时间戳统一慢 8 小时。

**原因**：Docker 容器默认使用 **UTC 时区**，而北京时间是 **UTC+8**，两者正好相差 8 小时。项目的 Dockerfile 与 docker-compose.yml 中原本未设置任何时区，因此所有容器（backend / celery-worker / nginx / mysql / redis）都按 UTC 运行。

**错误日志示例**（`docker compose logs -f backend`）：
```
2026-08-08 14:20:31,123 - INFO - Application startup complete.
# 实际北京时间应为 22:20:31
```

**验证当前容器时区**：
```bash
# 宿主机时间（应为北京时间）
date

# 容器内时间（修复前显示 UTC，比北京慢 8 小时）
docker compose exec backend date
docker compose exec nginx date
docker compose exec mysql date
```

**解决方案**：在 Dockerfile 中安装 `tzdata` 并设置 `TZ` 环境变量，同时在 docker-compose.yml 中为所有服务注入 `TZ=Asia/Shanghai`。

**① `backend/Dockerfile`：安装 tzdata 并设置系统时区**

> 注意：后端镜像基于 `python:3.11-slim`（Debian），默认**不带**时区数据文件，只设 `TZ` 环境变量不生效，必须先安装 `tzdata`。

```dockerfile
# 在 apt-get install 中添加 tzdata，并软链系统时区
RUN sed -i 's/deb.debian.org/mirrors.aliyun.com/g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libmagic1 \
    ffmpeg \
    tzdata \
    && ln -snf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime \
    && echo "Asia/Shanghai" > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# 设置容器环境变量时区
ENV TZ=Asia/Shanghai
```

**② `docker-compose.yml`：为所有服务注入 `TZ=Asia/Shanghai`**

```yaml
# 以 backend 为例（nginx / celery-worker / mysql / redis 同理）
backend:
  environment:
    - TZ=Asia/Shanghai
    - CORS_ORIGINS=${CORS_ORIGINS:-}

# mysql / redis 使用 map 写法
mysql:
  environment:
    TZ: Asia/Shanghai
```

**生效步骤**（需重新构建 + 强制重建容器）：

```bash
# 宿主机时区也确认设为北京时间
sudo timedatectl set-timezone Asia/Shanghai

# backend 的 Dockerfile 变了，需重新构建镜像；
# 其余服务的 TZ 环境变量变化需 --force-recreate 重建容器
cd /home/meetily/meetily
docker compose up -d --build --force-recreate
```

**验证**：
```bash
docker compose exec backend date
# 输出应显示北京时间（如 2026-08-08 22:20:31 CST）
docker compose logs --tail=10 backend
# 新产生的日志时间戳恢复正常
```

**注意事项**：
- 修复只影响**之后新产生**的日志 / 数据库时间戳；历史记录仍是 UTC 时间，属正常现象。
- 时区修改建议通过 git 提交（`backend/Dockerfile` + `docker-compose.yml`），避免服务器上手改的 compose 文件被后续 `git pull` 覆盖。

---

## 14. MeetingRoom 三人会议缺少音频、转录延迟与音文不同步

### 14.1 故障现象

分支 `fix/realtime-meeting` 部署到服务器后，三个用户按 A、B、C 的顺序进入 `MeetingRoom`：

- A 是会议创建者，最先进入。
- B 第二个进入。
- C 最后进入。

两人会议时 A、B 可以正常互相听见。第三人 C 加入后，出现稳定的非对称音频矩阵：

| 收听者 | 可以听到 | 无法听到 |
| --- | --- | --- |
| A | B | C |
| B | A、C | 无 |
| C | B | A |

同时还出现以下伴随问题：

1. 用户刚进入会议后的约 5 秒内听不到远端音频，实时转录也不能及时开始。
2. 低概率出现“其他人能听见该用户讲话，但没有任何实时文本”的情况。
3. 文本有时比声音提前约 2 秒甚至更久渲染。
4. WebSocket 短暂断线后，WebRTC 音频可能仍然存在，但文本转录永久停止。

所有浏览器均已允许麦克风权限，并已在 `chrome://flags` 配置不安全来源白名单，因此本问题不是浏览器麦克风授权失败。

### 14.2 相关入口

- 前端页面：`frontend/src/views/MeetingRoomView.vue`
- WebRTC：`frontend/src/composables/useWebRTC.ts`
- 会议 WebSocket：`frontend/src/composables/useMeetingWebSocket.ts`
- 创建会议：`POST /api/v1/meeting/create`
- 加入会议：`POST /api/v1/meeting/{meeting_id}/join`
- ICE 配置：`GET /api/v1/meeting/ice-servers?meeting_id=...`
- 实时会议：`WS /api/v1/meeting/ws/realtime`
- 后端入口：`backend/app/api/v1/meeting.py`
- 房间状态：`backend/services/meeting_service.py`
- ASR 回调：`backend/services/meeting_callback.py`

### 14.3 音频和文本实际走的是两条独立链路

```mermaid
flowchart LR
    A[浏览器麦克风] --> B[MediaStream]
    B --> C[WebRTC PeerConnection]
    C --> D[其他参会者扬声器]

    B --> E[16 kHz PCM]
    E --> F[会议 WebSocket]
    F --> G[后端 ASR 缓冲与重连层]
    G --> H[DashScope 实时 ASR]
    H --> I[转录 WebSocket 广播]
    I --> J[MeetingRoom 文本区域]
```

这意味着“声音正常”和“文本正常”不是同一个健康状态：

- WebRTC 正常、会议 WebSocket 或 ASR 失败时，会出现有声音但无文本。
- ASR 链路正常、WebRTC 某条 NAT 路径失败时，会出现文本先到但声音延迟或完全缺失。
- B 能同时听见 A、C，并不表示 B 在转发 A 与 C 的声音。会议使用浏览器 Full Mesh，A-B、A-C、B-C 是三条相互独立的连接。

### 14.4 根因一：生产环境只有 STUN，没有 TURN

修复前 `useWebRTC.ts` 只配置了 Google STUN。STUN 只能帮助浏览器发现公网候选地址，不能保证所有 NAT、防火墙和运营商网络之间都能建立直连。

本次故障中：

- A-B 直连成功。
- B-C 直连成功。
- A-C 需要 TURN relay，但服务器没有 TURN，因此连接失败。

这恰好产生以下矩阵：

```json
{
  "A": ["B"],
  "B": ["A", "C"],
  "C": ["B"]
}
```

确定性回归测试在没有 relay 时复现了该矩阵；注入 TURN 后恢复为：

```json
{
  "A": ["B", "C"],
  "B": ["A", "C"],
  "C": ["A", "B"]
}
```

#### 解决方法

1. 后端新增受认证的 ICE 配置接口，只允许 `ACTIVE` 会议中的成员获取临时 TURN 凭据。
2. 后端使用 coturn REST 认证格式生成临时用户名和 HMAC-SHA1/Base64 credential，共享密钥永不返回浏览器。
3. 前端加入会议后获取动态 `iceServers`，传给每一个 `RTCPeerConnection`。
4. 生产构建要求配置中必须包含 `turn:` 或 `turns:`；获取失败时有限重试，之后阻止入会，不能静默降级为仅 STUN。
5. Compose 新增 coturn 服务，并隔离到独立 `turn-net`，避免 TURN 用户访问 backend、MySQL、Redis 所在网络。

关键实现：

- `backend/utils/webrtc_ice.py`
- `backend/app/api/v1/meeting.py`
- `frontend/src/api/modules/meeting.ts`
- `frontend/src/utils/meetingRealtime.ts`
- `frontend/src/composables/useWebRTC.ts`
- `docker-compose.yml`

### 14.5 根因二：同步 ASR 初始化阻塞了入会和 WebRTC 信令

修复前，后端进入 `_meeting_websocket_loop` 后按以下顺序执行：

1. 创建 DashScope conversation。
2. 同步执行 `conversation.connect()`。
3. 同步执行 `conversation.update_session()`。
4. ASR 准备完成后才调用 `meeting_manager.add_participant()`。
5. 最后才发送参与者列表并允许 WebRTC Offer/Answer/ICE 流转。

DashScope 初始化需要约 5 秒时，整个 asyncio 事件循环中的当前会议处理任务一直被同步 SDK 阻塞。前端只有收到 `participants_list` 后才开始建立 P2P，所以远端音频和转录都会一起延迟。

#### 解决方法

后端顺序调整为：

1. 立即注册参会者。
2. 立即发送 `participants_list` 并广播加入事件。
3. 让 WebRTC 信令先开始。
4. 在独立 daemon worker 中启动 ASR provider。
5. ASR 未连接期间，把 PCM 放入有界 FIFO。

新增的 `ResilientRealtimeASRSession` 保证：

- `start()`、`connect()` 不等待第三方 provider。
- `append_audio()` 只入队，不在 WebSocket 事件循环内调用同步 SDK。
- 启动和重连期间按 FIFO 保留音频。
- 队列满时丢弃最旧音频，优先保持实时性，避免故障恢复后播放和转录大量过期内容。
- provider connect、update、append 异常不会向外传播并杀死会议 WebSocket。
- 重连延迟指数增长并封顶，会议存活期间持续尝试恢复。

关键实现：`backend/services/resilient_realtime_asr.py`。

### 14.6 根因三：ASR 异常会杀死共享 WebSocket，前端也不会重连

修复前，PCM、实时转录和 WebRTC 信令共用 `/ws/realtime`。`conversation.append_audio()` 位于最外层 WebSocket `try` 中，因此一次 provider 异常会直接结束整个 WebSocket。

已有的 WebRTC PeerConnection 不依赖会议 WebSocket 持续传输媒体，所以连接断开后仍可能继续传声。前端又没有重连机制，最终表现为：

```text
WebRTC 音频：正常
会议 WebSocket：已断开
实时转录：永久停止
```

#### 解决方法

- 所有 provider 调用移入 ASR worker，provider 错误只改变 ASR 状态，不再关闭会议 WebSocket。
- 前端会议 WebSocket 加入 1、2、4、8、10 秒封顶的持续退避重连。
- 每次实际重连都重新读取最新 access token，避免把首次连接时的旧 token 固化在 URL 中。
- 重连期间只缓存最近 8 个 PCM chunk，约 2 秒；队列满时丢弃最旧 chunk。
- SDP 和 ICE 不排队，因为旧 ICE generation 的信令在新连接中已经失效。
- `4400`、`4401`、`4403`、`4404` 和正常 `1000` 被视为终态，页面会停止麦克风、释放 WebRTC 并明确导航，避免后台继续采集。

关键实现：`frontend/src/composables/useMeetingWebSocket.ts`。

### 14.7 根因四：WebRTC 状态机缺少恢复路径

原实现还有多处会造成单条 Mesh 边永久断开的状态机缺口：

- ICE 可能早于 Offer 或 PeerConnection 到达，原逻辑会直接丢弃。
- `iceConnectionState` 和 `connectionState` 可能针对同一故障重复触发，导致重复重建。
- Offer、Answer 或信令发送失败后只是清理 PC，没有安排下一次协商。
- 只有较高 ID 的 responder 发现故障时，它会一直等待较低 ID 一方重新发 Offer。
- 网络切换时连接可能长期停留在 `disconnected`，不一定进入 `failed`。
- `audio.play()` 被 Chrome 自动播放策略拒绝后只记录日志，没有用户交互后的重试。

#### 解决方法

- 在 PeerConnection 尚未创建或 remote description 尚未设置时缓存早到 ICE。
- 每个 peer 同一时间只允许一个 rebuild timer。
- Offer、Answer、信令发送失败均进入恢复流程。
- 任何一方检测到连接失败都可以主动创建新 Offer，不再依赖固定 initiator。
- `disconnected` 先等待 5 秒，恢复则取消；超时后主动重建。
- 重建采用 1、2、4、8、10 秒封顶退避，连接成功后清零。
- 自动播放失败后，在 pointer、keyboard 和页面重新可见时重试，并在成功或销毁时移除监听器。

### 14.8 根因五：重连期间存在旧连接清理和提前结会竞态

增加 WebSocket 自动重连后，又暴露出以下服务端竞态：

1. 同一个用户的新 WebSocket 已替换旧连接，但旧连接的 `finally` 仍可能按 `user_id` 删除新连接。
2. 重连时用 `wb` 重新打开 PCM 文件会截断此前录音。
3. 旧 socket 仍可能发送 Offer/ICE，或旧 ASR provider 回调迟到并污染新会话。
4. 最后一人瞬时断线会立即触发 `auto_end_meeting`。前端一秒后重连时，旧房间可能正在合并或上传录音，导致录音截断、僵尸房间或数据库状态冲突。
5. 重连后的 `participants_list` 原来只做 merge，不删除断线期间已经离开的用户，会留下幽灵参会者和失效 PC。

#### 解决方法

- `remove_participant`、录音写入、信令路由和 ASR callback 都携带 WebSocket identity；只有当前连接能操作。
- 重连以 `ab` 模式追加原 PCM，并保留原始 `join_offset_seconds`。
- 房间增加 `generation` 和 `ending` claim，旧延迟任务不能结束新一代房间。
- 最后一人离开后等待 12 秒；期间重连会取消自动结束任务。
- 真正结束前先把数据库状态移出 `ACTIVE`，防止合并/上传窗口重新创建房间。
- `participants_list` 和 HTTP 轮询结果都作为权威快照，删除缺席用户、清理 speaking 状态并关闭旧 PC。
- PCM 帧必须是偶数字节的 16-bit 数据且不超过 64 KiB，非法帧不会进入录音或 ASR 队列。

### 14.9 TURN 生产配置

在服务器**实际被 Docker Compose 加载的 `.env`** 中填写以下配置。不要把真实 secret 提交到 Git：

```env
# 使用 openssl rand -hex 32 生成
COTURN_SHARED_SECRET=<随机生成的共享密钥>

# TURN 公网域名和服务器公网 IPv4
COTURN_REALM=turn.meetilyai.cn
COTURN_EXTERNAL_IP=<服务器公网 IPv4>

WEBRTC_STUN_URLS=stun:turn.meetilyai.cn:3478
WEBRTC_TURN_URLS=turn:turn.meetilyai.cn:3478?transport=udp,turn:turn.meetilyai.cn:3478?transport=tcp

# 生产环境没有 TURN 时拒绝入会
WEBRTC_REQUIRE_TURN=true

# 当前实现最长签发 24 小时凭据
COTURN_CREDENTIAL_TTL_SECONDS=86400

# 1024 个 relay UDP 端口
COTURN_MIN_PORT=49152
COTURN_MAX_PORT=50175
```

生成 secret：

```bash
openssl rand -hex 32
```

DNS 和防火墙要求：

- `turn.meetilyai.cn` 的 A 记录必须直接指向 TURN 服务器公网 IP。
- 如果使用带代理能力的 DNS/CDN，TURN 子域必须使用 DNS-only/直连模式。
- 云安全组和宿主机防火墙必须同时开放：
  - `3478/tcp`
  - `3478/udp`
  - `49152-50175/udp`
- 如果服务器位于额外 NAT 后面，relay 端口必须保持相同端口的 1:1 映射。
- 只能使用 `docker compose`；当前 environment-backed Docker secret 不适用于 `docker stack deploy`。

coturn 加固项：

- backend 和 coturn 从同一个 Docker secret 文件读取共享密钥。
- 共享密钥不会出现在浏览器响应中。
- coturn 使用独立 `turn-net`，不与 MySQL、Redis 共网。
- 拒绝 RFC1918、链路本地、Docker/VPC 私网、云 metadata 和服务器自身公网 IP 作为 relay peer。
- `user-quota=32`，`total-quota=900`，单 session 使用 `max-bps` 限速。
- relay 端口池为 1024 个，配额低于端口数并留有余量。

### 14.10 部署步骤

```bash
# 1. 确认实际 .env 已填写真实 TURN 配置和其他生产凭据
docker compose config --quiet

# 2. 重建前端、backend 和 coturn
docker compose up -d --build --force-recreate backend nginx coturn

# 3. 检查服务状态和日志
docker compose ps
docker compose logs --tail=100 backend coturn
```

coturn 容器必须是 `healthy`，后端日志中不应出现：

```text
WebRTC ICE 配置无效
WebRTC 中继服务配置不可用
COTURN_SHARED_SECRET must not be empty
```

注意：当前 healthcheck 只验证 `turnserver` 进程存在，不能证明公网 relay 真正可用；仍必须执行真实 allocation 测试。

### 14.11 浏览器排查方法

在三个 Chrome 中打开：

```text
chrome://webrtc-internals
```

找到对应 PeerConnection，重点检查：

- `iceConnectionState` / `connectionState` 最终是否为 `connected` 或 `completed`。
- A-C 的 selected candidate pair 是否存在。
- 严格 NAT 场景中 candidate type 是否出现 `relay`。
- 是否持续出现 `failed`、`disconnected`、`addIceCandidate` 或 SDP 错误。
- `bytesSent`、`bytesReceived` 是否持续增长。

如果只有 A-C 不通：

1. 检查 A、C 是否拿到了包含 `turn:` 的 `iceServers`。
2. 检查临时 TURN username 和 credential 是否存在，但不要记录共享 secret。
3. 检查 coturn 日志是否出现 allocation、鉴权失败、端口耗尽或 denied peer。
4. 检查服务器 UDP relay 端口是否被云安全组或系统防火墙拦截。
5. 使用 WebRTC Trickle ICE 工具做一次强制 relay 测试，不能只验证 STUN candidate。

### 14.12 回归测试

前端：

```bash
cd frontend
npm run test:realtime-meeting
npm run type-check
npm run build
```

`test:realtime-meeting` 覆盖：

- 三人完整音频 Mesh。
- TURN 必需策略。
- ICE 早到缓存。
- Offer/Answer/信令失败恢复。
- responder 单侧恢复。
- `disconnected` 延迟恢复。
- WebSocket 重连与最新 token。
- PCM 有界队列和终态关闭。
- 权威参与者快照和生命周期清理。

后端：

```bash
cd backend
./.venv/bin/python -m unittest \
  test.test_realtime_meeting_repro \
  test.test_meeting_manager_reconnect \
  test.test_resilient_realtime_asr -v

./.venv/bin/python -m unittest discover \
  -s tests -p 'test_webrtc_ice.py' -v
```

Windows PowerShell 使用：

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest test.test_realtime_meeting_repro test.test_meeting_manager_reconnect test.test_resilient_realtime_asr -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_webrtc_ice.py' -v
```

代码修复完成时的基线结果：

- 前端 4 组实时会议测试通过。
- 三人矩阵为 `A↔B`、`A↔C`、`B↔C` 全部连通。
- 前端 type-check 通过。
- 前端生产构建通过。
- 后端会议、重连、ASR 共 16 项测试通过。
- TURN 凭据 5 项测试通过。
- Python `py_compile`、Compose 配置解析、`git diff --check` 通过。

### 14.13 部署后验收清单

建议至少使用三台设备，并让它们处于不同网络，例如家庭宽带、手机热点、公司网络：

- [ ] A、B 两人时双向音频正常。
- [ ] C 加入后 A-C、A-B、B-C 均可双向听见。
- [ ] 新人入会后不再固定等待约 5 秒才能接收音频。
- [ ] 三人连续轮流发言，所有浏览器均收到对应文本。
- [ ] 人为重启 backend 或短暂断网后，页面显示“重连中”并自动恢复。
- [ ] 重连期间没有录音文件被截断。
- [ ] 断线期间离开的用户不会成为幽灵参会者。
- [ ] 最后一人短暂断网并在 12 秒内恢复时，会议不会被提前结束。
- [ ] `chrome://webrtc-internals` 中需要 relay 的连接实际选择了 relay candidate。
- [ ] coturn 没有 allocation failure、端口耗尽或鉴权失败日志。
- [ ] 声音和文本不再出现由 P2P 链路失败引起的秒级异常错位。

### 14.14 已知边界

- 当前 TURN 凭据最长为 24 小时。会议超过 24 小时后再发生 ICE restart，需增加凭据刷新和 `setConfiguration`/重新协商机制。
- 当前只启用了 `turn:` 的 3478 UDP/TCP，没有配置 `turns:`。仅允许 TLS/443 的严格企业网络仍可能无法使用 relay，需要额外配置证书和 TURNS/443。
- Python 无法安全强杀永久卡死在第三方 SDK 原生调用中的线程。当前 worker 是 daemon，正常 provider 异常、断线和超时路径都可恢复，但 SDK 永不返回仍需依靠进程级监控和重启兜底。
- 文本与声音属于两条独立实时链路，修复消除了 relay 缺失造成的秒级异常错位，但没有提供媒体时间戳级的严格同步。如果产品要求逐字与音频精确对齐，需要额外设计统一时间轴和客户端延迟缓冲。

---

> 本文档随项目部署过程持续更新。遇到新问题时，请补充到此文档中。
