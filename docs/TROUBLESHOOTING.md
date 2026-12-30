# Meetily 部署踩坑记录

本文档记录了项目实际部署过程中遇到的各类问题和解决方案，供后续排查参考。

> **当前生产配置**：正式域名 `meeting.meetilyai.cn`（旧根域/www 已弃用），数据库 `meetily_db`，Celery 使用 `--pool=threads --concurrency=2`。本文中的历史命令示例（如 eventlet 池、旧域名场景）保留原始排障记录，不代表当前配置；`turn.meetilyai.cn` 仍为合法 TURN 域名。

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
- [15. MeetingRoom TURN 生产部署与跨网络无声排障](#15-meetingroom-turn-生产部署与跨网络无声排障)
- [16. MeetingRoom 结束会议后合并音频发言顺序错乱](#16-meetingroom-结束会议后合并音频发言顺序错乱)
- [17. MeetingRoom 会议时间不共享、加入或重进后实时转录为空](#17-meetingroom-会议时间不共享加入或重进后实时转录为空)
- [18. MeetingRoom 长会议实时转录的增量恢复、Redis 分页与虚拟列表优化](#18-meetingroom-长会议实时转录的增量恢复redis-分页与虚拟列表优化)
- [19. Meeting 工作流执行缓慢与分析链路优化](#19-meeting-工作流执行缓慢与分析链路优化)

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

#### 给初次接触 WebRTC 的读者：先区分“声音”和“文字”

会议中的声音和文字虽然都来自麦克风，但进入 `MediaStream` 后走的是两套相互独立的系统：

- **声音链路**：浏览器通过 WebRTC 把音频直接发送给其他参会者；直连不成功时，需要 TURN 服务器中转。
- **文字链路**：浏览器把音频转换成 16 kHz PCM，通过会议 WebSocket 发给后端，再由 ASR（Automatic Speech Recognition，自动语音识别）生成文字并广播给前端。

因此，“能听见声音”不能证明 WebSocket 和 ASR 正常，“能看见文字”也不能证明两台浏览器之间的 WebRTC 音频连接正常。例如 WebSocket 断开后，已经建立的 WebRTC 音频仍可能继续工作，于是表现为“有声音、没有文字”。

三人会议使用 **Full Mesh（全网状连接）**，不是把所有声音先发给 B，再由 B 转发。三个人会分别建立三条独立连接：

```text
A-B：一条连接
A-C：一条连接
B-C：一条连接
```

所以 A-B 和 B-C 正常，并不能证明 A-C 也正常；任意一条连接都可能单独失败。

### 14.4 根因一：生产环境只有 STUN，没有 TURN

修复前 `useWebRTC.ts` 只配置了 Google STUN。STUN 只能帮助浏览器发现公网候选地址，不能保证所有 NAT、防火墙和运营商网络之间都能建立直连。

#### STUN、TURN、NAT 和 ICE 分别是什么

普通电脑和手机通常没有独占的公网 IP。设备在家用、公司或校园网络中可能使用 `192.168.x.x`、`10.x.x.x` 等局域网地址，路由器或运营商再把局域网地址和端口转换成对外可见的公网地址和端口。这个转换过程称为 **NAT（Network Address Translation，网络地址转换）**。

例如：

```text
浏览器在局域网中的地址：192.168.1.15:5000
经过路由器 NAT 后的地址：203.0.113.8:52001
```

浏览器通常只知道前一个地址，不知道互联网中的其他设备看到的后一个地址。

**STUN（Session Traversal Utilities for NAT）** 是公网地址查询服务。浏览器向 STUN 服务器发送请求，STUN 根据请求的来源告诉浏览器：“你在互联网上看起来是 `203.0.113.8:52001`。”浏览器随后把这个地址告诉另一位参会者，双方尝试直连。STUN 通常只帮助发现地址，**不负责转发会议音频**。

**TURN（Traversal Using Relays around NAT）** 是直连失败时的中转服务。两端无法直接通信时，双方都连接 TURN，由 TURN 代为转发音频：

```text
A 浏览器 -> TURN 服务器 -> C 浏览器
C 浏览器 -> TURN 服务器 -> A 浏览器
```

可以把 STUN 理解成“地址查询处”，把 TURN 理解成“中转站”：STUN 告诉双方可以尝试联系的地址，TURN 则在双方无法直连时真正搬运数据。TURN 更可靠，但服务器需要承担音频流量和带宽成本。

**ICE（Interactive Connectivity Establishment）** 是 WebRTC 自动寻找可用网络路径的机制。浏览器会收集多种 **ICE Candidate（ICE 候选地址）**，测试不同候选地址的组合，并选择一条真正可用的路径：

| Candidate 类型 | 来源 | 含义 |
| --- | --- | --- |
| `host` | 浏览器本机 | 局域网地址，例如 `192.168.1.15` |
| `srflx` | STUN | NAT 映射后的公网地址 |
| `relay` | TURN | TURN 分配的中转地址 |

测试成功后实际使用的两端地址组合称为 **selected candidate pair**。正常情况下，ICE 会优先选择延迟更低且不消耗 TURN 带宽的直连路径；直连不可用时再选择 `relay` 路径。

#### “STUN 只能发现地址，不能保证直连”是什么意思

“知道公网地址”和“能够从外部连接该地址”是两件不同的事。即使 STUN 正确返回了公网 IP 和端口，连接仍可能被以下因素阻止：

- 某些严格 NAT 只允许特定的远端地址返回数据。
- 公司、校园或宿主机防火墙可能拦截陌生的 UDP 连接。
- 运营商可能使用 CGNAT，让大量用户共享公网 IP，并限制入站连接。
- 两端经过不同运营商和多层 NAT 时，双方的公网候选地址可能都无法从对方网络访问。

因此，修复前只配置 Google STUN 的实际含义是：浏览器可以查询公网候选地址并尝试直连，但没有直连失败后的中转路线。如果所有 `host` 和 `srflx` 路径都失败，又不存在 `relay` 候选地址，这一对参会者就无法传输音频。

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

以上五步可以按下面的实际流程理解：

1. **确认请求者有权使用 TURN。** 用户加入会议后，前端请求 `GET /api/v1/meeting/ice-servers?meeting_id=...`。后端检查用户已经登录、会议仍为 `ACTIVE`、用户确实属于该会议，避免陌生人盗用 TURN 带宽。
2. **签发会过期的 TURN 通行证。** coturn 是本项目部署的 TURN 服务端软件。后端和 coturn 持有同一个 `COTURN_SHARED_SECRET`，后端用它按照 coturn REST 认证规则生成临时用户名和 credential。HMAC-SHA1 是生成认证值的算法，Base64 是把结果编码成可传输文本的方式。浏览器只得到临时通行证，不会得到共享密钥；即使临时凭据泄漏，过期后也不能继续使用。
3. **让每一条 WebRTC 连接都拥有直连和中转配置。** 前端把后端返回的 `iceServers` 交给每个 `RTCPeerConnection`。三人 Full Mesh 中，A-B、A-C、B-C 三条连接都必须获得该配置。浏览器先尝试直连，直连失败后才能自动选择 TURN 的 `relay` 候选地址。
4. **生产环境缺少 TURN 时明确拒绝入会。** 如果获取配置失败，前端只进行有限次数的重试；仍然失败就展示错误并阻止入会。不能悄悄退回“仅 STUN”，否则用户看起来成功进入会议，实际上某些参会者之间可能永远没有声音。
5. **把 coturn 作为独立服务部署并限制其网络权限。** TURN 面向公网并接收用户流量，因此放入独立的 `turn-net`，不让 TURN 用户直接接触 backend、MySQL 和 Redis 所在的内部网络，降低安全风险。

后端返回给合法参会者的数据可概念化为：

```json
{
  "iceServers": [
    {
      "urls": ["stun:turn.example.com:3478"]
    },
    {
      "urls": [
        "turn:turn.example.com:3478?transport=udp",
        "turn:turn.example.com:3478?transport=tcp"
      ],
      "username": "有有效期的临时用户名",
      "credential": "有有效期的临时认证值"
    }
  ]
}
```

注意：TURN 不是 WebRTC 信令服务器。Offer、Answer 和 ICE Candidate 等协商消息仍通过会议 WebSocket 交换；TURN 只在 ICE 选择 `relay` 路径后中转实际媒体数据。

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
- 重连继续复用同一 PCM 文件，但不能再以 `ab` 模式盲目追加。音频帧必须携带采集会话 ID 和样本位置，服务端按目标位置写入，并为静音、丢帧和重连空档保留零值采样；详见第 16 章。
- 房间增加 `generation` 和 `ending` claim，旧延迟任务不能结束新一代房间。
- 最后一人离开后等待 12 秒；期间重连会取消自动结束任务。
- 真正结束前先把数据库状态移出 `ACTIVE`，防止合并/上传窗口重新创建房间。
- `participants_list` 和 HTTP 轮询结果都作为权威快照，删除缺席用户、清理 speaking 状态并关闭旧 PC。
- PCM 帧必须是偶数字节的 16-bit 数据且不超过 64 KiB，非法帧不会进入录音或 ASR 队列。

---

## 15. MeetingRoom TURN 生产部署与跨网络无声排障

第 14 章记录 MeetingRoom 音频、转录和连接状态机的代码层根因与修复。本章只讨论 TURN 的生产部署，以及“同一 Wi-Fi 有声音、跨网络无声音”这一类网络故障。

### 15.1 问题描述

#### 15.1.1 实际使用场景

会议由连接 Wi-Fi 的电脑 A 创建，然后分别用不同设备和网络加入：

| 测试场景 | 设备所在网络 | 实时转录 | 双向声音 |
| --- | --- | --- | --- |
| 场景一 | 电脑 A 和电脑 B 连接同一个 Wi-Fi | 正常 | 正常 |
| 场景二 | 电脑 A 连接 Wi-Fi，手机使用移动数据/数据漫游 | 正常 | 无声 |
| 场景三 | 电脑 A 连接 Wi-Fi，电脑 B 连接手机热点 | 正常 | 无声 |

这里的“无声”不是偶尔卡顿，也不是扬声器音量小，而是跨网络的两端都无法听见对方；与此同时，双方说话产生的实时文字仍能正常出现在会议页面中。

期望结果是：不论参会者连接同一个 Wi-Fi、不同 Wi-Fi、手机热点还是移动网络，只要浏览器已经获得麦克风权限，所有参会者都应当能够双向听见声音，并且实时转录正常。

#### 15.1.2 为什么“转录正常”仍然可能完全没有声音

MeetingRoom 会把同一份麦克风数据送入两条互相独立的链路：

```text
麦克风
├─ PCM → WebSocket → backend → ASR → 实时文字
└─ WebRTC 音轨 → ICE 选择网络路径 → 对方浏览器 → 扬声器
```

因此，“实时转录正常”只能证明以下部分正常：

- 浏览器已经采集到麦克风数据；
- 页面到 backend 的会议 WebSocket 可用；
- backend 能收到 PCM，并且 ASR 服务可以生成文字。

它不能证明浏览器之间的 WebRTC 音频已经连通。浏览器可能持续向 backend 上传 PCM，所以文字不断出现；但浏览器之间没有找到可用的 ICE Candidate pair，所以对方始终收不到音轨。

#### 15.1.3 为什么同一个 Wi-Fi 正常会掩盖问题

同一个 Wi-Fi 下，两台设备通常可以直接使用 `host` Candidate，也就是局域网地址之间直接通信。切换到手机热点或移动网络后，双方位于不同 NAT、不同防火墙甚至不同运营商网络中，局域网地址互相不可达，此时只能：

1. 通过 STUN 获得公网映射地址并尝试 NAT 打洞；或
2. 直连失败后，通过 TURN 服务器中转音频。

所以“同一 Wi-Fi 有声音”只能说明 WebRTC 代码和本地音轨具备基本工作能力，不能说明公网会议已经可用。这个问题真正的验收场景必须是跨网络测试。

#### 15.1.4 故障时的直接证据

会议对应的 `chrome://webrtc-internals` 页面显示：

```text
Signaling state: new -> have-local-offer -> stable
ICE connection state: new -> checking
Connection state: new -> connecting
ICE Candidate pair: <空>
```

这组状态的含义是：

- `stable`：Offer/Answer 信令交换已经完成，会议 WebSocket 不是主要故障点；
- ICE 长期停在 `checking`：浏览器一直在尝试候选网络路径，但没有成功；
- Candidate pair 为空：没有选出可承载音频的本地地址与远端地址组合；
- `connecting` 没有进入 `connected`：WebRTC 连接尚未真正建立。

浏览器同时出现 TURN 701：

```json
{
  "url": "turn:<TURN 公网地址>:3478?transport=tcp",
  "error_text": "Failed to establish connection",
  "error_code": 701
}
```

服务器端则先后出现了两类关键日志：

```text
cat: can't open '/run/secrets/coturn_shared_secret': Permission denied
meetily-coturn exited with code 1 (restarting)
```

以及 coturn 能启动之后的：

```text
A peer IP <真实公网 IPv4> denied in the range: ::-::1
```

这些证据共同说明：浏览器配置中虽然出现了 TURN 地址，但 TURN 服务先是因为无法读取共享密钥而不断重启；权限修复后，又错误拒绝了真实公网 IPv4 Peer。因此浏览器始终拿不到可用的 `relay` 路径。

### 15.2 最终结论和完整根因链

本次问题不是麦克风、扬声器或 ASR 故障，核心问题是**跨网络时没有可用的 WebRTC 媒体路径**。故障经历了三个阶段：

1. **最初只有 STUN，没有可靠的 TURN 中继。** 同一局域网能够直连，但面对移动网络、热点、对称 NAT 或严格防火墙时，STUN 打洞不保证成功。
2. **加入 TURN 配置后，coturn 实际没有运行。** coturn 以 `nobody:nogroup` 启动，而 Docker secret 是 `root:root 0600`；启动脚本无法读取共享密钥，容器反复退出。浏览器拿到 TURN URL 不等于 TURN 服务可用。
3. **coturn 启动后，错误的 IPv6 拒绝范围继续阻断公网连接。** `denied-peer-ip=::-::1` 在本次 Coturn 4.15.0 环境中误匹配了真实公网 IPv4 Peer，导致 allocation 已建立但无法向对端转发媒体。

最终解决方案由四部分组成：

1. 配置 STUN 和 TURN，并同时提供 UDP、TCP 两种 TURN 入口；
2. 使用本地文件型 Compose secret，让 root 启动脚本读取密钥，再让 `turnserver` 降权到 `nobody:nogroup`；
3. 删除会误伤公网 IPv4 的 `denied-peer-ip=::-::1`，保留其他私网和特殊地址保护；
4. 开放 TURN 监听端口和完整 relay UDP 端口范围，并使用跨网络设备验证 `relay` Candidate、RTP 字节和双向音频。

### 15.3 最终可用的 TURN 生产配置

在服务器**实际被 Docker Compose 加载的 `.env`** 中填写以下公开配置。共享密钥不要提交到 Git，也不要依赖 environment-backed Compose secret；本次生产事故证明部分 Compose 运行时会把它挂成 `root:root 0600`，同时忽略 `uid`、`gid` 和 `mode`：

```env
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

在服务器项目目录创建仅 root 可读、且不会提交到 Git 的共享密钥文件：

```bash
install -d -m 700 .secrets
openssl rand -hex 32 > .secrets/coturn_shared_secret
chmod 600 .secrets/coturn_shared_secret
```

`.gitignore` 必须包含：

```gitignore
.secrets/
```

Compose 顶层 secret 使用文件作为唯一来源：

```yaml
secrets:
  coturn_shared_secret:
    file: ./.secrets/coturn_shared_secret
```

backend 和 coturn 都使用短语法挂载同一个文件：

```yaml
secrets:
  - coturn_shared_secret
```

backend 继续通过 `COTURN_SHARED_SECRET_FILE=/run/secrets/coturn_shared_secret` 读取；coturn 启动 shell 先读取该文件并生成 `/tmp/turnserver.conf`。共享密钥只存在于服务器文件、backend 内存和 coturn 临时配置中，永不返回浏览器。

配置项的通俗含义如下：

| 配置项 | 作用 |
| --- | --- |
| `.secrets/coturn_shared_secret` | 后端和 coturn 共同持有的总密钥文件，只能保存在服务器端 |
| `COTURN_REALM` | TURN 服务用于认证的域标识，通常使用 TURN 域名 |
| `COTURN_EXTERNAL_IP` | TURN 服务器对互联网可见的真实公网 IPv4 |
| `WEBRTC_STUN_URLS` | 浏览器到哪里查询 NAT 映射后的公网候选地址 |
| `WEBRTC_TURN_URLS` | 浏览器直连失败时到哪里申请中转，可同时配置 UDP 和 TCP |
| `WEBRTC_REQUIRE_TURN` | 为 `true` 时，生产环境没有有效 TURN 配置就拒绝入会 |
| `COTURN_CREDENTIAL_TTL_SECONDS` | 临时 TURN 通行证的有效期，当前示例为 24 小时 |
| `COTURN_MIN_PORT` / `COTURN_MAX_PORT` | coturn 可用于实际转发媒体数据的 UDP 端口范围 |

`3478/tcp` 和 `3478/udp` 主要用于浏览器联系 TURN、认证并申请中转资源；`49152-50175/udp` 是 TURN 实际中转媒体时使用的 relay 端口池。只开放 3478、没有开放 relay 端口范围时，可能出现“能够联系并认证 TURN，但音频仍然传不过去”。

DNS 和防火墙要求：

- `turn.meetilyai.cn` 的 A 记录必须直接指向 TURN 服务器公网 IP。
- 如果使用带代理能力的 DNS/CDN，TURN 子域必须使用 DNS-only/直连模式。
- 云安全组和宿主机防火墙必须同时开放：
  - `3478/tcp`
  - `3478/udp`
  - `49152-50175/udp`
- 如果服务器位于额外 NAT 后面，relay 端口必须保持相同端口的 1:1 映射。
- 当前生产方案使用本地文件型 Compose secret，只能从包含 `.secrets/coturn_shared_secret` 的服务器项目目录启动。

coturn 加固项：

- backend 和 coturn 从同一个 Docker secret 文件读取共享密钥。
- 共享密钥不会出现在浏览器响应中。
- coturn 使用独立 `turn-net`，不与 MySQL、Redis 共网。
- 拒绝 RFC1918、链路本地、Docker/VPC 私网、云 metadata 和服务器自身公网 IP 作为 relay peer。
- `user-quota=32`，`total-quota=900`，单 session 使用 `max-bps` 限速。
- relay 端口池为 1024 个，配额低于端口数并留有余量。

coturn 官方 Alpine 镜像默认以 `nobody:nogroup` 运行，而服务器上的文件型 secret 为 `root:root 0600`。为同时满足“密钥只允许 root 读取”和“TURN 主进程不能长期使用 root”，coturn 使用 root shell 完成一次性引导，再由 turnserver 主动降权：

```yaml
coturn:
  user: "0:0"
  command:
    - |
      secret="$$(cat /run/secrets/coturn_shared_secret)"
      # 省略空值检查和其他配置
      {
        printf '%s\n' \
          'proc-user=nobody' \
          'proc-group=nogroup'
        printf 'static-auth-secret=%s\n' "$$secret"
      } > /tmp/turnserver.conf
      unset secret
      exec turnserver -c /tmp/turnserver.conf
```

`/var/lib/coturn` 的 tmpfs 也必须归降权后的用户所有；本次 Alpine 镜像实测 UID/GID 为 `65534:65533`：

```yaml
tmpfs:
  - /tmp:size=16m,mode=1777
  - /var/lib/coturn:size=16m,mode=0700,uid=65534,gid=65533
```

不要只写 `/var/lib/coturn:size=16m,mode=0700`，否则 tmpfs 默认属于 root，turnserver 降权后可能无法写 SQLite 状态文件。

### 15.4 详细修复和部署步骤

以下命令都在服务器上的项目根目录执行，也就是能够看到 `docker-compose.yml` 的目录。不要在本地开发机生成 secret 后提交到 Git；密钥应当直接在生产服务器生成。

#### 15.4.1 第一步：确认正在修改正确的部署目录

```bash
pwd
ls -l docker-compose.yml .env
docker compose version
docker compose config --services
```

应当满足：

- `docker compose config --services` 同时列出 `backend`、`nginx` 和 `coturn`；
- 当前目录中的 `.env` 就是 Compose 实际加载的文件；
- 修改的 `docker-compose.yml` 与执行 `docker compose up` 使用的是同一份文件。

如果服务器上存在多份项目副本，先解决目录混淆，再继续操作。否则很容易出现“文件明明改过，容器配置却没有变化”。

#### 15.4.2 第二步：创建并保护共享密钥

backend 使用这个密钥签发有时效的 TURN 用户名和密码，coturn 使用同一个密钥验证它们。两个服务读取的内容必须逐字相同，但浏览器永远不应得到这个总密钥。

```bash
install -d -o root -g root -m 700 .secrets

# 只在文件不存在或为空时创建，避免每次部署都意外轮换密钥。
if [ ! -s .secrets/coturn_shared_secret ]; then
  openssl rand -hex 32 > .secrets/coturn_shared_secret
fi

chown root:root .secrets/coturn_shared_secret
chmod 600 .secrets/coturn_shared_secret
stat -c '%U:%G %a %s %n' .secrets/coturn_shared_secret
```

预期最后一行类似：

```text
root:root 600 65 .secrets/coturn_shared_secret
```

十六进制密钥通常显示 65 字节，因为末尾包含一个换行符；启动脚本通过命令替换读取时会去掉末尾换行，不影响 backend 和 coturn 使用同一密钥。

确认 `.gitignore` 中存在：

```gitignore
.secrets/
```

再检查 Git 不会跟踪该文件：

```bash
git check-ignore -v .secrets/coturn_shared_secret
```

该命令应当输出匹配到的 `.gitignore` 规则。如果没有输出，先修正 `.gitignore`，不要继续提交代码。

> 不要在问题已经解决后随意重新生成这个文件。轮换密钥会立即使 backend 之前签发、但尚未过期的 TURN 临时凭据失效；确需轮换时，应同时重建 backend 和 coturn，并让客户端创建新连接。

#### 15.4.3 第三步：填写 TURN 公网配置

在 Compose 实际加载的 `.env` 中填写：

```env
COTURN_REALM=turn.meetilyai.cn
COTURN_EXTERNAL_IP=<服务器公网 IPv4>

WEBRTC_STUN_URLS=stun:turn.meetilyai.cn:3478
WEBRTC_TURN_URLS=turn:turn.meetilyai.cn:3478?transport=udp,turn:turn.meetilyai.cn:3478?transport=tcp
WEBRTC_REQUIRE_TURN=true

COTURN_CREDENTIAL_TTL_SECONDS=86400
COTURN_MIN_PORT=49152
COTURN_MAX_PORT=50175
```

逐项检查：

1. `COTURN_EXTERNAL_IP` 必须是部署 coturn 的服务器公网 IPv4，不能填写容器 IP、`127.0.0.1`、`10.x` 或 `192.168.x`。
2. 使用域名时，`turn.meetilyai.cn` 的 A 记录必须直接解析到该公网 IP，不能经过普通 HTTP 反向代理。
3. `WEBRTC_TURN_URLS` 同时保留 UDP 和 TCP。UDP 通常延迟更低；部分网络屏蔽 UDP 时可以退回 TCP。
4. `COTURN_REALM` 应使用稳定的 TURN 域标识，通常直接使用 TURN 域名；不要在服务运行期间频繁修改。
5. 不要把 `COTURN_SHARED_SECRET=<密钥>` 写入 `.env`；生产配置统一从文件型 secret 读取。

可以在服务器上验证 DNS：

```bash
getent ahostsv4 turn.meetilyai.cn
```

输出的公网 IPv4 应当与 `COTURN_EXTERNAL_IP` 相同。

#### 15.4.4 第四步：检查 Compose 中的 secret 和权限方案

顶层 secret 必须使用 `file`：

```yaml
secrets:
  coturn_shared_secret:
    file: ./.secrets/coturn_shared_secret
```

backend 必须挂载同一个 secret，并通过文件路径读取：

```yaml
backend:
  environment:
    - COTURN_SHARED_SECRET=
    - COTURN_SHARED_SECRET_FILE=/run/secrets/coturn_shared_secret
  secrets:
    - coturn_shared_secret
```

coturn 也使用短语法挂载：

```yaml
coturn:
  user: "0:0"
  secrets:
    - coturn_shared_secret
```

这里的 `user: "0:0"` 只让入口 shell 有权读取 `root:root 0600` 的 secret。生成临时配置后，`turnserver` 必须依靠下面两项主动降权：

```text
proc-user=nobody
proc-group=nogroup
```

同时确保降权后的用户有权写入运行目录：

```yaml
tmpfs:
  - /tmp:size=16m,mode=1777
  - /var/lib/coturn:size=16m,mode=0700,uid=65534,gid=65533
```

不要再给 service secret 配置 `uid`、`gid` 和 `mode` 来尝试修改所有者。服务器上的 Docker Compose v5.3.1 会忽略这些字段，并输出：

```text
WARN secrets `uid`, `gid` and `mode` are not supported, they will be ignored
```

也不要改回 environment-backed secret。本次环境中，它与 `read_only: true` 组合时会导致 coturn 容器根本无法创建。

#### 15.4.5 第五步：删除误伤公网 IPv4 的规则

检查 Compose 生成 coturn 配置的命令中是否仍有：

```bash
grep -nF "denied-peer-ip=::-::1" docker-compose.yml
```

正确状态是没有输出。如果仍能找到，删除这一整行：

```diff
- 'denied-peer-ip=::-::1' \
```

只删除这一条，不要删除 RFC1918、CGNAT、loopback、链路本地、测试网段、IPv6 ULA/链路本地以及服务器自身公网 IP 的拒绝规则。这些规则用于防止 TURN 被当成访问服务器内网、Docker 网络或云 metadata 的代理。

修改后再检查：

```bash
grep -n "denied-peer-ip" docker-compose.yml
```

看到 `10.0.0.0/8`、`192.168.0.0/16` 等保护规则是正确的；唯一不应再出现的是本次误匹配的 `::-::1` 组合范围。

#### 15.4.6 第六步：开放监听端口和 relay 端口池

阿里云安全组和服务器本机防火墙必须同时允许入站：

| 协议 | 端口 | 用途 |
| --- | --- | --- |
| UDP | `3478` | STUN、TURN UDP 连接和 allocation |
| TCP | `3478` | TURN TCP 备用连接 |
| UDP | `49152-50175` | coturn 实际转发音频使用的 relay 端口池 |

如果使用 UFW，可以执行：

```bash
ufw allow 3478/udp
ufw allow 3478/tcp
ufw allow 49152:50175/udp
ufw status
```

如果服务器没有使用 UFW，不要仅因为 `ufw` 显示 inactive 就认为端口已经开放；还要检查阿里云安全组，以及实际使用的 firewalld/nftables/iptables 规则。

只开放 `3478` 不够。3478 是浏览器申请 TURN allocation 的入口，真正的媒体包会使用 `COTURN_MIN_PORT` 到 `COTURN_MAX_PORT` 指定的 relay UDP 端口。

#### 15.4.7 第七步：校验配置并重建服务

先做静态校验：

```bash
test -s .secrets/coturn_shared_secret
docker compose config --quiet
docker compose config --services | grep -E '^(backend|nginx|coturn)$'
```

`docker compose config --quiet` 没有输出且退出码为 0，只代表 YAML、变量替换和依赖关系能解析；它不能证明 secret 权限、容器启动或 TURN 公网路径正常。

重建相关服务：

```bash
docker compose up -d --build --force-recreate backend nginx coturn
docker compose ps backend nginx coturn
```

如果输出以下错误：

```text
cannot create secret "...coturn_shared_secret" in read-only service coturn:
`file` is the sole supported option
```

说明顶层 secret 仍不是 `file: ./.secrets/coturn_shared_secret`。修正以后再次重建。

#### 15.4.8 第八步：确认 coturn 完成启动并成功降权

```bash
docker compose logs --tail=100 backend coturn
docker compose ps coturn
docker top meetily-coturn -eo user,pid,comm,args
```

成功启动至少应看到：

```text
Relay ports initialization done
New GID: nogroup(65533)
New UID: nobody(65534)
```

`docker compose ps coturn` 应显示 `Up` 或 `healthy`；`docker top` 中的 `turnserver` 应当以 `nobody` 运行，而不是长期以 root 运行。

后端或 coturn 日志中不应再出现：

```text
WebRTC ICE 配置无效
WebRTC 中继服务配置不可用
COTURN_SHARED_SECRET must not be empty
cat: can't open '/run/secrets/coturn_shared_secret': Permission denied
```

如果仍然出现 secret 权限错误，执行一次性诊断：

```bash
docker compose run --rm --no-deps --entrypoint /bin/sh coturn \
  -c 'id; ls -ln /run/secrets/coturn_shared_secret; test -r /run/secrets/coturn_shared_secret'
```

最终配置中该诊断 shell 应为 `uid=0(root)`，secret 应为 `0:0`、权限 `600`，并且 `test -r` 返回成功。如果仍显示 `uid=65534(nobody)`，说明实际加载的 Compose 配置没有包含 `coturn.user: "0:0"`，或者容器没有按新配置重建。

可以再确认宿主机端口映射：

```bash
docker compose port --protocol udp coturn 3478
docker compose port --protocol tcp coturn 3478
docker inspect meetily-coturn --format '{{json .NetworkSettings.Ports}}'
```

#### 15.4.9 第九步：创建全新会议做跨网络验证

不要只刷新旧会议。浏览器可能继续使用旧 PeerConnection、旧 ICE 配置或旧的临时 TURN 凭据，应退出旧会议并创建一个全新会议。

推荐使用下面的最小组合：

1. 电脑 A 连接 Wi-Fi并创建会议；
2. 电脑 B 断开该 Wi-Fi，连接手机热点后加入；
3. 两端轮流持续说话 10 秒，同时检查声音和实时文字；
4. 两端打开 `chrome://webrtc-internals`，选择标题包含实际 MeetingRoom URL 的卡片。

通过条件：

```text
Signaling state = stable
ICE connection state = connected 或 completed
Connection state = connected
ICE Candidate pair = 已选中一对可用 Candidate
bytesSent / bytesReceived = 持续增长
```

直连受限时，selected candidate pair 中至少一侧通常会显示 `candidateType=relay`。`relay` 不是每场会议都必须出现：如果两端能通过 `host` 或 `srflx` 直连，ICE 会优先选择延迟更低的直连路径。验收的重点是跨网络连接成功；若要专门验证 TURN，需在 Trickle ICE 测试工具中使用相同的临时用户名和密码执行 relay-only 测试。

#### 15.4.10 每一步失败时看什么

| 失败位置 | 典型现象 | 最可能原因 | 处理方法 |
| --- | --- | --- | --- |
| Compose 解析 | `COTURN_REALM is required` | `.env` 未被加载或变量为空 | 回到正确目录，补齐 `.env` |
| 容器创建 | `` `file` is the sole supported option `` | 仍在使用 environment-backed secret | 顶层 secret 改成 `file:` |
| 启动脚本 | secret `Permission denied` | 入口 shell 仍是 nobody，或没有重建 | 检查 `user: "0:0"` 并 force-recreate |
| TURN 认证 | 持续 `401`、`438` | backend 与 coturn 读取的 secret 不一致、临时凭据过期，或系统时间异常 | 核对同一 secret、凭据有效期和服务器时间；首次 401 challenge 本身可能是正常认证流程 |
| TURN Peer | 公网 IPv4 被 `::-::1` denied | 错误的 IPv6 组合拒绝范围 | 只删除 `denied-peer-ip=::-::1` |
| allocation | `No available ports` | relay 端口池耗尽或配额过低 | 检查端口范围、配额和并发量 |
| 浏览器 ICE | 一直 `checking`，Candidate pair 为空 | TURN 不可达、relay 端口未开放或 Peer 被拒绝 | 联合检查浏览器 701、coturn 日志和安全组 |
| 已连接但无声 | RTP 接收字节为 0 | 选中的路径单向受阻或远端未发送音轨 | 检查 candidate pair、`bytesSent`、`bytesReceived` 和 track 状态 |

注意：当前 healthcheck 只验证 `turnserver` 进程存在，不能证明浏览器能从公网申请 allocation，也不能证明 relay UDP 端口可以双向传输。只有跨网络实机测试或强制 relay 测试通过，才能认定修复完成。

### 15.5 跨网络无声故障的完整生产排障复盘

#### 15.5.1 最小对照实验

修复部署后的实机测试形成了非常稳定的网络对照：

| 参会者 | 网络关系 | 实时转录 | WebRTC 声音 |
| --- | --- | --- | --- |
| 电脑 A Wi-Fi + 电脑 B 同一 Wi-Fi | 同一局域网 | 正常 | 正常 |
| 电脑 A Wi-Fi + 手机移动网络 | 跨 NAT/运营商网络 | 正常 | 失败 |
| 电脑 A Wi-Fi + 电脑 B 手机热点 | 跨 NAT/运营商网络 | 正常 | 失败 |

这个对照实验把问题压缩到 WebRTC 公网路径：同一 Wi-Fi 可以使用 `host ↔ host` 局域网 Candidate；切换到手机热点后，局域网 Candidate 不再可达，必须使用 `srflx` 打洞或 TURN `relay`。文字始终正常，证明麦克风采集、PCM、会议 WebSocket 和 ASR 链路都健康。

#### 15.5.2 正确选择 webrtc-internals 卡片

排障时 `chrome://webrtc-internals` 同时存在阿里云 ECS 控制台和 MeetingRoom 的 PeerConnection。曾经误选：

```text
https://ecs.console.aliyun.com/...
```

该连接使用 Mozilla STUN，与会议无关。必须选择标题为实际会议地址的卡片，例如：

```text
http://<会议服务器>/meeting/room/...
```

真正的故障连接显示：

```text
Signaling state: new -> have-local-offer -> stable
ICE connection state: new -> checking
Connection state: new -> connecting
ICE Candidate pair: <空>
```

`signalingState=stable` 证明 Offer/Answer 已完成；ICE 长期 `checking` 且没有 selected candidate pair，说明故障位于 Candidate 网络连通，而不是 SDP 或 WebSocket 信令。

浏览器还报告：

```json
{
  "url": "turn:<TURN 公网地址>:3478?transport=tcp",
  "error_text": "Failed to establish connection",
  "error_code": 701
}
```

以及个别虚拟网卡的 STUN 错误：

```json
{
  "url": "stun:<TURN 公网地址>:3478",
  "address": "198.18.0.x",
  "error_text": "STUN binding request timed out.",
  "error_code": 701
}
```

单个 `198.18.0.0/15` 虚拟/基准测试网卡 Candidate 超时不一定导致整条连接失败；Chrome 会同时测试多个接口。最终是否健康应以 selected candidate pair、`connected/completed` 和 RTP 字节增长为准。

#### 15.5.3 第一层根因：coturn 无权读取 Docker secret

最初的 coturn 日志反复出现：

```text
cat: can't open '/run/secrets/coturn_shared_secret': Permission denied
meetily-coturn exited with code 1 (restarting)
```

容器内检查得到：

```text
uid=65534(nobody) gid=65533(nogroup)
-rw------- 1 0 0 ... /run/secrets/coturn_shared_secret
```

即：官方 Alpine 镜像以 `nobody:nogroup` 运行，而 Compose 把 environment-backed secret 挂成 `root:root 0600`。浏览器收到 TURN URL 和临时凭据，只表示 backend 能签发配置，不表示 coturn 进程正在提供服务；coturn 崩溃时浏览器自然得到 701。

曾尝试在服务 secret 长语法中设置：

```yaml
uid: "65534"
gid: "65533"
mode: 0o400
```

虽然 `docker compose config --format json` 能看到这些字段，但服务器上的 Docker Compose v5.3.1 在真正创建容器时明确输出：

```text
WARN secrets `uid`, `gid` and `mode` are not supported, they will be ignored
```

secret 仍为 `root:root 0600`。继续使用 environment secret 配合 `read_only: true` 又会在容器创建前失败：

```text
cannot create secret "...coturn_shared_secret" in read-only service coturn:
`file` is the sole supported option
```

`docker compose config --quiet` 只能验证 YAML 和变量展开，不能发现这种运行时物化 secret 的错误；此时 `docker compose ps coturn` 与日志均为空，因为容器根本没有创建成功。

最终修复为 15.3 所述的文件型 secret + root bootstrap + `proc-user`/`proc-group` 降权方案。修复后的关键启动日志为：

```text
Relay ports initialization done
Total relay threads: 2
New GID: nogroup(65533)
New UID: nobody(65534)
```

#### 15.5.4 第二层根因：IPv6 拒绝范围误伤全部 IPv4 Peer

coturn 能启动后，浏览器仍无法跨网络传声。此时服务器已经收到 TURN session，但日志显示：

```text
A peer IP <真实公网 IPv4> denied in the range: ::-::1
```

原加固配置试图用下面的 IPv6 范围同时拒绝未指定地址和 loopback：

```text
denied-peer-ip=::-::1
```

在本次 Coturn 4.15.0 部署中，该范围异常匹配了所有 IPv4 Peer，连真实公网 Candidate 也被拒绝。修复时只删除这一条：

```diff
- 'denied-peer-ip=::-::1' \
```

不能为了让日志安静而删除下列私网保护：

```text
10.0.0.0/8
100.64.0.0/10
127.0.0.0/8
169.254.0.0/16
172.16.0.0/12
192.168.0.0/16
198.18.0.0/15
fc00::/7
fe80::/10
服务器自身公网 IP
```

也不能添加 `allowed-peer-ip=0.0.0.0-255.255.255.255`；allowed 规则会覆盖 denied 规则，使 TURN 可能被利用来访问 Docker/VPC 私网、云 metadata 或内部服务。

#### 15.5.5 修复后的正常日志如何判读

删除异常 IPv6 范围后，跨网络双向音频恢复。日志中仍会出现：

```text
A peer IP 10.x.x.x denied in the range: 10.0.0.0-10.255.255.255
A peer IP 192.168.x.x denied in the range: 192.168.0.0-192.168.255.255
```

这不是新的故障。浏览器会把 Wi-Fi、热点、VPN 和虚拟网卡的私网 Candidate 一并发送；公网 coturn 无法也不应该替客户端访问这些地址。coturn 拒绝私网 Candidate 后继续测试允许的公网/relay Candidate，最终仍能建立音频。即使日志级别写作 `ERROR`，只要公网 Peer 没有被拒绝、连接最终 `connected` 且音频正常，这些记录就是预期安全行为。

以下启动信息也属于非阻塞状态：

- `Certificate file not found` / `Private key file not found`：当前显式使用 `no-tls`、`no-dtls` 和 `turn:`，没有启用 `turns:`。
- `RFC5780 disabled`：额外 NAT 行为发现未启用，不影响基本 STUN/TURN。
- `Relay address to use: 0.0.0.0`：容器监听所有 IPv4 接口，实际对外地址由 `external-ip` 声明。
- `prometheus collector disabled`：仅表示未启用指标采集。
- `Domain name` 为空且 realm 为公网 IP：使用 IP 部署时可工作；正式域名部署建议把 realm 改成 TURN 域名。

真正需要告警的是：公网 IP 被 denied、持续 `401 Unauthorized`/`438 Stale Nonce`、`No available ports`、allocation failure、权限错误或容器反复重启。

#### 15.5.6 最终验证闭环

服务器端：

```bash
test -s .secrets/coturn_shared_secret
docker compose config --quiet
docker compose up -d --force-recreate backend coturn
docker compose ps backend coturn
docker compose logs --tail=100 coturn
docker top meetily-coturn -eo user,pid,comm,args
```

通过条件：

- coturn 为 `Up/healthy`，不再重启。
- 日志没有 secret `Permission denied`。
- `turnserver` 最终以 `nobody` 运行。
- `Relay ports initialization done` 已出现。

客户端使用“电脑 Wi-Fi + 另一台电脑手机热点”创建全新会议，检查：

```text
candidateType=relay（需要中继时）
ICE connection state=connected/completed
Connection state=connected
Signaling state=stable
bytesSent/bytesReceived 持续增长
```

最终实机结果为：同一 Wi-Fi 和跨 Wi-Fi/手机热点均可双向听见，实时转录同时正常。

### 15.6 浏览器排查方法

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

### 15.7 回归测试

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

### 15.8 部署后验收清单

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

### 15.9 已知边界

- 当前 TURN 凭据最长为 24 小时。会议超过 24 小时后再发生 ICE restart，需增加凭据刷新和 `setConfiguration`/重新协商机制。
- 当前只启用了 `turn:` 的 3478 UDP/TCP，没有配置 `turns:`。仅允许 TLS/443 的严格企业网络仍可能无法使用 relay，需要额外配置证书和 TURNS/443。
- Python 无法安全强杀永久卡死在第三方 SDK 原生调用中的线程。当前 worker 是 daemon，正常 provider 异常、断线和超时路径都可恢复，但 SDK 永不返回仍需依靠进程级监控和重启兜底。
- 文本与声音属于两条独立实时链路，修复消除了 relay 缺失造成的秒级异常错位，但没有提供媒体时间戳级的严格同步。如果产品要求逐字与音频精确对齐，需要额外设计统一时间轴和客户端延迟缓冲。

---

## 16. MeetingRoom 结束会议后合并音频发言顺序错乱

本章讨论的不是会议中“听不见对方”的 WebRTC 故障，而是会议结束后执行 `_execute_end_meeting()`，调用 `audio_service.merge(participants_info)` 生成完整 MP3 时出现的离线录音时间线错乱。

### 16.1 故障现象

典型表现包括：

- MP3 可以成功生成，ffmpeg 返回码也是 `0`，但录音内容与实际会议过程不一致。
- 某人静音一段时间后再次发言，第二段发言会紧接在静音前的内容之后，整体提前。
- 用户短暂断网、WebSocket 重连或离会后重新加入时，重连后的语音出现在错误时间点。
- 多人交替发言时，合并结果听起来像“串台”或顺序被打乱。
- 长时间断线后，一部分发言内容直接消失，剩余内容又被提前播放。
- 单路有效录音带有非零 `join_offset_seconds` 时，输出 MP3 仍从第 0 秒开始播放该用户的语音。

这个故障很容易被误判为：

- `participants_info` 列表顺序不稳定；
- ffmpeg `amix` 改变了输入顺序；
- MP3 编码器重新排列了音频帧；
- `_execute_end_meeting()` 在线程池中执行导致竞态。

实际情况是：**ffmpeg 收到输入之前，单用户 PCM 文件就已经丢失了真实时间轴中的空档。** ffmpeg 只是正确地混合了错误的输入时间线。

### 16.2 相关代码链路

```text
浏览器麦克风
  ↓ 16 kHz / mono / Int16 PCM
useAudioCapture.ts
  ↓ 带采集会话 ID 和 startSample 的 MPC1 帧
useMeetingWebSocket.ts
  ↓ WebSocket binary frame
meeting.py::_meeting_websocket_loop
  ↓ 解包后：纯 PCM → ASR；PCM + 时间位置 → MeetingManager
MeetingManager.write_audio_chunk
  ↓ 按样本位置写入每个用户的 PCM 文件
MeetingManager.end_meeting
  ↓ participants_info
_execute_end_meeting
  ↓
audio_service.merge
  ↓ PCM → WAV → adelay/amix → MP3
```

关键文件：

- `frontend/src/composables/useAudioCapture.ts`
- `frontend/src/utils/audioFrameProtocol.ts`
- `frontend/src/composables/useMeetingWebSocket.ts`
- `frontend/src/views/MeetingRoomView.vue`
- `backend/services/audio_frame_protocol.py`
- `backend/app/api/v1/meeting.py`
- `backend/services/meeting_service.py`
- `backend/services/audio_service.py`

### 16.3 旧实现隐含了一个错误前提

旧的 `participants_info` 每个用户只有：

```python
{
    "user_id": 2,
    "audio_file_path": ".../meeting_2.pcm",
    "join_offset_seconds": 3.5,
}
```

合并器据此假设：

```text
某个 PCM 样本的会议时间
= join_offset_seconds
+ PCM 文件中的样本索引 / 16000
```

这个公式只有在“用户加入后，浏览器不间断地发送每一个采样，包括静音采样”时才成立。

真实会议中存在以下空档：

- 用户点击关闭麦克风；
- WebSocket 断线并等待重连；
- 重连队列溢出并丢弃旧帧；
- 用户离开后又重新加入；
- 页面刷新后创建了新的麦克风采集生命周期。

旧实现没有保存这些空档，只把收到的 PCM 字节连续写入文件。因此其实际公式变成：

```text
错误的合并时间
= join_offset_seconds
+ 已成功发送的样本数 / 16000
```

所有没有发送的时间都会被压缩掉。

#### 最小示例

| 实际会议时间 | 用户状态 | 旧 PCM 文件 |
|---|---|---|
| `0s–1s` | 发言 A | 保存发言 A |
| `1s–4s` | 静音 | 不写入任何数据 |
| `4s–5s` | 发言 B | 直接追加发言 B |

真实时间线是：

```text
发言 A → 3 秒空档 → 发言 B
```

旧 PCM 文件却是：

```text
发言 A → 发言 B
```

合并器只看 PCM 字节，无法知道发言 B 实际发生在第 4 秒，所以会把它放到第 1 秒。

### 16.4 完整根因链

#### 16.4.1 静音时前端完全停止发送 PCM

会议页面原来的逻辑是：

```typescript
await startAudio((pcm) => {
  if (micEnabled.value) {
    sendAudio(pcm)
  }
})
```

静音期间没有 PCM 到达服务端。恢复麦克风后，新字节直接写在旧字节之后，静音持续时间不再可恢复。

#### 16.4.2 重连队列会主动丢弃旧帧

前端重连队列最多保留 8 个 chunk。每个 chunk 是 4096 个 16 kHz 样本，约为：

```text
4096 / 16000 ≈ 0.256 秒
8 × 0.256 ≈ 2.048 秒
```

断线超过约 2 秒时，队列会丢弃更早的音频，以保证实时转录恢复后不会追赶大量陈旧内容。这一策略本身是合理的，但旧协议没有帧位置，因此服务端既不知道丢了多少帧，也不知道应该在哪里补静音。

结果同时包含两种问题：

- 被丢弃的语音内容无法恢复；
- 后续保留的语音被连续追加，发生时间前移。

#### 16.4.3 重连和重新加入使用 `ab` 盲目追加

旧服务端为避免 `wb` 截断历史录音，重连时改用 `ab`。这解决了“旧内容被清空”，但引入了另一个问题：`ab` 只能表达“新数据排在文件末尾”，不能表达“新数据发生在会议第 N 秒”。

同时，重新加入仍沿用第一次加入时的 `join_offset_seconds`。因此：

```text
第一次加入偏移 + 连续追加的 PCM 时长
```

被错误地当成了整个用户的真实会议时间线。

#### 16.4.4 `write_audio_chunk()` 只接收裸 PCM

裸 PCM 只有采样值，没有以下信息：

- 这一帧属于哪次浏览器采集生命周期；
- 这一帧从该生命周期的第几个样本开始；
- 前后两帧之间是否发生静音、丢帧或重连；
- 页面刷新后的新采集会话应该放在会议的什么位置。

当 `_execute_end_meeting()` 开始执行时，这些信息已经永久丢失。只修改 `merge()` 无法从音频波形中可靠反推出真实发生时间。

#### 16.4.5 单路合并分支忽略加入偏移

多人分支通过 `adelay + amix` 使用 `join_offset_seconds`，但旧的单路有效录音分支直接转码为 MP3，没有应用 `adelay`。当其他用户录音为空、被过滤后只剩一条有效音轨时，这条音轨会被错误地移动到第 0 秒。

### 16.5 为什么不是 ffmpeg `amix` 打乱顺序

诊断时使用固定频率音调构造了确定性复现：

1. 第一段音调位于 `0s–0.25s`。
2. 第二段音调实际位于 `1.0s–1.25s`。
3. 模拟旧录制方式时，PCM 中间不写入 `0.75s` 静音。
4. 调用真实 `audio_service.merge()` 并重新解码 MP3。

结果第二段音调稳定地出现在 `0.25s–0.5s`。在 `0.30s–0.45s` 窗口中检测到的 RMS 约为 `4241`，而该窗口按真实时间线应该接近静音。连续三次结果完全一致。

随后仅在输入 PCM 中显式加入 `0.75s` 零值采样，不修改任何 ffmpeg 参数，相同 `merge()` 流程即可正确保留空档。

因此可以得出：

- `amix` 会把同一会议时间点的多路音频叠加；
- `adelay` 会把整条用户音轨移动到加入偏移；
- 二者都不会重新排列某条输入流内部的 PCM 样本；
- 真正缺失的是录制阶段的样本位置和空档。

### 16.6 解决方案：为 PCM 建立可恢复的采样时间线

#### 16.6.1 MPC1 二进制帧协议

前后端新增版本化的 `MPC1` 音频帧：

| 字节范围 | 长度 | 内容 |
|---|---:|---|
| `0–3` | 4 字节 | ASCII `MPC1`，同时作为协议标识和版本号 |
| `4–19` | 16 字节 | `captureSessionId`，标识一次麦克风采集生命周期 |
| `20–27` | 8 字节 | 小端无符号整数 `startSample` |
| `28–末尾` | 可变 | 16 kHz、单声道、Int16 little-endian PCM |

`startSample` 表示该帧第一条采样在当前 `captureSessionId` 中的位置，而不是“已经成功发送了多少样本”。

当前协议固定为：

```text
sample rate = 16000 Hz
channels = 1
sample format = signed Int16 little-endian
```

将来如果改变采样率、声道或编码格式，应发布新的协议标识，例如 `MPC2`，不能让同一个标识表达两种格式。

#### 16.6.2 前端采集时持续推进样本位置

`useAudioCapture.start()` 为每次启动生成一个随机的 16 字节 `captureSessionId`，并维护 `nextSample`：

```typescript
const startSample = nextSample
nextSample += inputData.length
onChunk({ captureSessionId, startSample, pcm })
```

即使会议页面因为静音而不调用 `sendAudio(frame)`，采集器的 `nextSample` 仍继续前进。恢复发送后，下一帧的 `startSample` 会出现跳跃，服务端由此知道中间需要保留多少静音。

重连队列保存的是已经编码的完整 `MPC1` 帧。即使队列溢出并丢掉早期内容，剩余帧仍保留原 `startSample`，因此只能造成“缺失内容变为静音”，不会再把后续发言提前。

#### 16.6.3 WebSocket 层拆分时间元数据和纯 PCM

后端 `_meeting_websocket_loop()` 收到二进制数据后：

1. 如果以 `MPC1` 开头，先校验并解包。
2. 只把 `frame.pcm` 编码为 Base64 后发送给 ASR，协议头不能进入识别音频。
3. 把 `pcm + capture_session_id + start_sample` 传给 `MeetingManager.write_audio_chunk()`。
4. 为平滑部署，暂时仍接受旧客户端发送的裸 PCM；裸 PCM 没有位置，只能按连续流兼容处理。

#### 16.6.4 服务端按目标样本位置写文件

每个用户的录音仍以第一次加入的 `join_offset_seconds` 为音轨起点，但服务端为每个采集会话保存映射：

```text
source_origin_sample
recording_origin_sample
```

收到帧时计算：

```text
relative_start = start_sample - source_origin_sample
target_sample = recording_origin_sample + relative_start
target_byte = target_sample × 2
```

然后执行：

```python
audio_file.seek(target_byte)
audio_file.write(pcm)
```

当 `target_byte` 超过当前文件末尾时，读取该文件会得到中间的零值字节，等价于为缺失时间补入静音采样。

文件打开模式调整为：

- 第一次创建使用 `w+b`；
- 已有录音重新打开使用 `r+b`；
- 不再依赖 `ab` 强制写文件尾。

录音写入和当前 WebSocket identity 检查在同一房间锁内完成，避免旧连接在新连接替换后继续写入或与结束会议并发关闭文件。

#### 16.6.5 同一采集会话重连

同一页面的 WebSocket 重连不会重启麦克风采集，因此 `captureSessionId` 不变，`startSample` 继续增加。服务端复用原会话映射：

```text
重连后的 target_sample
= 原 recording_origin_sample
+ 新 startSample 与 source_origin_sample 的差值
```

断线期间未收到的区间自然变成静音，不会被压缩。

#### 16.6.6 页面刷新或离会后重新加入

页面刷新会产生新的 `captureSessionId`。新会话不能沿用旧会话的 source origin，因此服务端根据当前连接相对会议开始的时间建立新的 recording origin：

```text
connection_start_sample
= (当前连接偏移 - 第一次加入偏移) × 16000
```

新会话的录音起点取：

```text
max(当前 PCM 文件末尾, connection_start_sample)
```

这样既不会覆盖旧录音，也不会把重新加入后的发言紧贴到旧内容之后。

#### 16.6.7 合并器继续混音，但修复单路偏移

多人会议仍采用：

```text
每路 PCM → WAV
每路按 join_offset_seconds 执行 adelay
所有音轨执行 amix(duration=longest)
```

由于每路 PCM 内部已经包含静音和断线空档，`amix` 可以恢复真实会议时间线。

单路有效录音也必须应用：

```text
adelay = join_offset_seconds × 1000 ms
```

不能再直接从第 0 秒转码。

### 16.7 修复后的行为矩阵

| 场景 | 内容是否可恢复 | 时间位置是否保留 | 处理结果 |
|---|---|---|---|
| 正常连续发送 | 是 | 是 | 连续写入 |
| 静音后恢复 | 静音期无语音 | 是 | 中间补静音 |
| 短暂断线，帧仍在 8 帧队列内 | 是 | 是 | 重连后写入原位置 |
| 长时间断线，队列丢帧 | 被丢帧内容不可恢复 | 是 | 缺失区间补静音，后续内容不前移 |
| 同一页面自动重连 | 队列范围内可恢复 | 是 | 复用同一采集会话映射 |
| 页面刷新或离会重进 | 刷新期间内容不可恢复 | 是 | 新会话按重新连接时间定位 |
| 晚加入会议 | 是 | 是 | 整路通过 `join_offset` 延迟 |
| 只剩一条有效音轨 | 是 | 是 | 单路分支也执行 `adelay` |
| 旧版裸 PCM 客户端 | 是 | 仅能假设连续 | 兼容追加，但无法修复旧协议固有限制 |

“内容不可恢复”和“时间位置不可恢复”必须区分：协议无法重新创造网络断开时没有到达服务器的语音，但可以保证断线后的内容不会移动到更早时间。

### 16.8 不应采用的修复方式

以下方法不能解决根因：

1. **对 `participants_info` 按加入时间排序。** `amix` 是并行混音，列表顺序不会补回单路 PCM 内部丢失的空档。
2. **把每个用户的完整 PCM 依次 `concat`。** 这会完全丢失多人同时发言和真实会议时间线。
3. **只把重连模式从 `wb` 改成 `ab`。** 它能避免截断，但仍会压缩断线空档。
4. **只增大前端重连队列。** 只能降低丢帧概率，无法表达静音、无限期断线和页面刷新。
5. **在 `merge()` 中根据文件长度猜测空档。** 文件长度只能表示收到多少样本，不能表示样本实际发生时间。
6. **根据 ASR 文本顺序重新拼音频。** ASR 回调存在网络和 provider 延迟，文本完成顺序不是可靠的媒体时间戳。

如果产品需求不是“恢复真实会议时间线”，而是“把每次发言裁剪后依次排列成无空档播客”，需要另一套设计：VAD 发言分段、每段开始/结束时间、说话人标识，以及按片段时间排序后的 `concat`。这与当前 `amix` 会议录音不是同一种输出语义。

### 16.9 TDD 回归测试

本次修复按照以下 seam 逐层执行红灯、最小实现和绿灯：

#### 前端协议和采集

- `frontend/test/audio-frame-timeline.mjs`
  - 用已知字节序列验证 `MPC1`、16 字节会话 ID、小端 `startSample` 和 PCM 负载。
- `frontend/test/audio-capture-timeline.mjs`
  - 验证丢弃前一帧后，后一帧的样本位置仍按真实采样数推进。
- `frontend/test/meeting-websocket-audio-timeline.mjs`
  - 验证 WebSocket 实际发送的是协议字节，而不是 JavaScript 对象或裸 PCM。
- `frontend/test/meeting-websocket-reconnect.mjs`
  - 验证 10 帧进入 8 帧队列后只保留 3–10，但这些帧仍携带原始样本位置。

运行：

```bash
cd frontend
npm run test:realtime-meeting
npm run type-check
npm run build
```

Windows PowerShell 如果执行策略禁止 `npm.ps1`，使用：

```powershell
cd frontend
npm.cmd run test:realtime-meeting
npm.cmd run type-check
npm.cmd run build
```

#### 后端协议、写盘和 WebSocket 集成

- `backend/test/test_audio_frame_protocol.py`
  - 验证服务端与前端使用完全一致的协议布局。
- `backend/test/test_meeting_manager_reconnect.py`
  - 验证同一采集会话中的样本跳跃会落成静音。
  - 验证离会两秒后以新采集会话加入，第二段位于第 32000 个样本，而不是紧接文件末尾。
  - 保留旧 WebSocket 不能写入或删除新连接的回归。
- `backend/test/test_realtime_meeting_repro.py`
  - 验证 ASR 只收到纯 PCM。
  - 验证录音管理器收到会话 ID 和样本位置。
  - 使用真实 `MeetingManager` 验证 WebSocket 帧最终生成带静音空档的 PCM。
- `backend/test/test_audio_merge_timeline.py`
  - 使用真实 ffmpeg 验证单路加入偏移。
  - 使用真实 ffmpeg 验证多路音轨中间空档不会被压缩。

Linux/macOS：

```bash
cd backend
./.venv/bin/python -m unittest discover -s test -p 'test_audio_frame_protocol.py' -v
./.venv/bin/python -m unittest discover -s test -p 'test_audio_merge_timeline.py' -v
./.venv/bin/python -m unittest discover -s test -p 'test_meeting_manager_reconnect.py' -v
./.venv/bin/python -m unittest discover -s test -p 'test_realtime_meeting_repro.py' -v
```

Windows PowerShell：

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_audio_frame_protocol.py' -v
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_audio_merge_timeline.py' -v
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_meeting_manager_reconnect.py' -v
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_realtime_meeting_repro.py' -v
```

### 16.10 生产部署顺序

这是一个前后端共同升级的二进制协议，部署顺序必须是：

1. 先发布 backend。
2. 确认 backend 可以正常接收旧裸 PCM 和新 `MPC1` 帧。
3. 再发布 frontend。
4. 退出旧会议并创建全新会议验证，不要复用旧页面中的 WebSocket 和采集会话。

兼容关系：

| 前端 | 后端 | 结果 |
|---|---|---|
| 旧版裸 PCM | 新版后端 | 可用，但没有精确空档修复 |
| 新版 `MPC1` | 新版后端 | 完整时间线修复生效 |
| 新版 `MPC1` | 旧版后端 | 不兼容；旧后端会把协议头当成音频内容 |

因此不能先发布前端。如果已经错误地先发布前端，应立即回滚前端，或尽快发布支持 `MPC1` 的后端。

### 16.11 生产验收方法

建议至少使用两个浏览器，并记录每一步的墙上时间：

1. A、B 进入会议，A 持续在线以保持总会议长度。
2. B 在第 5 秒说“第一段”。
3. B 静音 5 秒，然后取消静音说“第二段”。
4. B 人为断网超过 2 秒，使前端队列发生丢帧，再恢复并说“第三段”。
5. B 刷新页面或离会后重新加入，再说“第四段”。
6. 结束会议，下载或播放合并 MP3。

验收标准：

- [ ] “第二段”与“第一段”之间保留约 5 秒空档。
- [ ] 断线期间无法上传的语音可以缺失，但“第三段”不能提前到断线前。
- [ ] 重新加入后的“第四段”出现在重新加入时间附近。
- [ ] 多人同时发言仍表现为重叠混音，而不是被强制串行拼接。
- [ ] 只有一条有效录音时，加入会议前的偏移仍被保留。
- [ ] ASR 不会识别出协议头造成的爆音或乱码。
- [ ] backend 日志没有“非法时间化 PCM 帧”警告。

还可以用 PCM 文件大小做初步检查：

```text
PCM 时长（秒）= 文件字节数 / (16000 × 2)
```

但文件时长只能作为辅助证据。晚加入用户的 PCM 以其第一次加入为相对起点，最终在 `merge()` 中通过 `join_offset_seconds` 对齐；不能直接要求每个用户的 PCM 文件时长都等于整场会议时长。

### 16.12 已知边界和后续加固

- **丢失的语音内容不能恢复。** 新协议把缺失区间保留为静音，但无法重建从未到达服务端的声音。
- **尾部静音不会主动扩展文件。** 如果用户静音后再也没有恢复发送，且其他参与者也没有更长音轨，最终 MP3 可以在最后一段有效采样处结束；这不影响已有发言顺序。
- **浏览器或操作系统挂起整个 AudioContext 时，采样计数可能停止。** 系统休眠、浏览器冻结后台标签页等极端场景若要求严格墙上时间，需要额外发送单调时钟信息并设计服务端时钟映射。
- **旧裸 PCM 客户端仍没有位置元数据。** 兼容路径只能维持旧行为，不能提供本章的时间线保证。
- **`startSample` 来自客户端，属于不可信输入。** 生产环境后续应根据会议已持续时间和允许的队列裕量限制最大目标位置，防止异常客户端制造超大稀疏文件。
- **这不是逐字音文同步方案。** `MPC1` 修复的是离线会议录音时间线；实时 ASR 文本与 WebRTC 播放之间若要求逐字对齐，仍需统一媒体时间戳和客户端播放缓冲。

## 17. MeetingRoom 会议时间不共享、加入或重进后实时转录为空

### 17.1 故障现象

同一场正在进行的会议中可以稳定复现两类问题。

#### 17.1.1 后加入者的会议计时从零开始

1. 创建者 A 创建会议并最先进入 `MeetingRoom`。
2. A 已经参会 1 分 30 秒，页面右上角显示 `01:30`。
3. 参会者 B 此时进入同一会议。
4. B 的页面右上角却从 `00:00` 开始计时，而不是显示约 `01:30`。

结果是同一场会议中的每个客户端都有自己的“入会时长”，没有共享的“会议已进行时长”。主持人说“会议第 10 分钟”时，不同用户看到的时间可能完全不同。

#### 17.1.2 后加入或重新进入时历史转录为空

1. A、B 已经在会议中产生多条实时转录。
2. C 中途进入会议，只能看到 C 进入之后新广播的内容；此前内容为空。
3. B 离开会议页面后重新加入，组件重新创建，之前已显示的最终转录全部丢失。
4. WebSocket 短暂断线后即使能够自动重连，断线期间已经完成的转录也可能缺行。

这里必须区分两种转录：

- **中间转录**：ASR 正在识别的一句话，会持续改写，`is_final=false`，只适合实时展示。
- **最终转录**：ASR 已确认的一句话，`is_final=true`，必须进入会议历史，供加入、重连和会后处理恢复。

本次修复恢复的是已完成的最终转录。旧的中间转录没有稳定语义，不能在新客户端上当作历史重放。

### 17.2 相关代码链路

- 会议页面：`frontend/src/views/MeetingRoomView.vue`
- 会议 WebSocket：`frontend/src/composables/useMeetingWebSocket.ts`
- 前端转录时间线：`frontend/src/utils/transcriptTimeline.ts`
- 前端消息类型：`frontend/src/api/types.ts`
- 前端历史接口：`frontend/src/api/modules/meeting.ts`
- WebSocket 和历史 API：`backend/app/api/v1/meeting.py`
- 活跃会议管理：`backend/services/meeting_service.py`
- ASR 回调：`backend/services/meeting_callback.py`
- 转录历史抽象：`backend/core/transcript_history.py`
- 转录数据模型：`backend/core/database/models/meeting_transcript.py`
- 数据库初始化 SQL：`backend/sql/meetily_db.sql`
- MySQL/Redis 适配器装配：`backend/main.py`

修复后的主链路如下：

```mermaid
flowchart LR
    A[ASR 最终结果] --> B[MeetingManager]
    B --> C[先写 MySQL 完整历史]
    C --> D[写入 Redis 热缓存]
    D --> E[携带 cursor 广播 transcript]
    E --> F[在线客户端按 cursor 合并]

    G[新加入或重连] --> H[建立会议 WebSocket]
    H --> I[读取同一房间 started_at]
    H --> J[按 last_cursor 读取历史]
    I --> K[发送 meeting_state]
    J --> K
    K --> L[校准共享计时]
    K --> M[幂等恢复最终转录]
```

### 17.3 完整根因链

#### 17.3.1 前端计时器表达的是“页面存活时间”

修复前 `MeetingRoomView` 初始化：

```typescript
const elapsedSeconds = ref(0)
```

组件挂载后每秒执行：

```typescript
elapsedSeconds.value++
```

这段逻辑没有读取任何服务端会议时间。每次进入页面、刷新页面或离开后重进，Vue 组件都会重新创建，`elapsedSeconds` 必然从零开始。

因此旧计时器实际表示：

```text
当前浏览器本次打开 MeetingRoom 的时长
```

而产品需要的是：

```text
当前会议房间从第一位参会者建立实时房间后已经持续的时长
```

#### 17.3.2 服务端已有房间起点，但从未下发给新客户端

`MeetingRoom` 原本已经维护：

```python
started_at: float
```

录音加入偏移和 ASR 时间戳也会使用这个值。然而新 WebSocket 注册后只收到：

```json
{
  "type": "participants_list",
  "participants": []
}
```

服务端没有把 `started_at` 或已持续秒数发给前端。也就是说，共享时钟存在于服务端内存，但协议中缺少“初始化会议状态”的消息。

#### 17.3.3 实时转录只有增量广播，没有状态快照

旧链路只在 ASR 产生事件时广播：

```text
ASR callback → broadcast_transcript() → 当前在线 WebSocket
```

WebSocket 广播不是消息队列。C 在第 90 秒加入时，不可能收到第 10–80 秒已经发送完的消息；B 离开页面后，旧组件内存中的 `finalTranscripts` 也会随组件销毁。

因此即使广播本身完全正常，以下场景仍必然丢历史：

- 晚加入；
- 页面刷新；
- 离会后重新进入；
- WebSocket 断线期间产生了最终转录。

#### 17.3.4 会后字符串不能直接充当实时恢复协议

旧实现曾在房间内保存类似下面的字符串：

```text
[00:12 ~ 00:15] [A]: 第一条内容
```

这类字符串主要供会后拼接使用，缺少稳定的结构化标识：

- 没有唯一 ID 或游标；
- 无法判断快照与实时广播是否是同一条；
- 无法安全分页；
- 无法按游标补发断线区间；
- 服务进程或房间销毁后内存数据会消失。

直接把整组字符串重新推给前端，只能暂时解决最小场景，不能形成可靠的重连协议。

#### 17.3.5 快照与实时广播之间存在边界竞态

新连接加入房间和读取历史无法假设“此时绝对没有新转录”。可能出现：

```text
读取快照 S
        ├─ 新最终转录 T 完成并广播
发送快照 S
```

也可能出现：

```text
最终转录 T 写入历史并安排广播
读取包含 T 的快照 S
广播 T 与快照 S 先后到达客户端
```

如果消息没有稳定 ID，前端采用“快照覆盖当前数组”会丢掉竞态消息，采用“全部 append”又会把同一条显示两次。

#### 17.3.6 把无限历史全部塞进一次 WebSocket 消息也不可持续

会议持续时间较长时，完整转录可能达到数千或数万条。每次重连都发送全部历史会造成：

- WebSocket 初始化消息越来越大；
- MySQL/Redis 查询和 JSON 序列化延迟增长；
- 浏览器一次创建大量 DOM，MeetingRoom 卡顿；
- 用户只想查看最近内容，却必须等待全部历史。

所以最终方案必须同时解决共享时钟、可靠恢复、分页和前端渲染规模问题。

### 17.4 解决方案一：定义统一的 `meeting_state` 初始化消息

服务端在创建 ASR callback 之前先执行：

```python
room = meeting_manager.create_room(meeting_id)
room_started_at = room.started_at
```

`create_room()` 具有“存在就复用”的语义，因此同一进程内同一个 `meeting_id` 的所有连接取得同一个 `started_at`。新连接注册到房间后，服务端立即发送：

```json
{
  "type": "meeting_state",
  "started_at": 1786400000.125,
  "elapsed_seconds": 90,
  "transcripts": [],
  "oldest_cursor": null,
  "latest_cursor": null,
  "has_more": false,
  "history_mode": "recent"
}
```

字段语义：

| 字段 | 含义 |
|---|---|
| `started_at` | 服务端会议房间的 Unix 秒级起点 |
| `elapsed_seconds` | 生成快照时会议已持续的整秒数 |
| `transcripts` | 本次恢复页中的最终转录 |
| `oldest_cursor` | 当前页最旧记录的游标 |
| `latest_cursor` | 当前页最新记录的游标 |
| `has_more` | 当前方向是否还有记录需要继续获取 |
| `history_mode` | `recent` 表示最近历史快照，`delta` 表示某游标之后的增量 |

发送顺序采用：

```text
验证用户和会议
→ 创建/复用房间
→ 注册当前 WebSocket
→ 查询 meeting_state
→ 发送 meeting_state
→ 发送 participants_list
→ 启动 ASR 并进入接收循环
```

先注册连接再读取快照，保证快照边界之后的转录仍会进入该连接的实时广播；游标合并负责处理边界上的重复或乱序。

### 17.5 解决方案二：客户端用服务端经过秒数校准会议时钟

前端收到 `meeting_state` 时记录两个值：

```text
meetingClockBaseSeconds = message.elapsed_seconds
meetingClockSynchronizedAtMs = Date.now()
```

之后显示时间按下面的公式计算：

```text
显示秒数
= 服务端快照中的 elapsed_seconds
+ floor((当前 Date.now - 收到快照时的 Date.now) / 1000)
```

例如 B 在会议第 90 秒收到快照：

```text
快照刚到达：90 + 0 = 90 秒
本地再过 2.45 秒：90 + floor(2.45) = 92 秒
```

不能只用：

```text
Date.now() / 1000 - started_at
```

因为浏览器和服务端的墙上时钟可能不一致。服务端直接给出 `elapsed_seconds`，客户端只累计收到快照后的本地时间，可以避免客户端时钟快慢造成大幅跳变。

每次 WebSocket 重连都会重新收到 `meeting_state`，计时器也会重新校准。这样长时间运行后的浏览器定时器漂移不会无限累积。

### 17.6 解决方案三：最终转录先持久化，再携带游标广播

#### 17.6.1 ASR 回调提供会议相对时间

VAD 检测到说话开始时记录：

```text
started_elapsed_seconds = speech_started_time - room.started_at
```

最终识别完成时记录：

```text
elapsed_seconds = completed_time - room.started_at
```

`MeetingCallback` 把开始和结束秒数传给 `MeetingManager.broadcast_transcript()`。

#### 17.6.2 最终结果与中间结果采用不同策略

中间结果：

```text
is_final=false → 只广播，不写历史
```

最终结果：

```text
is_final=true
→ 先追加到 TranscriptHistory
→ 获得稳定 cursor
→ 再向所有在线参与者广播
```

最终广播消息示例：

```json
{
  "type": "transcript",
  "cursor": "1258-0",
  "speaker_id": 12,
  "speaker_name": "A",
  "text": "已经讨论过的内容",
  "elapsed_seconds": 90,
  "is_final": true
}
```

先持久化再广播非常重要。如果先广播后落库，进程可能在两步之间退出，在线用户看过这条内容，但重新加入后数据库中找不到它。

#### 17.6.3 MySQL 是完整历史的事实来源

新增表 `meeting_transcript_segment`：

| 字段 | 用途 |
|---|---|
| `id` | 自增主键，同时作为全局有序游标的数值部分 |
| `meeting_id` | 隔离不同会议的历史 |
| `speaker_id` / `speaker_name` | 说话人信息 |
| `transcript_text` | 最终转录文本 |
| `started_elapsed_seconds` | 该句话相对会议开始的起点 |
| `elapsed_seconds` | 该句话完成时相对会议开始的时间 |
| `create_time` | 数据库写入时间 |

索引为：

```sql
INDEX ix_meeting_transcript_segment_meeting_id_id (meeting_id, id)
```

该索引支持某会议按 ID 向前或向后翻页。游标使用 Redis Stream 兼容格式：

```text
<数据库自增 ID>-0
```

例如 `1258-0`。服务端会校验游标对应记录是否属于当前会议，不能拿会议 B 的游标读取会议 A。

#### 17.6.4 Redis 只保存近期热窗口

应用启动时装配：

```text
TranscriptHistory
└─ CachedTranscriptBackend
   ├─ DatabaseTranscriptBackend  ← 完整、持久
   └─ RedisTranscriptCache       ← 有界、加速近期和重连查询
```

当前 Redis 热缓存参数：

```text
每个会议最多约 5000 条
TTL 86400 秒（24 小时）
```

Redis key：

```text
meeting:{<meeting_id>}:transcripts
```

Compose 使用独立的 `meeting-redis`，配置为 `noeviction`、AOF `everysec`，并挂载 `meeting_redis_data`。它与 Celery broker 和通用缓存隔离，避免其他缓存压力驱逐活跃会议热历史。

Redis 不是完整历史的唯一来源：

- Redis miss、连接异常或游标已被裁剪时回退 MySQL；
- Redis 写入失败时最终记录已经在 MySQL 中；
- Redis 重启后只出现部分新记录时，不能把这部分误判成完整最近页，仍回退 MySQL。

### 17.7 解决方案四：使用游标恢复加入、重连和分页历史

#### 17.7.1 第一次加入或页面重新创建

前端没有 `last_cursor` 时建立：

```text
/ws/realtime?meeting_id=...&token=...
```

服务端返回 `history_mode=recent` 和最近 200 条最终转录。页面立即显示近期上下文；如果 `has_more=true`，用户向上滚动时再加载更早内容。

#### 17.7.2 同一页面 WebSocket 自动重连

前端保存最后一段连续历史的 `resumeTranscriptCursor`，重连 URL 增加：

```text
&last_cursor=1258-0
```

服务端调用：

```text
history.after(meeting_id, last_cursor)
```

并返回 `history_mode=delta`。这样只补发断线期间缺失的记录，不必重复传输完整历史。

WebSocket 初始 delta 最多返回 500 条；如果 `has_more=true`，前端继续通过 HTTP 分页接口按 200 条拉取，直到追到最新位置。

#### 17.7.3 游标失效时回退

以下情况会让 `last_cursor` 无法直接用于热缓存：

- Redis Stream 已裁剪该游标；
- 前端保存了旧版本或错误格式的游标；
- 游标属于另一场会议；
- 缓存刚重启，热窗口不完整。

服务端优先回退 MySQL。若游标本身无效，则记录警告并返回最近历史：

```text
history_mode=recent
```

前端把它作为新的权威恢复页，而不是让重连永久失败。

#### 17.7.4 历史 HTTP 接口

接口：

```http
GET /api/v1/meeting/{meeting_id}/transcripts
```

参数：

| 参数 | 含义 |
|---|---|
| `before_cursor` | 读取该游标之前的更早记录 |
| `after_cursor` | 读取该游标之后的更新记录 |
| `limit` | 1–200，默认 200 |

`before_cursor` 和 `after_cursor` 互斥。接口先校验当前用户属于该会议，再读取历史，避免通过猜测 `meeting_id` 越权查看转录。

### 17.8 解决方案五：前端按游标幂等合并，关闭快照竞态

`mergeTranscriptPage()` 把服务端 `cursor` 当作最终转录的身份：

1. `recent` 快照按“较早页”合入当前实时数组。
2. `delta` 和实时广播按“较新页”合入。
3. 同一 `cursor` 只保留一条。
4. 以游标数值部分排序，而不是按字符串排序。

不能直接按字符串排序：

```text
"10-0" < "2-0"   // 字符串比较可能得到错误顺序
```

正确顺序必须是：

```text
1-0, 2-0, 10-0
```

游标合并同时覆盖两种竞态：

- 实时消息先到、快照后到：快照不会删除已显示的实时记录。
- 快照含有某记录、随后又收到同一记录广播：相同游标会被去重。

前端在处理 `meeting_state` 时清除旧的 `interimTranscripts`。断线前未完成的中间结果可能已经失效，不能继续悬挂在页面上；后续最终结果或新的中间结果会重新建立正确状态。

恢复多页 delta 期间，前端不会提前把续传游标跳到后来到达的实时消息。只有缺口补齐后才更新连续游标，否则下一次重连可能越过尚未恢复的历史。

### 17.9 长会议的分页和虚拟渲染

最近 200 条只负责快速打开页面。用户滚动到转录区域顶部时，前端使用 `before_cursor` 加载更早的 200 条，并补到数组前面。

补入旧内容后需要保持用户视口不跳动：

```text
新 scrollTop
= 旧 scrollTop
+ (新 scrollHeight - 旧 scrollHeight)
```

仅有分页还不够。用户最终可能向上加载数千条记录，如果全部生成 DOM，页面仍会变慢。因此转录区域使用虚拟窗口：

- 默认估算行高 `104px`；
- 上下各保留 `6` 行 overscan；
- 只渲染可视区附近的记录；
- 使用 `ResizeObserver` 记录换行文本的实际高度；
- 用顶部和底部 padding 保持完整滚动条尺寸。

虚拟渲染只改变 DOM 数量，不改变 `finalTranscripts` 中的完整已加载顺序。

### 17.10 为什么没有采用这些简单修复

1. **把 `meeting.create_time` 直接当作计时起点。** 创建会议和第一位用户真正进入实时房间之间可能相隔很久，会把等待时间算入会议。
2. **让 B 从 HTTP join 响应读取一个本地起点。** HTTP join 与 WebSocket 建立之间仍有延迟和竞态，重连也需要另一套逻辑；统一由 WebSocket `meeting_state` 初始化更可靠。
3. **只把 `elapsedSeconds` 存进 Pinia/localStorage。** 这只能恢复单个浏览器自己的状态，不能让所有参会者共享，也无法信任客户端时间。
4. **新加入时广播一遍房间内存字符串。** 没有游标，无法去重、分页、增量恢复或跨进程重启恢复。
5. **把所有历史永久放 Redis。** Redis 应承担热数据和快速增量查询，完整历史应由 MySQL 持久化；无限 Stream 会持续占用内存。
6. **每次重连发送全量历史。** 会议越长，重连越慢，最终会拖垮 WebSocket 初始化和前端 DOM。
7. **持久化 ASR 中间结果。** 中间结果会被 provider 反复修订，恢复后容易显示过期碎片；历史只保存最终结果。
8. **按文本内容去重。** 同一个人可能连续说两句完全相同的话，文本相同不等于同一记录，必须使用服务端游标。

### 17.11 数据库与部署步骤

这是前后端共同升级的消息协议，并新增 MySQL 表和独立 Redis 服务。建议按以下顺序发布：

1. 备份 MySQL。
2. 创建 `meeting_transcript_segment` 表；当前应用启动时也会以 `checkfirst=True` 检查并创建，但生产环境仍应显式确认表和索引。
3. 启动 `meeting-redis`，确认 `meeting_redis_data` 卷已经挂载。
4. 确认 backend 使用 `meeting_redis_url: redis://meeting-redis:6379/0`。
5. 发布 backend，确认它能发送新增的 `meeting_state`，并且旧前端忽略未知消息时仍能继续会议。
6. 发布 frontend，使共享计时、游标恢复、分页和虚拟渲染生效。
7. 新建会议完成双浏览器验收，不要只复用升级前已经打开的页面。

检查服务：

```bash
docker compose ps mysql meeting-redis backend frontend
docker compose logs --tail=100 meeting-redis backend
```

检查 MySQL 表：

```sql
SHOW CREATE TABLE meeting_transcript_segment;

SELECT id, meeting_id, speaker_id, speaker_name,
       started_elapsed_seconds, elapsed_seconds, transcript_text
FROM meeting_transcript_segment
WHERE meeting_id = '<MEETING_ID>'
ORDER BY id ASC
LIMIT 20;
```

检查 Redis 热窗口时不要在文档或日志中输出密码。进入受控 Redis CLI 后可检查：

```text
XLEN meeting:{<MEETING_ID>}:transcripts
XRANGE meeting:{<MEETING_ID>}:transcripts - + COUNT 5
TTL meeting:{<MEETING_ID>}:transcripts
```

预期 TTL 在每次追加最终转录时刷新，MySQL 中的记录数不依赖 Redis TTL。

### 17.12 排障方法

#### 17.12.1 B 的计时仍从 `00:00` 开始

浏览器 DevTools → Network → WS → Messages，检查新连接最初是否收到：

```json
{"type":"meeting_state","elapsed_seconds":90}
```

按证据分类：

- 没有 `meeting_state`：backend 仍是旧版本，或 WebSocket 进入了错误路由。
- 有消息但 `elapsed_seconds=0`：服务端创建了新房间，检查是否多进程/多实例把同一会议分配到不同内存房间。
- 有正确的 `elapsed_seconds`，页面仍为零：frontend 仍是旧 bundle，或 `handleMeetingState()` 没有执行。
- 时间先正确后重新从零：检查组件是否又调用了旧的自增初始化逻辑，或重连状态被本地默认值覆盖。

#### 17.12.2 `meeting_state` 中没有历史

依次检查：

1. 之前的 ASR 消息是否为 `is_final=true`；中间结果不会进入历史。
2. MySQL 的 `meeting_transcript_segment` 是否有当前 `meeting_id` 记录。
3. `meeting_id` 是否完全一致，不能混用任务 ID、转录任务 ID 和会议 ID。
4. backend 日志是否出现数据库写入异常。
5. Redis 没有 key 时仍应回退 MySQL；如果没有回退，检查 backend 是否正确装配 `DatabaseTranscriptBackend`。

#### 17.12.3 重连后重复一条或顺序错误

检查 WS 消息中的 `cursor`：

- 同一条快照和广播必须使用同一个 cursor。
- 前端不能按 `text` 去重。
- cursor 应按数值部分排序，不能直接做字符串排序。
- 查看 `frontend/test/transcript-timeline.mjs` 是否通过。

#### 17.12.4 重连后仍缺少断线期间的一段

检查重连 URL 是否携带：

```text
last_cursor=<最后连续游标>
```

再检查 `meeting_state.history_mode`：

- `delta`：服务端认可该游标，`transcripts` 应从下一条开始。
- `recent`：游标失效或没有提供游标，服务端回退最近页。

如果 delta 的 `has_more=true`，前端必须继续调用 `/transcripts?after_cursor=...`。失败时不能把恢复游标越过缺口，否则下次重连仍会永久漏掉这段。

#### 17.12.5 历史很多时页面卡顿或向上加载跳动

检查：

- DOM 中是否只存在可视窗口附近的 `.transcript-line`，而不是全部记录。
- `ResizeObserver` 是否正常工作。
- prepend 旧页后是否按 `scrollHeight` 增量修正 `scrollTop`。
- `calculateVirtualWindow()` 是否使用实际测量行高和 prefix offsets。

### 17.13 回归测试

#### 后端共享状态和重连

`backend/test/test_realtime_meeting_repro.py` 覆盖：

- B 在会议第 90 秒加入时收到同一个 `started_at` 和约 90 秒的 `elapsed_seconds`。
- B 离开后重新加入仍收到已有最终转录。
- 提供 `last_cursor` 时只返回其后的 delta。
- 游标失效时回退最近历史。

#### 后端历史存储契约

`backend/test/test_transcript_history.py` 覆盖：

- 最近页保持时间顺序；
- `before` / `after` 排除边界记录；
- 数据库适配器重建后仍能恢复历史；
- 外部会议游标被拒绝；
- Redis miss、裁剪、重启后部分热缓存会回退完整历史；
- Redis TTL 会刷新；
- 会后格式化文本可以从持久记录重建。

Windows PowerShell：

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_transcript_history.py' -v
.\.venv\Scripts\python.exe -m unittest discover -s test -p 'test_realtime_meeting_repro.py' -v
```

Linux/macOS：

```bash
cd backend
./.venv/bin/python -m unittest discover -s test -p 'test_transcript_history.py' -v
./.venv/bin/python -m unittest discover -s test -p 'test_realtime_meeting_repro.py' -v
```

#### 前端时间线

`frontend/test/meeting-shared-state.mjs` 验证共享计时基线与快照幂等恢复。

`frontend/test/transcript-timeline.mjs` 验证：

- recent、delta 和实时消息按 cursor 去重并保持顺序；
- HTTP 恢复与同时到达的实时消息不会乱序；
- 10000 条记录时只计算可视窗口；
- 换行导致不同行高时 padding 仍正确。

运行：

```powershell
cd frontend
npm.cmd run test:realtime-meeting
npm.cmd run type-check
```

### 17.14 生产验收矩阵

至少使用 A、B 两个独立浏览器；为验证真正的重新进入，可让 B 刷新页面或返回 Dashboard 后再进入。

| 场景 | 预期计时 | 预期转录 |
|---|---|---|
| A 第一个进入 | 从约 `00:00` 开始 | 实时显示 A 的内容 |
| B 在第 90 秒加入 | 首屏约 `01:30` | 立即显示最近历史 |
| B 页面刷新 | 与 A 的时间基本一致 | 刷新前最终转录恢复 |
| B 短暂断网后自动重连 | 重连后重新校准，不归零 | 按 last_cursor 补齐缺失 delta |
| 快照边界上 A 正好完成一句话 | 不受影响 | 该句话只显示一次 |
| 历史超过 200 条 | 时间继续一致 | 先显示最近 200 条，向上滚动加载更早页 |
| Redis 暂时无缓存 | 时间继续一致 | 从 MySQL 恢复完整历史 |

允许不同浏览器显示相差约 1 秒，因为消息传输和整秒取整存在边界；不允许 B 从零开始或持续与 A 相差 90 秒。

### 17.15 已知边界和后续加固

- **会议共享时钟当前仍是活跃房间的进程内状态。** `MeetingRoom.started_at` 没有持久化到 Meeting 表。backend 进程重启后，已有 WebSocket 会断开，重新建立的房间会产生新起点；如果要求进程重启后仍保留原会议时钟，需要把首次实时开会时间持久化，并用原子“仅首次写入”语义恢复。
- **当前部署按单 worker 设计。** `participants`、WebSocket 和 `started_at` 都在 `MeetingManager` 内存中。不能仅增加 Uvicorn worker 数量就认为会议状态会自动共享；多 worker/多 backend 实例需要粘性路由或把房间时钟和信令所有权外置。
- **最终转录可跨进程恢复，但中间转录不会恢复。** 这是有意设计；中间结果会被后续 ASR 内容替换。
- **Redis 是有界热缓存。** 5000 条和 24 小时 TTL 不是数据保留策略，完整历史以 MySQL 为准。
- **首次页面只加载最近 200 条。** 更早内容需要向上滚动触发分页；这避免长会议阻塞首屏。
- **MySQL 写入位于最终广播关键路径。** 这样保证“看见的最终内容可以恢复”，但数据库高延迟也会延迟最终广播。后续如果改成异步 outbox，必须保留可恢复和严格顺序语义。
- **数据库自增 ID 是全局递增而非每会议从 1 开始。** cursor 只要求稳定、有序和可验证，不要求连续，也不应暴露为用户可理解的会议序号。
- **共享计时是 UI 会议时钟，不是媒体逐样本时钟。** 录音的精确时间线仍由第 16 章的 `MPC1 startSample` 协议负责。

---

## 18. MeetingRoom 长会议实时转录的增量恢复、Redis 分页与虚拟列表优化

> 本章记录第 17 章问题修复之后进行的长期性能优化。当前实现采用本章描述的数据边界：**会议进行期间最终转录完整保存在 Redis，Python 内存只保留最新 200 条，不逐条写入 MySQL；会议结束时才把 Redis 完整历史一次性写入 `Transcription.realtime_asr_text`。** 因此，本章方案取代第 17 章中“每条最终转录实时写 MySQL、Redis 只做热缓存”的旧方案。

### 18.1 优化起因

第 17 章首先解决了两个直接影响使用的问题：

1. 后加入用户的会议计时从 `00:00` 重新开始，没有使用同一场会议的共享起点。
2. 新加入或重新进入会议时，加入前已经产生的最终转录没有恢复。

初步恢复历史后，又出现了长会议场景下的性能风险。如果简单地在每次加入或重连时发送完整转录快照，会同时产生以下问题。

#### 18.1.1 服务端内存无限增长

原来的活跃会议房间使用普通 `list` 保存全部转录：

```python
transcript_history: list[dict]
```

会议持续数小时、多人持续发言时，这个列表会一直增长。每个会议都保留完整历史会增加 Python 进程内存占用，并延长复制快照和锁占用时间。

#### 18.1.2 新加入和重连传输压力持续增加

如果一场会议已经有数千条最终转录，新用户加入时发送完整数组，会导致：

- WebSocket 初始消息过大；
- JSON 序列化和反序列化耗时增加；
- 弱网用户入会明显变慢；
- 短暂断线也要重复下载已经拥有的内容；
- 快照传输期间更容易与新到达的实时消息发生竞态。

#### 18.1.3 前端一次渲染全部 DOM

即使服务端能够快速返回数千条消息，前端如果使用普通 `v-for` 一次创建全部转录节点，也会产生较高的布局、绘制和内存成本。文本长度不固定，换行后的节点高度也不同，长列表滚动会逐渐变卡。

#### 18.1.4 离开后内存历史不可依赖

用户离开后重新进入，甚至 backend 进程重启后，当前进程的会议内存都不能被当作完整历史来源。完整历史必须放在共享存储中，内存只能作为近期快速窗口。

### 18.2 最终确认的数据边界

本次优化明确了以下规则：

1. 只持久化 `is_final=true` 的最终转录；ASR 中间结果只实时广播。
2. 每条最终转录先写 Redis，Redis 成功后才广播给在线成员。
3. Redis 保存会议进行期间的完整最终转录。
4. Python 活跃房间内存使用有界队列，只保存最新 200 条。
5. 新加入用户只收到最近 200 条，并从列表底部开始阅读。
6. WebSocket 重连携带最后一个 `sequence`，优先只补断线期间的增量。
7. 更早历史通过 HTTP 按 `before_sequence` 每页最多读取 200 条。
8. 前端使用虚拟列表，只渲染视口附近的转录行。
9. 会议进行期间不把每条消息写入 MySQL。
10. 会议结束时从 Redis 读取完整历史，一次性写入 `Transcription.realtime_asr_text`。
11. 只有 MySQL 写入成功后才删除 Redis；读取或写入失败时保留 Redis。
12. Redis Key 默认保留 7 天并在每次最终转录写入时刷新 TTL，作为异常结束情况下的兜底清理机制。

整体数据流为：

```text
DashScope 最终转录
        │
        ▼
Redis Lua 原子追加并生成 sequence
        │
        ├── 写入失败：重试，最终失败则不广播
        │
        ▼
Python deque 保存最新 200 条
        │
        ▼
向在线成员实时广播
        │
        ├── 首次加入：Redis latest 200
        ├── 自动重连：Redis since(last_sequence)
        └── 上滑翻页：Redis before(before_sequence, 200)

会议结束
        │
        ▼
Redis all → 格式化完整历史 → MySQL realtime_asr_text
        │
        ├── MySQL 失败：保留 Redis
        └── MySQL 成功：删除 Redis
```

#### 18.2.1 新旧版本总体对比

为了避免把“最初故障版本”“第 17 章过渡设计”和“第 18 章当前实现”混为一谈，可以把演进过程分成三个阶段：

```text
最初故障版本
  Python 内存保存完整历史
  → 新加入/重进依赖当前进程内存
  → 会议结束后一次性写 MySQL

第 17 章过渡设计
  每条最终转录实时写 MySQL
  → Redis 只保存近期热窗口
  → MySQL 在会议进行期间就是完整事实来源

第 18 章当前实现
  每条最终转录实时写 Redis
  → Python 内存只保存最新 200 条
  → 会议结束时一次性写 MySQL
```

当前代码采用第三种方案。详细对比如下：

| 对比维度 | 最初故障版本 | 第 17 章过渡设计 | 第 18 章当前实现 |
|---|---|---|---|
| 会议进行期间的完整历史 | Python 房间内存 | MySQL 分段记录 | Redis Sorted Set |
| Python 内存 | 普通 `list`，随会议无限增长 | 仍需要近期窗口 | `deque(maxlen=200)`，固定上限 |
| Redis 定位 | 没有完整历史能力 | 最多约 5000 条的热缓存 | 保存会议进行期间全部最终转录 |
| MySQL 写入时机 | 会议结束时一次性写入 | 每条最终转录实时写入 | 会议结束时一次性写入 |
| 新用户加入 | 依赖当前进程已有内存，容易为空或全量发送 | 从 MySQL/Redis 查询最近页 | Redis 只返回最近 200 条 |
| 短断线重连 | 重新获取完整快照 | 根据 cursor 查询数据库或缓存 | 根据 `last_sequence` 只返回缺失增量 |
| 长断线恢复 | 快照越来越大 | cursor 前后分页 | 最新增量最多 200 条，sequence 缺口继续分页 |
| 更早历史 | 没有稳定分页边界 | `before_cursor` / `after_cursor` | `before_sequence`，每页最多 200 条 |
| 最终转录顺序 | Python 本地计数或到达顺序 | MySQL 自增 ID / cursor | Redis Lua 原子 `INCR` 生成 sequence |
| 多线程回调乱序 | 容易受线程完成顺序影响 | 数据库 ID 提供顺序 | 按 Redis sequence 重新排序内存窗口 |
| 重试幂等 | 没有可靠身份 | 依赖数据库写入设计 | UUID token + Redis Lua 去重 |
| 持久化与广播顺序 | 可能先广播、后保存 | MySQL 成功后广播 | Redis 成功后广播 |
| Redis 写入失败 | 不适用或只影响缓存 | 可回退 MySQL | 重试后仍失败则不广播最终消息 |
| MySQL 压力 | 会中低、结束时集中 | 每句都产生数据库写入 | 会中无逐句写入，结束时集中一次写入 |
| backend 重启后的转录恢复 | 当前进程内存丢失 | 可从 MySQL 恢复 | 活跃历史可从 Redis 恢复 |
| 首屏前端数据量 | 可能是全部 N 条 | 最近页 | 最多 200 条 |
| 前端 DOM | 普通列表可能创建全部节点 | 取决于页面实现 | 动态虚拟列表只渲染视口附近节点 |
| 会议结束后的最终存储 | `realtime_asr_text` | 分段表及后续聚合 | `Transcription.realtime_asr_text` |
| 主要代价 | 内存、传输和 DOM 随 N 增长 | MySQL 持续写压力、链路更复杂 | Redis 必须具备可靠持久化和足够容量 |

#### 18.2.2 关键复杂度变化

设一场会议已经产生 `N` 条最终转录，客户端断线期间新增 `D` 条，虚拟列表视口附近需要渲染 `V` 条，则关键开销变化为：

| 操作 | 旧版本 | 当前版本 |
|---|---:|---:|
| Python 单会议转录内存 | `O(N)` | `O(200)` |
| 新用户首屏传输 | `O(N)` | `O(min(N, 200))` |
| 短断线第一次增量传输 | `O(N)` | `O(min(D, 200))` |
| 单次向前分页 | 不支持或全量 | `O(min(剩余历史, 200))` |
| 首屏转录 DOM 数量 | `O(N)` | `O(V)` |
| Redis 会议中历史占用 | 无完整历史 | `O(N)` |
| MySQL 会议中写入次数 | 0 或每句一次，取决于过渡方案 | 0 |
| MySQL 会议结束写入次数 | 1 | 1 |

例如一场会议已经有 10000 条最终转录，某客户端只断线漏掉 20 条：

```text
旧全量恢复：
  重新传输约 10000 条
  页面可能重新处理或渲染大量已有内容

当前增量恢复：
  last_sequence 指向断线前最后一条
  首次只返回新增的约 20 条
  Python 房间内存始终最多 200 条
  Redis 继续保存完整 10000 条，供分页和会后落库
```

如果是第一次加入，同样的 10000 条历史只发送最近 200 条。用户确实上滑时，才继续按 200 条一页读取，因此成本从“进入会议时一次性支付”改为“按用户实际阅读需求分摊”。

#### 18.2.3 新版本没有消除的成本

当前方案不是把完整历史凭空消除，而是把不同成本放到了更适合的位置：

- 完整历史从 Python 进程内存转移到 Redis；
- 首屏全量传输改为按需分页；
- 全量 DOM 改为虚拟 DOM 窗口；
- 会中逐句 MySQL 写入改为会议结束时一次性迁移；
- 本地 sequence 改为 Redis 原子 sequence；
- Redis 成为会中事实来源，因此必须配置持久化、高可用和容量监控；
- 会议结束时仍需要读取完整历史，极端超长会议未来可能需要流式读取或分块归档。

也就是说，新版本优化的是**活跃会议关键路径、首屏延迟和浏览器渲染成本**，并通过明确的 Redis → MySQL 交接边界保证数据一致性，而不是简单删除完整历史。

### 18.3 Redis 完整历史设计

实现文件：

```text
backend/services/transcript_history_store.py
```

`TranscriptHistoryStore` 是会议业务与 Redis 之间的存储边界。会议管理器不直接拼接 Redis Key，也不直接编写 ZSET 查询。

#### 18.3.1 Redis Key

每场会议使用三个 Key：

```text
meeting:transcripts:{<meeting_id>}:sequence
meeting:transcripts:{<meeting_id>}:history
meeting:transcripts:{<meeting_id>}:dedupe
```

| Key | 类型 | 作用 |
|---|---|---|
| `sequence` | String | 为会议内最终转录生成单调递增序号 |
| `history` | Sorted Set | 保存完整结构化转录，score 等于 sequence |
| `dedupe` | Hash | 保存一次逻辑追加的幂等令牌及其 sequence |

Key 中的 `{<meeting_id>}` 是 Redis Cluster Hash Tag。三个 Key 会落到同一个 cluster slot，使 Lua 脚本可以原子操作它们。

#### 18.3.2 结构化消息

Redis 保存 JSON，而不是已经格式化的显示字符串：

```json
{
  "type": "transcript",
  "sequence": 125,
  "speaker_id": 8,
  "speaker_name": "张三",
  "text": "这是最终识别文本",
  "is_final": true,
  "speech_start_seconds": 90.5,
  "elapsed_seconds": 94
}
```

保留结构化字段的原因是：

- `sequence` 可用于排序、去重和分页；
- 前端不需要解析字符串；
- 会议结束时仍能生成原有的 `realtime_asr_text` 格式；
- 后续如果增加检索、导出或按说话人过滤，不需要迁移字符串协议。

#### 18.3.3 Lua 原子追加

一次最终转录追加在 Lua 中完成：

```text
HGET dedupe <append_token>
    ├── 已存在：按原 sequence 返回之前的 ZSET 记录
    └── 不存在：
          INCR sequence
          → 把 sequence 写入消息 JSON
          → ZADD history <sequence> <json>
          → HSET dedupe <append_token> <sequence>
          → 刷新三个 Key 的 TTL
          → 返回保存后的 JSON
```

这保证了“分配 sequence”和“保存历史”不可被其他线程或进程插入，所有客户端看到的顺序都以 Redis 返回的 sequence 为准。

#### 18.3.4 模糊超时下的幂等重试

Redis 调用失败不一定表示命令没有执行。例如：

```text
Redis 已提交成功
→ 网络在返回响应前中断
→ backend 收到 TimeoutError
→ backend 重试
```

如果重试直接再次执行 `INCR + ZADD`，同一句话会保存两次。为此，`append_final()` 在进入重试循环前生成一次 UUID `append_token`，同一次逻辑追加的所有重试复用该令牌。

默认重试参数：

```python
retry_attempts = 3
retry_delays = (0.05, 0.2)
```

即第一次失败后等待 50ms，第二次失败后等待 200ms，第三次仍失败时向上传播异常。

`dedupe` Hash 只保存 token 到 sequence 的映射，不复制正文，避免为幂等性额外保存一份完整转录文本。

#### 18.3.5 读取方法

存储层提供以下查询：

| 方法 | 用途 | 最大返回量 |
|---|---|---|
| `latest(meeting_id)` | 新加入时读取最近历史 | 200 |
| `since(meeting_id, after_sequence)` | 重连后读取缺失增量 | 200 |
| `before(meeting_id, before_sequence)` | 上滑读取更早历史 | 200 |
| `all(meeting_id)` | 会议结束时读取完整历史 | 不限制 |
| `all_formatted(meeting_id)` | 生成 MySQL 原有文本行 | 不限制 |

`before()` 和 `since()` 内部多读取一条，用于计算 `has_more`，对外仍只返回配置的页大小。

例如会议已有 450 条：

```text
before_sequence=251, limit=200
→ 返回 sequence 51～250
→ has_more=true
```

如果重连客户端最后拥有 sequence 248：

```text
since(after_sequence=248)
→ 需要恢复 202 条
→ 单次只返回最新的 sequence 251～450
→ has_more=true
```

前端由 sequence 检测到 `249～250` 的缺口后，再通过向前分页补齐。

#### 18.3.6 TTL 和删除

默认 TTL：

```text
7 × 24 × 3600 秒
```

每次写入最终转录时刷新三个 Key 的 TTL。读取不会刷新 TTL。正常会议结束后会主动删除三个 Key；TTL 用于异常退出或结束流程未完成时的最终兜底清理。

### 18.4 Python 内存窗口改为有界队列

实现文件：

```text
backend/services/meeting_service.py
```

活跃房间增加统一常量：

```python
TRANSCRIPT_MEMORY_WINDOW = 200
```

历史容器改为：

```python
transcript_history: deque[dict] = field(
    default_factory=lambda: deque(maxlen=TRANSCRIPT_MEMORY_WINDOW)
)
```

当第 201 条进入时，`deque` 自动移除最旧的一条。因此：

- Redis 中仍然有完整 201 条；
- Python 内存中只保留 sequence 2～201；
- 无需使用代价较高的 `list.pop(0)`；
- 单个活跃会议的转录内存有明确上限。

旧的以下字段和方法已经删除：

```text
MeetingRoom.transcript_lines
MeetingRoom.next_transcript_sequence
MeetingManager.add_transcript_line()
MeetingManager.get_transcript_lines()
```

sequence 不再由某个 Python 进程生成，而由 Redis 生成，所以 backend 重启或多个回调线程并发时仍有统一顺序。

### 18.5 最终转录先持久化再广播

涉及文件：

```text
backend/services/meeting_callback.py
backend/services/meeting_service.py
```

DashScope 最终识别事件为：

```text
conversation.item.input_audio_transcription.completed
```

回调先计算：

```python
end_elapsed = time.time() - room_started_at
start_elapsed = speech_start_elapsed or end_elapsed
```

然后把起止时间传给 `MeetingManager.broadcast_transcript()`。

最终消息的执行顺序是：

1. 在会议锁内确认消息来自该用户当前有效的 WebSocket，拒绝旧连接迟到回调。
2. 计算 `elapsed_seconds` 和 `speech_start_seconds`。
3. 释放会议锁，避免 Redis 网络 I/O 长时间阻塞房间操作。
4. 调用 `TranscriptHistoryStore.append_final()`。
5. Redis 返回包含 sequence 的权威消息。
6. 重新取得会议锁，确认房间仍存在且没有进入 ending 状态。
7. 把消息加入 `deque(maxlen=200)`。
8. 向当前在线参与者广播。

如果 Redis 经过重试仍写入失败，最终消息不会广播：

```text
Redis 写入失败
→ 记录异常日志
→ return False
→ 不进入内存历史
→ 不向前端广播最终结果
```

这是“一致性优先”的选择。否则在线用户可能看见一条消息，但重进后 Redis 无法恢复它。

ASR 中间结果继续直接广播，但不会进入 Redis、内存历史或 MySQL。中间结果可能被识别服务反复修改，不适合作为可恢复历史。

#### 18.5.1 并发回调顺序

不同用户的 ASR 回调可能在不同线程中运行。Redis 分配 sequence 后，线程重新取得 Python 会议锁的顺序不一定和 sequence 一致。

因此每次加入最终消息后，内存窗口按 sequence 排序，并再次截取最新 200 条：

```python
ordered = sorted(
    room.transcript_history,
    key=lambda item: item.get("sequence", 0),
)
```

最终顺序以 Redis sequence 为准，而不是以线程完成顺序为准。

### 18.6 新加入和重连恢复

实现文件：

```text
backend/services/meeting_service.py
backend/app/api/v1/meeting.py
```

#### 18.6.1 首次加入

客户端第一次建立 WebSocket 时没有 `last_sequence`。服务端调用：

```python
history_store.latest(meeting_id)
```

`meeting_state` 示例：

```json
{
  "type": "meeting_state",
  "started_at": 1723456789.0,
  "elapsed_seconds": 5400,
  "transcripts": [
    {"sequence": 801, "text": "..."},
    {"sequence": 802, "text": "..."}
  ],
  "has_more_transcripts": true
}
```

`elapsed_seconds` 使用会议房间统一的 `started_at` 计算，所以后加入用户不会从零开始计时。

如果返回的第一条 sequence 大于 1，则 `has_more_transcripts=true`，表示前面还有历史页。

#### 18.6.2 WebSocket 自动重连

WebSocket 接口增加可选参数：

```text
last_sequence >= 0
```

例如：

```text
/api/v1/meeting/ws/realtime
  ?meeting_id=<MEETING_ID>
  &token=<TOKEN>
  &last_sequence=350
```

服务端调用：

```python
history_store.since(
    meeting_id,
    after_sequence=350,
)
```

如果 Redis 最新为 370，只发送 sequence 351～370。客户端已经拥有的 1～350 不会重复传输。

如果断线期间超过 200 条，只返回缺失范围中最新的 200 条并设置 `has_more_transcripts=true`。前端通过 sequence 检测中间缺口，再使用 HTTP 历史接口继续向前补齐。

#### 18.6.3 快照与实时广播竞态

WebSocket 连接先注册到会议房间，再读取 `meeting_state`。快照边界上新产生的最终转录可能：

- 出现在快照中；
- 通过实时广播到达；
- 极端情况下在两个通道中都到达。

服务端 sequence 和前端按 sequence 幂等合并共同解决这一竞态，不能再按文本内容去重，因为两句合法发言可能拥有完全相同的文本。

#### 18.6.4 Redis 读取失败回退

加入或重连读取 Redis 失败时，服务端记录异常并回退当前进程内存中的最新 200 条，使一次临时 Redis 故障不直接阻止用户进入会议。

这个回退只能提供近期窗口，不能代替 Redis 完整历史。Redis 恢复后，后续分页和重连仍以 Redis 为准。

### 18.7 更早历史分页接口

接口：

```http
GET /api/v1/meeting/{meeting_id}/transcripts
    ?before_sequence=<SEQUENCE>
    &limit=200
```

参数限制：

| 参数 | 限制 | 含义 |
|---|---|---|
| `before_sequence` | `>= 1`，必填 | 读取该序号之前的内容 |
| `limit` | `1～200`，默认 200 | 单页大小 |

响应：

```json
{
  "status_code": 200,
  "data": {
    "items": [
      {"sequence": 51, "text": "..."},
      {"sequence": 250, "text": "..."}
    ],
    "has_more": true
  }
}
```

接口先通过 `MeetingDao.get_by_id()` 验证当前用户属于该会议，并要求会议仍为 `ACTIVE`，避免通过猜测 meeting ID 越权读取实时会议内容。

当前 Redis 客户端是同步接口，因此 FastAPI 路由使用：

```python
await asyncio.to_thread(...)
```

避免同步 Redis I/O 阻塞事件循环。

### 18.8 前端默认置底和虚拟列表

涉及文件：

```text
frontend/src/views/MeetingRoomView.vue
frontend/src/utils/meetingRealtime.ts
frontend/src/api/modules/meeting.ts
frontend/src/api/types.ts
```

#### 18.8.1 第一次恢复后置底

第一次收到 `meeting_state` 后，前端合并最终转录，并在下一次 DOM 更新后执行：

```text
scrollToItem(lastIndex, "end")
```

用户进入会议时首先看到时间最近的消息，而不是历史窗口中最旧的一条。

如果用户仍在底部，新到达的实时消息会继续自动跟随。如果用户已经上滑阅读历史，则不强制拉回底部。

#### 18.8.2 上滑分页

当虚拟列表的 `scrollOffset <= 80` 时触发加载：

```text
优先找到当前 sequence 的第一个中间缺口
→ 否则使用当前最早 sequence
→ 请求 before_sequence 之前的 200 条
→ 按 sequence 合并和去重
```

这既支持普通的“从最近页逐步向前翻”，也支持长时间断线后补齐中间缺口。

#### 18.8.3 保持阅读位置

向数组头部插入旧消息会改变滚动内容总高度。如果不修正 offset，用户看到的内容会突然跳走。

当前实现只统计真正插入在原第一条消息之前的新行，并计算：

```text
新 offset = 旧 offset + 新增前置行的估算高度总和
```

补“中间缺口”时，不会把插入到列表中部的行错误计入前置高度，避免视口被推得过远。

#### 18.8.4 虚拟渲染

转录区使用 Element Plus `DynamicSizeList`：

- `total` 等于当前已加载的最终转录加实时中间转录数量；
- `cache=5`，只渲染视口附近少量额外行；
- 根据文本长度和可用宽度估算动态行高；
- `ResizeObserver` 监听转录视口大小，宽度显著变化时重建尺寸缓存；
- 完整消息仍保留在前端数组中，但不会全部变成 DOM 节点。

分页降低网络和单次合并压力，虚拟列表降低 DOM、布局和绘制压力，两者需要同时存在。

### 18.9 会议结束时一次性写 MySQL

实现文件：

```text
backend/app/api/v1/meeting.py
```

旧流程依赖内存完整列表，必须在 `end_meeting()` 移除房间之前读取历史。现在完整历史位于 Redis，所以结束流程调整为：

```text
广播 meeting_ended
→ 关闭 WebSocket、收集录音并移除内存房间
→ 从 Redis 读取完整最终转录
→ 转换为 realtime_asr_text 原有格式
→ TranscriptionDao.add() 写入 MySQL
→ MySQL 成功后删除 Redis
```

格式化结果保持现有字段兼容性：

```text
[01:01 ~ 01:05] [A]: 第一项结论
[61:01 ~ 61:05] [B]: 第二项结论
```

无论会议是否需要生成纪要，`Transcription` 都会接收完整的 `realtime_asr_text`：

- 不生成纪要时，状态直接设为 `COMPLETE`；
- 生成纪要时，状态设为 `PENDING`，随后提交 Celery 任务。

会议进行期间不会为每条实时转录写 MySQL，避免长会议产生持续数据库写压力。

#### 18.9.1 Redis 读取失败

```text
Redis all 读取失败
→ 异常向上传播
→ 不写入空的 MySQL 记录
→ 不删除 Redis
```

不能捕获异常后返回空列表，否则会把一次临时 Redis 故障误判为“本场会议没有转录”。

#### 18.9.2 MySQL 写入失败

```text
Redis 读取成功
→ TranscriptionDao.add() 失败
→ 不执行 Redis delete
```

完整历史继续保留在 Redis 中，方便后续重试或人工恢复。

#### 18.9.3 MySQL 写入成功

```text
Redis 读取成功
→ MySQL 写入成功
→ 删除 sequence、history、dedupe 三个 Key
```

删除时机体现“数据库接管成功后再清理临时存储”的原则。

### 18.10 性能变化

| 场景 | 优化前风险 | 优化后行为 |
|---|---|---|
| Python 活跃房间内存 | 随会议历史无限增长 | 每个会议最多缓存 200 条最终转录 |
| 新用户加入 | 发送全量历史 | 只发送最近 200 条 |
| 短暂断线 | 重发全部历史 | 只发送 `last_sequence` 之后的增量 |
| 长时间断线 | 可能一次发送巨大消息 | 单次最多 200 条，缺口按页补齐 |
| 查看更早内容 | 首屏携带全部历史 | 用户上滑时每页读取 200 条 |
| 浏览器 DOM | 已加载多少就渲染多少 | 只渲染虚拟列表视口附近节点 |
| 活跃会议 MySQL 写入 | 每句一次写入 | 会议结束时一次写入完整数组 |

需要注意，前端已加载数组本身会随着用户不断上翻而增长；虚拟列表限制的是 DOM 数量和渲染成本，不是把已经加载的 JavaScript 数据再次裁剪到 200 条。这样用户上翻后仍能在当前页面中顺畅返回刚看过的内容。

### 18.11 排障方法

#### 18.11.1 新加入仍然没有最近 200 条

依次检查：

1. ASR 返回的是否为 `conversation.item.input_audio_transcription.completed`；中间结果不会保存。
2. backend 日志是否出现“最终转录写入 Redis 失败”。
3. WebSocket 第一批消息中是否有 `type=meeting_state`。
4. `meeting_state.transcripts` 是否为空。
5. Redis 中当前会议的 `history` ZSET 是否存在。
6. backend 是否已经装配 `TranscriptHistoryStore(redis_client)`。

受控环境中可检查：

```text
ZCARD meeting:transcripts:{<MEETING_ID>}:history
ZRANGE meeting:transcripts:{<MEETING_ID>}:history -3 -1
TTL meeting:transcripts:{<MEETING_ID>}:history
```

不要把 Redis 密码、完整敏感转录或 token 输出到公共日志。

#### 18.11.2 重连后重复消息

检查：

- 重连 URL 是否携带当前最大的 `last_sequence`；
- 快照和实时广播中的同一条记录是否拥有相同 sequence；
- 前端是否通过 `mergeTranscriptHistory()` 按 sequence 去重；
- Redis 是否发生过模糊超时，幂等 token 测试是否仍通过。

不能按 `text` 去重，因为用户可能合法地重复说相同内容。

#### 18.11.3 重连后缺少中间一段历史

如果本地最后一条是 100，恢复页从 301 开始，说明断线期间超过 200 条。检查：

1. `meeting_state.has_more_transcripts` 是否为 `true`。
2. 前端 `findFirstTranscriptGap()` 是否识别到 sequence 301 前的缺口。
3. 是否调用 `/transcripts?before_sequence=301&limit=200`。
4. 返回页合并后是否继续检查剩余缺口。
5. 没有补齐前，不要因为一次空增量快照错误清除已有的 `hasMoreTranscripts` 状态。

#### 18.11.4 上滑加载后视口跳动

检查：

- 保存的是否为加载前虚拟列表 `scrollOffset`；
- 只统计插入在原第一条之前的新行；
- 中间缺口中的新行不能全部计入 prepend 高度；
- 列表宽度变化后是否刷新虚拟列表尺寸缓存；
- 行高估算是否和当前 CSS 文本宽度、字号接近。

#### 18.11.5 会议结束后 MySQL 没有完整历史

检查结束顺序：

```text
Redis read
→ TranscriptionDao.add
→ Redis delete
```

再检查：

1. Redis 读取是否抛出异常；
2. `TranscriptionDao.add()` 是否成功；
3. `realtime_asr_text` 是否是完整列表；
4. 是否在 MySQL 成功前错误删除了 Redis；
5. Redis Key 是否因会议超过 7 天且长时间没有最终转录而过期。

### 18.12 测试与验证

#### 18.12.1 Redis 存储契约

测试文件：

```text
backend/test/test_transcript_history_store.py
```

覆盖：

- 临时 Redis 故障重试；
- Redis 已提交但响应丢失时不重复追加；
- Redis 保存完整历史，latest 只返回最近 200 条；
- `before` 向前分页顺序和 `has_more`；
- `since` 的短断线和长断线恢复；
- 会议结束格式化完整 MySQL 内容；
- 成功落库后的 Key 清理。

#### 18.12.2 MeetingManager 内存和顺序

测试文件：

```text
backend/test/test_meeting_manager_reconnect.py
```

覆盖：

- 第 201 条进入后内存窗口只保留 sequence 2～201；
- Redis 仍保留完整 201 条；
- 并发回调按 Redis sequence 排序；
- 新进程内存为空时从 Redis 恢复最新窗口。

#### 18.12.3 加入、重连、分页和结束会议

测试文件：

```text
backend/test/test_realtime_meeting_repro.py
```

覆盖：

- 后加入用户收到共享会议时间和已有最终转录；
- 重新加入后恢复历史；
- 携带 `last_sequence` 时只返回缺失增量；
- HTTP 分页正确传递 `before_sequence` 和 `limit`；
- 结束会议先读取 Redis、再写 MySQL、最后删除 Redis；
- MySQL 失败时保留 Redis；
- Redis 读取失败时不写空 MySQL；
- 最终转录保存正确的发言开始时间。

Windows PowerShell：

```powershell
backend\.venv\Scripts\python.exe -m unittest `
  backend.test.test_transcript_history_store `
  backend.test.test_meeting_manager_reconnect `
  backend.test.test_realtime_meeting_repro

cd frontend
npm.cmd run test:realtime-meeting
npm.cmd run type-check
npm.cmd run build
```

### 18.13 生产验收矩阵

| 场景 | 预期结果 |
|---|---|
| A 第一个进入会议 | 会议时间从约 `00:00` 开始，最终转录写入 Redis |
| B 在第 90 秒进入 | 时间约为 `01:30`，显示最近最多 200 条并自动置底 |
| B 短暂断网后重连 | URL 带 `last_sequence`，只补断线期间的增量 |
| B 长时间断网且缺失超过 200 条 | 先收到最新 200 条，随后上滑补齐中间缺口 |
| 历史超过 200 条 | Python 内存仍为 200 条，Redis ZSET 数量继续增长 |
| 用户上滑查看历史 | 每次加载最多 200 条，当前阅读位置不明显跳动 |
| 新实时消息到达且用户在底部 | 列表自动跟随到最新消息 |
| 新实时消息到达且用户在阅读旧历史 | 不强制把用户拉回底部 |
| Redis 短暂写入失败后恢复 | 同一最终转录只保存一次、只分配一个 sequence |
| MySQL 结束落库失败 | Redis 完整历史仍然存在 |
| MySQL 结束落库成功 | `realtime_asr_text` 完整，Redis 三个 Key 被删除 |

### 18.14 已知边界和后续加固

- **Redis 是会议进行期间完整最终转录的事实来源。** 生产 Redis 应配置合适的 AOF/RDB、备份和高可用。如果 Redis 发生不可恢复的数据丢失，会议结束前 MySQL 还没有逐条副本。
- **7 天 TTL 是异常数据清理上限，不是永久保留策略。** 正常会议会在结束落库成功后立即清理 Redis。
- **共享会议时钟仍在 `MeetingManager` 进程内。** 转录可以从 Redis 跨进程恢复，但 `started_at`、WebSocket、参与者连接和录音句柄仍需要单 worker、粘性路由或后续外置房间状态。
- **只恢复最终转录。** 断线前的中间转录有意丢弃，后续最终结果或新中间结果会重新建立正确显示。
- **前端虚拟列表使用估算动态行高。** 极端长文本或特殊字体下如果出现轻微滚动偏差，可进一步接入实际行高测量缓存。
- **会议结束是 Redis 到 MySQL 的一次性迁移。** 如果未来转录规模大到单次 `ZRANGE 0 -1` 和单字段写入也成为瓶颈，应改为流式读取、压缩归档或分段表，但必须保留“成功接管后再删除 Redis”的事务边界。

## 19. Meeting 工作流执行缓慢与分析链路优化

本章记录 Meeting 工作流从“由大模型决定是否调用 ASR、同步等待文件识别、并行生成三份自由文本结果”调整为“显式准备转录、确定性 LangGraph、短会单次结构化分析、长会 Map–Reduce、分析后异步索引”的完整过程。

本次优化有两个同时成立的目标：

1. 缩短会议结束后用户等待纪要的时间，特别是已经拥有实时转录的 MeetingRoom。
2. 保留 `MeetingAgent(BaseAgent)` 的 LangGraph，使后续仍可增加审核、说话人归一化、质量评估、敏感信息处理等节点。

优化不是简单删除 LangGraph，而是把不确定的 LLM 工具循环改为确定性业务路由，把 LangGraph 留在真正需要扩展和编排的分析阶段。

### 19.1 优化前的故障现象

#### 19.1.1 实时会议已经有文字，结束时仍然重新识别音频

MeetingRoom 在会议进行期间已经通过实时 ASR 产生最终转录，并在结束时写入 `Transcription.realtime_asr_text`。旧的结束流程却仍然执行：

```text
结束会议
→ ffmpeg 合并 PCM
→ 上传 MP3 到 OSS
→ transcription(public_url, task_id)
→ MeetingAgent.run(public_url)
→ 大模型决定调用 ASR 工具
→ DashScope 再次识别整份音频
→ 生成会议纪要
```

这意味着用户已经等待过实时 ASR，结束会议后又需要等待音频合并、上传和完整文件 ASR。`realtime_asr_text` 虽然已经存在，却没有成为分析主输入。

#### 19.1.2 文件 ASR 的等待时间长期占用 Celery worker

旧版 `DashScopeASRService.transcribe()` 依次执行：

```text
Transcription.async_call()
→ Transcription.wait()
→ 供应商任务结束后返回
```

文件 ASR 本质上是远端长任务。Celery worker 在 `wait()` 期间不做有效计算，却一直被当前任务占用。单 worker 部署时，后续会议任务、知识库任务和归档任务都可能排队。

#### 19.1.3 LLM 被用于可以由代码确定的流程选择

旧版 MeetingAgent 首先把 ASR 工具绑定到模型：

```text
START
→ llm_call
→ 如果模型输出 tool_calls：tool_node 执行 ASR
→ llm_call 再次处理工具结果
→ summary / get_action / theme_segmentation
→ END
```

音频 URL 是否需要 ASR、实时转录是否已经存在，这些都是请求中可以直接判断的事实，不需要消耗一次 LLM 调用来决定。LLM 工具选择还会引入以下不确定性：

- 模型可能没有按照预期调用工具。
- 工具调用参数依赖模型生成。
- 工具循环次数不是稳定常数。
- ASR、文本处理和业务路由混在同一图状态中，难以单独测试。

#### 19.1.4 同一份完整会议文本被重复送入多个模型节点

旧工作流在完成纠错处理后，将内容分别送入：

- `summary`：生成总结。
- `get_action`：提取行动项。
- `theme_segmentation`：生成主题分段。

三个节点虽然可以并行，但仍会重复传输和读取大段完整会议文本。对于短会议，三次专用调用的调度、输入 token 和输出格式解析成本没有必要；对于长会议，直接把整场会议分别交给三个节点还可能接近模型上下文上限。

#### 19.1.5 分析成功和向量索引共用一个失败边界

旧 `transcription` 任务在分析成功后立即同步执行向量写入。这样会产生错误语义：

```text
会议纪要已经生成并写入
→ 向量库暂时故障
→ 外层任务捕获异常
→ Transcription / Meeting 可能又被标记为 ERROR
```

向量索引是可重试的派生数据，不应该撤销已经可供用户查看的会议纪要。

#### 19.1.6 音频归档阻塞实时会议分析入口

旧 `_execute_end_meeting()` 必须先完成 ffmpeg 合并和 OSS 上传，才创建转录任务并提交分析。即使实时文本已经完整，纪要任务也要等待音频归档完成。

#### 19.1.7 输入和输出缺少明确契约

旧图主要依赖 `messages`、`result` 和松散字典：

- 节点通过列表位置获取 ASR 结果。
- 多个结果字典在结束时使用 `dict.update()` 合并。
- 主题、行动项和总结主要是自由文本。
- 无法从方法签名看出当前输入是实时转录、文件 URL，还是已经完成的文件转录。

这使错误输入可能在工作流内部才暴露，也使单元测试必须了解节点实现细节。

### 19.2 根因结论

本次性能问题不是某一个模型“太慢”，而是关键路径包含了不应该串行执行的工作：

| 问题 | 直接原因 | 更深层设计问题 |
|---|---|---|
| 实时会议结束后等待很久 | 再次合并、上传并执行文件 ASR | 没有区分实时转录和上传文件两种输入来源 |
| Celery 吞吐低 | worker 同步等待远端 ASR | 把远端长任务当成本地同步函数 |
| LLM 调用次数多 | 工具选择、文本处理、三路结果分别调用 | 让 LLM 承担确定性编排，并重复读取完整输入 |
| 长会议不稳定 | 整场文本直接进入多个节点 | 没有长度路由和分块策略 |
| 分析完成后仍可能显示失败 | 索引和分析共用异常边界 | 主结果与派生数据没有解耦 |
| 代码难测试和扩展 | 状态为松散消息和字典 | 缺少类型化边界和依赖注入接口 |

因此最佳方案不是只替换一个更快模型，而是同时缩短关键路径、明确数据所有权、减少重复模型工作并隔离可恢复任务。

### 19.3 优化原则和约束

实现时采用以下原则：

1. **实时转录优先复用。** 已经存在最终转录时禁止再次执行文件 ASR。
2. **文件 URL 只属于 ASR 阶段。** ASR 完成并形成转录后，后续分析不再需要 `public_url`。
3. **调用方显式构造请求。** `MeetingProcessingService.process()` 不根据数据库字段猜测输入来源。
4. **短会议走最短路径。** 不为短会议支付 Map–Reduce 调度成本。
5. **长会议保留证据再归并。** Map 阶段提取局部证据，Reduce 阶段形成全局结论。
6. **保留 LangGraph。** 业务流程仍通过节点和边表达，方便后续扩展。
7. **分析结果先可用。** 音频归档和向量索引不阻塞纪要完成。
8. **异步任务可重试。** 供应商任务 ID 和向量文档 ID 必须稳定，避免重复提交或重复数据。
9. **保持 API 兼容。** 新增结构化字段，同时继续输出旧前端使用的 `summary`、`action` 和 `theme_segmentation`。

### 19.4 新旧总体流程

#### 19.4.1 旧版实时会议流程

```text
MeetingRoom 最终转录
        │
        ├─ 已保存 realtime_asr_text，但分析阶段未使用
        ▼
同步合并 PCM → 上传 OSS → public_url
        ▼
MeetingAgent LLM 工具循环
        ▼
文件 ASR 同步等待
        ▼
纠错/润色 LLM
        ▼
summary / action / theme 三路 LLM
        ▼
写数据库 → 同步写向量库 → 完成
```

#### 19.4.2 新版实时会议流程

```text
MeetingRoom 最终转录
        ▼
写入 Transcription.realtime_asr_text
        ├──────────────────────────────┐
        ▼                              ▼
transcription Celery              archive_meeting_audio Celery
        ▼                              ▼
from_realtime()                  ffmpeg 合并 → OSS → 写 file_url
        ▼
MeetingAgent LangGraph（不调用 ASR）
        ▼
短会单次分析 / 长会 Map–Reduce
        ▼
写分析结果并标记会议完成
        ▼
index_meeting_vectors Celery
```

实时会议的用户可见关键路径不再包含音频合并、OSS 上传、文件 ASR和向量索引。

#### 19.4.3 新版上传文件流程

```text
transcription(public_url, task_id)
        ▼
submit_meeting_file_asr：只提交一次
        ▼
保存 provider_task_id，当前 Celery 任务返回
        ▼
poll_meeting_file_asr：每次只查询一次
        ├─ PENDING / RUNNING → 5 秒后重新调度
        ├─ SUCCEEDED → 格式化转录 → from_transcript()
        ├─ FAILED / CANCELED / UNKNOWN → 标记失败
        └─ 未支持状态 / 超时 → 明确失败
        ▼
MeetingProcessingService.process(request=...)
        ▼
MeetingAgent 分析 → 持久化 → 异步向量索引
```

上传文件仍然必须等待供应商完成 ASR，但等待期间不再长期占用一个 Celery worker。

### 19.5 详细优化方法

#### 19.5.1 使用类型化 `MeetingAnalysisRequest` 表达输入来源

新增 `MeetingAnalysisRequest`，使用 `source` 区分三种输入：

| source | 使用场景 | 必需数据 | 是否需要文件 ASR |
|---|---|---|---|
| `realtime` | MeetingRoom 已完成实时转录 | `sentences_with_time` | 否 |
| `transcript` | 上传文件 ASR 已完成 | `sentences_with_time`、`complete_text` | 否 |
| `file` | 旧版直接调用兼容入口 | `public_url` | 是 |

Pydantic validator 在进入图之前验证输入，避免运行到某个节点才发现 URL 或转录缺失。

`MeetingProcessingService.process()` 的 `request` 现在是必填参数：

```python
service.process(
    task_id,
    request=MeetingAnalysisRequest.from_realtime(task.realtime_asr_text),
)
```

这样输入来源由最了解上下文的调用方决定。Service 只负责分析、持久化和后续任务编排，不再执行以下隐式推断：

```python
if request is None:
    request = MeetingAnalysisRequest.from_realtime(...)
```

#### 19.5.2 分离展示文本和会议原文

实时转录行通常包含展示元数据：

```text
[00:00 ~ 00:05] [张三]: 我建议周五发布。
```

`sentences_with_time` 用于前端展示和证据定位，不能直接拼接成所谓的完整会议原文。新版 `from_realtime()` 在调用方没有提供 `complete_text` 时，先移除时间和说话人展示前缀：

```text
我建议周五发布。
```

再使用换行拼接纯发言内容。对于文件 ASR，`from_transcript()` 直接接收 Formatter 产生的原始 `complete_text`，不从格式化展示行反向重建。

如果某条实时文本不符合预期格式，当前实现保留整行作为回退，避免静默丢失内容。

#### 19.5.3 保留 LangGraph，但移除 LLM 工具选择循环

新版图为：

```text
START → acquire_transcript
              │
              ├─ 短/中会议 → analyse_transcript → END
              │
              └─ 长会议 → map_chunk × N
                                  │
                                  ▼
                           reduce_analysis → END
```

各节点职责如下：

| 节点/路由 | 作用 |
|---|---|
| `acquire_transcript` | 将实时转录、已完成文件转录或兼容文件入口统一为图状态 |
| `_route_analysis` | 根据分析文本字符数选择单次分析或 Map–Reduce |
| `analyse_transcript` | 短/中会议一次生成完整结构化分析 |
| `map_chunk` | 长会议每个分块提取局部事实、决定、行动项候选、争议和主题标记 |
| `reduce_analysis` | 按原始顺序合并分块证据、去重并形成全局结论 |

保留 LangGraph 的价值在于后续可以在明确位置加入节点，例如：

```text
acquire_transcript
→ normalize_speakers
→ redact_sensitive_data
→ route_analysis
→ quality_review
→ END
```

#### 19.5.4 短会议使用一次结构化模型调用

当所有 `analysis_segments` 的字符数不超过 `meeting_chunk_character_limit` 时，图直接进入 `analyse_transcript`。

模型通过 `with_structured_output()` 输出 `StructuredMeetingAnalysis`：

- `summary`
- `action_items`
- `themes`
- `uncertainties`

主题包含 `start_segment_id` 和 `end_segment_id`，使结果可以回溯原始转录。结构化输出替代三个自由文本节点的松散合并，减少调用和解析成本。

#### 19.5.5 长会议使用有重叠的 Map–Reduce

每条转录先补充稳定的 `[seg-N]` 编号。`_chunk_transcript()` 沿完整转录片段边界累加字符数，达到限制后开始新分块，不会从一句话中间切断。

相邻块通过 `meeting_chunk_overlap_segments` 保留少量重叠：

```text
chunk-0：seg-1、seg-2、seg-3
chunk-1：              seg-3、seg-4、seg-5
```

重叠用于保留边界上下文；重复内容由 Reduce 阶段消除。即使单条转录本身超过限制，它仍会独立进入一个块，循环不会停滞。

路由函数为每个块返回一个 LangGraph `Send`：

```python
Send("map_chunk", {"chunk": chunk, "chunk_index": index})
```

`Send` 是图内部的动态派发描述，不是 Celery 消息。它使同一个 `map_chunk` 节点可以针对不同输入执行多次。多个 Map 在逻辑上属于同一阶段，实际并发度取决于 LangGraph 执行器、模型客户端和服务端限流。

每个 Map 返回一个列表：

```python
{"chunk_results": [result]}
```

`MeetingState` 对该字段声明：

```python
chunk_results: Annotated[list[ChunkMeetingAnalysis], operator.add]
```

因此多次写入会追加而不是互相覆盖。并发完成顺序可能变化，Reduce 在调用模型前使用 `chunk_index` 排序，恢复会议原始顺序。

#### 19.5.6 将文件 ASR 拆成“提交一次 + 单次轮询”

`DashScopeASRService` 新增：

- `submit()`：调用 `Transcription.async_call()`，立即返回 provider task ID。
- `fetch()`：调用 `Transcription.fetch()`，只获取一次状态快照。
- `transcribe()`：保留同步兼容入口，但正常上传文件链路不使用它等待。

Celery 任务拆为：

1. `submit_meeting_file_asr`：启动供应商任务并保存 `provider_task_id`。
2. `poll_meeting_file_asr`：查询一次状态；仍在处理时使用 `countdown=5` 调度下一次查询，然后立即释放当前 worker。

默认参数为：

```text
轮询间隔：5 秒
最多次数：240
最长窗口：约 20 分钟
```

供应商状态直接使用 DashScope SDK 的 `TaskStatus` 常量：

| 分类 | 状态 | 处理方式 |
|---|---|---|
| 成功 | `SUCCEEDED` | 格式化转录并启动 MeetingAgent |
| 活跃 | `PENDING`、`RUNNING` | 调度下一次轮询，不标记错误 |
| 失败 | `FAILED`、`CANCELED`、`UNKNOWN` | 写入明确错误状态 |
| 其他或缺失 | 不在以上集合 | 视为不支持的响应，避免无限轮询 |

判断顺序很重要：代码先处理成功和已知失败，再检查：

```python
if provider_status not in ASR_ACTIVE_PROVIDER_STATUSES:
    _mark_transcription_error(...)
```

所以 `PENDING` 和 `RUNNING` 不会进入错误分支，只有“不属于活跃集合”的未知值才会标记错误。

查询接口临时异常也不会立即终止任务，而是在剩余尝试次数内重新调度；达到上限后才标记超时。

#### 19.5.7 防止 Celery 重试重复提交供应商 ASR

供应商接受任务后，立即将以下内容写入 `task.task_result`：

```python
{
    "status": "asr_waiting",
    "provider_task_id": "...",
}
```

如果 starter 因 Celery 重投或重试再次执行，并发现已有 `provider_task_id`，它不会再次调用 DashScope `submit()`，而是恢复轮询：

```text
已有 asr_waiting + provider_task_id
→ schedule poll
→ 返回 already_submitted
```

这解决的是“启动器至少一次投递导致重复创建供应商任务”的问题。当前实现尚未为多个重复 poll 增加分布式锁；极端重复投递下可能出现多条状态查询链，详见 19.12。

#### 19.5.8 `public_url` 只在文件 ASR 阶段使用

`public_url` 表示用户上传音频的公网地址，供应商必须通过该 URL 下载音频。因此它只在下面的链路中有意义：

```text
transcription
→ submit_meeting_file_asr(task_id, public_url)
→ DashScope submit(file_urls=[public_url])
```

一旦 `poll_meeting_file_asr` 获得完整转录，后续调用只传：

```python
MeetingAnalysisRequest.from_transcript(
    sentences_with_time=...,
    complete_text=...,
)
```

`MeetingProcessingService.process()` 不再接收 `public_url`。这避免分析阶段误用 URL 再次启动 ASR。

`MeetingAnalysisRequest.from_file()` 仅保留给 `MeetingAgent.run(public_url)` 这个旧版同步兼容入口，不是当前 Celery 上传文件主流程。

#### 19.5.9 提取 `MeetingProcessingService` 作为持久化边界

Service 统一负责：

1. 根据 `task_id` 读取转录任务。
2. 使用显式 request 调用 MeetingAgent。
3. 写入 `Transcription.status` 和 `task_result`。
4. 同步更新关联 `Meeting` 为 `FINISH` 或 `ERROR`。
5. 分析成功后尝试投递向量索引任务。

仓储、Agent factory 和 indexing enqueue 函数通过构造参数注入，使测试不需要真实数据库、模型和 Celery broker。

#### 19.5.10 将音频归档移出实时分析关键路径

实时会议结束后先创建带完整 `realtime_asr_text` 的 Transcription，再分别投递：

- `transcription`：直接分析实时转录。
- `archive_meeting_audio`：合并 PCM、上传 OSS并写回 `file_url`。

归档任务发现 `file_url` 已经存在时会直接返回，使常见重试具备幂等性。音频仍会保留供回放，但不再是生成纪要的前置条件。

#### 19.5.11 将向量索引拆为独立、幂等的任务

`index_meeting_vectors` 在分析结果已经持久化后独立执行。索引内容包括：

- 带时间戳的原始句子。
- 完整原文的细粒度分块。
- 会议总结。
- 行动项。
- 主题摘要。

每个文档使用稳定 ID，例如：

```text
meeting:{meeting_id}:sentence:{index}
meeting:{meeting_id}:chunk:{index}
meeting:{meeting_id}:summary
meeting:{meeting_id}:action
meeting:{meeting_id}:theme:{index}
```

ChromaDB 使用 `upsert` 而不是随机 ID 的 `add`。同一任务重试会更新同一批文档，不会不断产生重复向量。

`MeetingProcessingService` 捕获“投递索引任务失败”的异常并记录日志，不会把已经完成的分析改为失败。索引任务自身配置 Celery 自动重试。

向量索引的作用是把会议原文和分析结果转换为可做相似度检索的向量文档，供后续 ChatAgent 按会议查询总结、行动项、主题或具体发言。它不是生成纪要的必要步骤，因此适合放在分析完成之后异步执行。

#### 19.5.12 独立模型配置、延迟加载和网络超时

新增 MeetingAgent 专用配置：

```dotenv
MEETING_MODEL_BASE_URL=...
MEETING_MODEL_API_KEY=...
MEETING_MODEL_MODEL=qwen-flash
MEETING_CHUNK_CHARACTER_LIMIT=12000
MEETING_CHUNK_OVERLAP_SEGMENTS=1
```

未配置 `MEETING_MODEL_*` 字段时逐字段回退到 `CHAT_MODEL_*`。这样可以为会议分析选择更低延迟的结构化输出模型，而不影响聊天模型。

`agent` 和 `services` 包的公共导出改为惰性加载，避免 Celery worker 或测试仅导入 Meeting 模块时提前初始化无关 Agent 和服务，降低启动耦合并缓解循环导入。

下载 DashScope 转录 JSON 时增加 30 秒 HTTP timeout，避免网络异常造成无限等待。

### 19.6 新版状态流转

#### 19.6.1 实时会议

```text
Transcription.status = PENDING
        ▼
MeetingAnalysisRequest(source="realtime")
        ▼
MeetingAgent
        ├─ 成功 → task_result.status = complete
        │         Transcription.status = COMPLETE
        │         Meeting.status = FINISH
        │         投递 vector indexing
        └─ 失败 → task_result.status = complete_with_errors
                  Transcription.status = ERROR
                  Meeting.status = ERROR
```

音频归档使用另一条任务链，不决定分析状态。

#### 19.6.2 上传文件

```text
PENDING
→ task_result = {status: asr_waiting, provider_task_id: ...}
→ provider PENDING/RUNNING：继续轮询
→ provider SUCCEEDED：构造 source="transcript"
→ MeetingAgent
→ COMPLETE 或 ERROR
```

`task_result.status` 在 ASR 阶段表达内部进度，`Transcription.status` 在最终分析完成前仍不是 `COMPLETE`。

### 19.7 新旧版本详细对比

| 维度 | 旧版 | 新版 |
|---|---|---|
| 实时会议分析输入 | 主要依赖合并音频 URL | 直接使用已持久化最终转录 |
| 实时会议是否重复 ASR | 是 | 否 |
| 上传文件 ASR | worker 内同步 `wait()` | 提交后返回，每 5 秒单次轮询 |
| ASR 是否由 LLM 决定 | 是，模型 tool call | 否，调用方按 source 确定 |
| `public_url` 生命周期 | 进入 MeetingAgent 全流程 | 只用于提交文件 ASR |
| Service 输入 | 可能从数据库隐式推断 | 必须显式传 `MeetingAnalysisRequest` |
| 短会议模型调用 | 工具/处理调用后再生成三类结果 | 一次结构化分析调用 |
| 长会议处理 | 完整文本进入多个结果节点 | 分块 Map 并行提证据，再 Reduce |
| 分块边界 | 无 | 按转录片段边界并保留可配置重叠 |
| 证据追溯 | 主要依赖自由文本和时间描述 | 稳定 segment ID 和主题范围 |
| 输出契约 | 多个松散字典覆盖合并 | Pydantic 结构化输出，再转换兼容字段 |
| `complete_text` | 容易混入时间/说话人展示前缀 | 实时文本去展示元数据；文件使用原始 ASR 文本 |
| 音频归档 | 分析前同步完成 | 独立 Celery 任务 |
| 向量索引 | 分析任务内同步执行 | 分析完成后独立任务 |
| 索引重试 | 随机 ID 可能重复写入 | 稳定 ID + `upsert` |
| 索引失败影响 | 可能把会议整体标错 | 不撤销已完成分析 |
| 文件 ASR starter 重试 | 可能重复提交 | 复用持久化 provider task ID |
| 模型配置 | 与 ChatAgent 共用 | 可使用独立 Meeting 模型并回退 |
| 可测试性 | 节点依赖真实模型和工具状态 | request、模型、转录器、仓储和索引均可替换 |
| LangGraph | 保留，但包含不确定工具循环 | 保留，改为确定性分析编排 |

### 19.8 延迟和资源占用变化

#### 19.8.1 实时会议的用户可见关键路径

旧版近似为：

```text
T旧 = T音频合并 + T上传 + T文件ASR + T工具编排 + T会议分析 + T向量索引
```

新版近似为：

```text
T新 = T会议分析 + T数据库写回
```

音频归档和向量索引仍然会消耗后台资源，但已经从“用户等待纪要”的串行路径移除。

#### 19.8.2 上传文件的实际收益

上传文件无法消除 `T文件ASR`，因为没有现成文本。优化的是 worker 占用方式：

```text
旧：一个 Celery 执行槽连续占用整个 ASR 等待时间
新：提交任务和每次 fetch 只短暂占用执行槽，间隔由 Celery countdown 等待
```

因此新设计主要提升队列吞吐和故障恢复能力，不应宣称供应商识别本身变快。5 秒轮询还会带来平均约 0～5 秒的完成发现延迟，这是释放 worker 的合理交换。

#### 19.8.3 模型成本变化

- 短会议由“控制/处理 + 三类输出”收敛为一次结构化分析，减少重复输入。
- 长会议不再把超长全文重复交给三个节点，而是将局部块分发给 Map，再把压缩后的证据交给 Reduce。
- 长会议仍有 `N` 次 Map 和 1 次 Reduce；它优化的是上下文规模、可并发性和结果可追溯性，不保证所有长度下调用次数更少。
- 短会议不走 Map–Reduce，避免刚超过任务入口就增加调度和归并开销。

本次代码和单元测试验证了路径和调用次数，没有提供生产耗时基准。上线后应使用真实会议分别记录 ASR、Map、Reduce、数据库写回和索引耗时，再调整阈值和模型。

### 19.9 正确性与失败边界

| 失败点 | 新版处理 | 是否影响已经生成的纪要 |
|---|---|---|
| 文件 ASR 提交失败 | Celery starter 自动重试，最终失败写 ERROR | 尚无纪要 |
| 文件 ASR 查询临时异常 | 继续调度轮询，达到上限才失败 | 尚无纪要 |
| 供应商返回明确失败 | 写 Transcription 和 Meeting ERROR | 尚无纪要 |
| MeetingAgent 分析失败 | 保存 `complete_with_errors` 并标记 ERROR | 是，纪要未完成 |
| 数据库写回失败 | Celery 外层记录并按现有错误逻辑处理 | 结果可能需要重试恢复 |
| 投递向量索引失败 | 记录异常，不撤销分析 | 否 |
| 向量写入失败 | 索引任务独立自动重试 | 否 |
| 音频合并或上传失败 | 归档任务独立重试 | 否，但暂时没有回放文件 |

这种边界遵循一个原则：只有无法产生或保存主会议分析时，会议分析状态才失败；可重建的派生数据失败不应污染主结果。

### 19.10 TDD 与回归测试

优化采用公共接口测试，而不是把测试绑定到 LangGraph 内部实现。主要覆盖：

#### MeetingAgent 工作流

- 实时转录不会调用文件 ASR。
- 实时 `complete_text` 只包含实际发言，不混入展示时间和说话人标签。
- 短会议生成兼容结果字段。
- 长会议进入多个 Map，并且只执行一次 Reduce。
- Reduce 收到的 `chunk_index` 顺序正确。
- 旧版 `run(public_url)` 兼容入口仍能直接执行文件转录和分析。

#### MeetingProcessingService 与文件 ASR

- 实时任务显式传入 `source="realtime"` 请求。
- 完成的文件转录显式传入 `source="transcript"`，不会再次执行 ASR。
- `transcription` 调用 Service 时必须显式提供 request。
- starter 重试发现 provider task ID 时恢复轮询，不重复提交。
- 活跃和失败状态集合直接来自 DashScope SDK 常量。

#### 向量索引

- 重复索引使用完全相同的稳定文档 ID。
- 第二次运行执行 upsert，不增加重复文档。
- 句子、细粒度分块、总结、行动项和主题都能进入索引。

推荐回归命令：

```powershell
backend\.venv\Scripts\python.exe -m unittest `
  backend.test.test_meeting_agent_workflow `
  backend.test.test_meeting_processing_service `
  backend.test.test_meeting_indexing_service
```

### 19.11 生产排障方法

#### 19.11.1 实时会议结束后仍然触发文件 ASR

检查：

1. `Transcription.realtime_asr_text` 是否为空。
2. `transcription` 日志是否进入“上传的语音文件”分支。
3. 会议结束写 MySQL 是否早于删除 Redis 历史。
4. Celery worker 是否仍在运行旧镜像。
5. 调用 `service.process()` 时 request.source 是否为 `realtime`。

#### 19.11.2 上传文件一直停留在 `asr_waiting`

检查：

1. `task_result.provider_task_id` 是否存在。
2. Celery beat 不是必需条件，但 worker 和 broker 必须正常处理 countdown 任务。
3. 日志是否持续出现 `provider_status=PENDING/RUNNING`。
4. DashScope `fetch()` 返回字段是否仍为 `task_status`。
5. 供应商状态值是否属于当前 SDK `TaskStatus`。
6. 240 次轮询窗口是否满足业务最大文件时长。

#### 19.11.3 会议分析完成但聊天检索不到

分析完成和索引完成是两个状态。依次检查：

1. `index_meeting_vectors` 是否成功入队。
2. Celery 是否能访问和 backend 相同的 ChromaDB 持久卷。
3. collection 是否为 `collection_meeting_{meeting_id}`。
4. 稳定 ID 是否以 `meeting:{meeting_id}:` 开头。
5. 重试日志是否持续失败；分析完成状态不会因为索引失败自动变回 ERROR。

#### 19.11.4 长会议没有进入 Map–Reduce

检查：

1. `analysis_segments` 总字符数是否真的超过 `MEETING_CHUNK_CHARACTER_LIMIT`。
2. 配置是否被当前 worker 进程加载；修改环境变量后需要重启 worker。
3. 测试或生产构造 MeetingAgent 时是否传入了覆盖阈值。
4. 输入是否为空或只包含极少量最终转录。

#### 19.11.5 Map 完成顺序与会议顺序不同

这是并发执行的正常现象。应检查 `ChunkMeetingAnalysis.chunk_index` 是否在 Map 结果中保留，以及 Reduce 是否在模型调用前排序。不要依赖任务实际完成顺序。

#### 19.11.6 `complete_text` 中仍包含时间和说话人前缀

检查实时行格式是否为：

```text
[时间范围] [说话人]: 发言内容
```

当前正则匹配两组方括号和冒号。如果上游格式发生变化，应优先让上游同时保存结构化原文，或更新 `_extract_realtime_spoken_text()`，不要再次使用 `"\n".join(sentences_with_time)` 代替原文。

### 19.12 已知边界和后续加固

- **分块阈值是字符数，不是模型 token 数。** 中文字符与 token 较接近但并不等价，英文、代码和特殊符号的比例差异更大。后续可使用目标模型 tokenizer 计算 token，并预留输出空间。
- **当前按转录片段边界切分，不按主题自然边界切分。** 重叠能缓解上下文断裂，但不能保证每个主题完整落在单块内。后续可增加轻量主题边界检测，同时保持最大 token 限制兜底。
- **`Send` 提供动态 fan-out，不等于无限物理并发。** 应根据模型限流配置 LangGraph 最大并发，避免大量 Map 同时触发 429 或连接耗尽。
- **重复 poll 尚无分布式唯一锁。** starter 不会重复创建供应商任务，但极端 Celery 重投可能形成多条 poll 链。后续可用 Redis 锁、数据库 compare-and-set 或独立 poll generation ID 保证同一 provider task 只有一条有效轮询链。
- **分析任务也需要更强的最终幂等保护。** 多条 poll 在同一时刻观察到 `SUCCEEDED` 时，可能重复调用 MeetingAgent；向量 upsert 已经幂等，但模型调用仍会重复产生费用。可增加 `ASR_SUCCEEDED → ANALYZING` 的原子状态迁移。
- **`MeetingAgent.run(public_url)` 仍是同步兼容入口。** 业务主链路不使用它；如果没有外部调用方，可在后续版本弃用，从图中彻底移除直接文件转录职责。
- **单次结构化分析需要业务评测。** 它降低了短会调用成本，但总结、行动项和主题的质量仍应通过固定会议样本集比较，不能只以测试通过代替内容质量评估。
- **索引没有独立持久化状态。** 当前通过 Celery 日志和向量库内容判断是否完成。若前端需要展示“纪要可用、索引处理中”，应增加独立 indexing status 和人工重试入口。
- **音频归档和分析完成顺序不固定。** 前端应分别处理纪要可用和回放文件可用，不能假设 `Meeting.status=FINISH` 时 `file_url` 一定已经写入。
- **没有生产性能基线。** 后续应记录各阶段开始/结束时间、字符/token 数、chunk 数、模型名称、重试次数和 provider task ID，并用 P50/P95 对比优化效果。

### 19.13 关键代码位置

| 文件 | 作用 |
|---|---|
| `backend/agent/meeting/agent.py` | MeetingAgent LangGraph、短长会议路由、Map–Reduce |
| `backend/agent/meeting/state.py` | 图状态以及 `chunk_results` 的追加 reducer |
| `backend/agent/meeting/models.py` | 类型化请求、结构化分析结果和旧接口转换 |
| `backend/agent/meeting/tools/asr.py` | ASR 完成结果格式化和同步兼容入口 |
| `backend/services/dashscope_file_asr.py` | DashScope submit/fetch/transcribe 封装 |
| `backend/services/meeting_processing_service.py` | 分析、数据库状态写回和索引投递边界 |
| `backend/services/meeting_indexing_service.py` | 可重试、稳定 ID 的会议向量索引 |
| `backend/task/tasks.py` | 文件 ASR starter/poller、实时分析、音频归档和索引 Celery 任务 |
| `backend/app/api/v1/meeting.py` | 会议结束时拆分分析和音频归档 |
| `backend/rag/embedding.py` | ChromaDB 批量向量 upsert |
| `backend/settings.py` | Meeting 模型和分块配置 |
| `backend/test/test_meeting_agent_workflow.py` | MeetingAgent 公共行为测试 |
| `backend/test/test_meeting_processing_service.py` | Service、显式请求和文件 ASR 调度测试 |
| `backend/test/test_meeting_indexing_service.py` | 索引幂等性测试 |

### 19.14 最终结论

本次优化的核心不是把 MeetingAgent 改成普通函数，而是重新划分职责：

```text
ASR 负责得到可靠原文
MeetingAnalysisRequest 负责声明输入来源
LangGraph 负责可扩展的分析编排
MeetingProcessingService 负责主结果持久化
Celery 独立任务负责远端轮询、音频归档和向量索引
```

新版首先消除了实时会议最昂贵的重复文件 ASR，再减少短会议重复模型调用，并为长会议建立有界、可并行、证据可追溯的 Map–Reduce。与此同时，音频归档和向量索引从主分析失败边界中分离，解决了“纪要已经生成，却因为派生任务失败而整体失败”的状态语义问题。

LangGraph 继续保留在 MeetingAgent 内部，并从不确定的工具调用循环变为确定性的业务图。这既改善当前延迟，也为后续增加节点保留了清晰扩展位置。

---

> 本文档随项目部署过程持续更新。遇到新问题时，请补充到此文档中。
