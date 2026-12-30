# Meetily —— 实时会议与问答平台

> 个人项目。面向多人实时会议的 AI 工作空间，提供 WebRTC 语音协作、实时转录、四模板 AI 会议纪要，以及会议与知识库 RAG 问答。

## 项目简介

Meetily 是一个前后端分离的实时会议与问答平台。用户可以创建或加入实时会议，也可以直接上传历史录音；系统会保留带说话人和时间信息的转录，按四种模板（德鲁克有效会议、康奈尔笔记、角色总结、OKR 复盘）异步生成结构化 AI 纪要，并将会议内容建立向量索引，供后续会议/知识库问答检索。

系统同时提供独立知识库。文档、表格、演示文稿、图片、音频、文本和代码文件会在后台完成解析、分块与向量化，用户可以在对话中选择一个或多个会议、知识库作为讨论范围。

## 当前功能

### 实时会议

- 创建会议、通过会议 ID 加入、主持人结束或删除会议。
- 浏览器之间采用 WebRTC Mesh 传输麦克风音频，FastAPI WebSocket 负责鉴权、信令和会议状态广播。
- 生产环境通过 Coturn 提供 STUN/TURN；后端只向会议成员签发短期 TURN 凭据，不向浏览器暴露共享密钥。
- 每位参会者独立进行 DashScope 实时 ASR，统一广播带说话人、相对时间和序号的中间/最终转录。
- 服务端同步保存各路 PCM 音频，并在后台使用 ffmpeg 对齐、合并和归档到 OSS。
- 支持 WebSocket 自动重连、WebRTC ICE 恢复、连接代际隔离、断线后的会议状态恢复和转录补发。
- 最终转录按序写入 Redis，会议中可以分页加载更早记录；长列表使用前端虚拟滚动。
- 会议可选择是否生成 AI 纪要；工作台提供状态统计、搜索、筛选、分页和后台解析进度轮询。

> 当前 WebRTC 媒体能力是多人语音，不是摄像头视频会议。

### 会议分析与录音上传

- 实时会议结束后直接复用已经持久化的最终转录，避免再次进行整段文件 ASR。
- 支持上传 MP3、WAV 等历史录音，文件上传 OSS 后由 Celery 提交 DashScope 文件 ASR，并以非阻塞任务轮询结果。
- 会议纪要引擎使用确定性的 LangGraph 工作流：短/中会议单次结构化分析，长会议按转录片段切块并并行 Map，再按原顺序 Reduce。
- 四种纪要模板：德鲁克有效会议（drucker）、康奈尔笔记（cornell）、角色总结（stakeholder）、OKR 复盘（okr）；同一会议同一模板可重复生成并按版本管理。
- 输出为模板对应的结构化 JSON，包含总结、决定/行动项、主题及证据片段等，并兼容现有前端展示字段。
- 会议分析、音频归档和向量索引彼此解耦；音频归档或索引失败不会撤销已经生成的纪要。
- 会议向量索引覆盖原始句子、细粒度文本块、总结、行动项和主题，可被 ChatAgent 按问题类型检索。

### 知识库

- 创建、搜索、分页、更新和软删除知识库。
- 创建者可以将知识库授权给其他用户；访问者可以读取内容，更新授权和删除等管理操作仅限创建者。
- 支持 PDF、Word、Excel、PowerPoint、Markdown、HTML、CSV、JSON、常见代码与配置文件。
- 支持图片 OCR，以及 MP3、WAV、M4A、FLAC 音频转录。
- 文件上传后由 Celery 异步完成解析、Markdown 化、分块和 ChromaDB 入库，并回写处理中、成功或失败状态。
- 支持文件列表、类型筛选、解析状态、分块预览和文件删除。

### AI 对话

- 支持多会话管理、会话重命名与删除。
- 新建会话或后续修改讨论范围时，可选择多个会议和知识库。
- ChatAgent 先识别总结、行动项、主题、细节或混合意图，再并行检索会议内容、对话记忆和知识库。
- 检索结果支持相邻块扩展、去重、Rerank 和分级降级策略。
- 回答通过 SSE 流式返回，聊天消息和会话上下文持久化到 MySQL。
- 提供不创建正式会话的临时问答接口。

### 账户与安全

- 用户注册、登录和路由鉴权。
- Access Token + Refresh Token 双 Token；前端在 401 时自动刷新并重放排队请求。
- 用户名和密码格式校验，密码哈希存储，登录错误统一提示以降低用户名枚举风险。
- 个人中心支持修改用户名、修改密码和上传头像；未上传头像时显示内置默认头像。
- 会议、转录、知识库、知识文件和聊天会话均在 API 层执行用户权限校验。

## 系统架构

```text
┌──────────────────────────────────────────────────────────────┐
│ Vue 3 + TypeScript + Pinia + Element Plus                   │
│ 工作台 / 实时会议 / 会议纪要 / AI 对话 / 知识库 / 个人中心  │
└──────────┬──────────────────────┬────────────────────────────┘
           │ HTTPS + SSE          │ WSS 信令/转录
           ▼                      ▼
┌──────────────────────────────────────────────────────────────┐
│ Nginx → FastAPI (:31818，仅 Docker 内网)                     │
│ API / JWT / 会议房间 / 实时 ASR / Agent 编排 / 权限控制      │
└───────┬──────────┬──────────┬─────────────┬──────────────────┘
        │          │          │             │
        ▼          ▼          ▼             ▼
     MySQL       Redis     ChromaDB      Celery Worker
   业务数据    缓存/队列   向量与记忆    ASR/解析/归档/索引
        │          │          │             │
        └──────────┴──────────┴──────┬──────┘
                                    ▼
                         DashScope / 模型 API / OSS

浏览器 A ◄──── WebRTC 音频 Mesh ────► 浏览器 B
    └──────────── Coturn STUN/TURN 中继 ────────────┘
```

生产环境由 Docker Compose 编排六个服务：`nginx`、`backend`、`celery-worker`、`mysql`、`redis` 和 `coturn`。FastAPI、MySQL、Redis 不映射到公网；公网只开放 HTTPS 和 TURN 所需端口。

## 关键数据流

### 实时会议

```text
麦克风 → Web Audio 16 kHz PCM → 带序号/时间的二进制帧 → WebSocket
                                  ├→ DashScope 实时 ASR → Redis 转录历史 → 房间广播
                                  └→ 服务端分用户 PCM 文件

会议结束 → 持久化最终转录 → 四模板纪要引擎 → MySQL 纪要（版本化）
         ├→ Celery 音频合并/OSS 归档
         └→ Celery 会议向量索引 → ChromaDB
```

### 上传录音

```text
录音上传 → OSS → 提交文件 ASR → Celery 定时轮询 → 带时间/说话人的转录
       → 纪要引擎 → 四模板结构化纪要 → 独立向量索引
```

### RAG 对话

```text
问题 → Router
     ├→ 会议检索
     ├→ 会话记忆检索
     └→ 知识库检索（按会话配置启用）
       → 上下文汇总与降级判定 → LLM → SSE 流式回答
```

## 技术栈

### 后端

| 类别 | 技术 |
|---|---|
| Web/API | Python 3.11、FastAPI 0.121、Uvicorn |
| 数据模型 | Pydantic 2、SQLModel、PyMySQL、MySQL 8 |
| Agent | LangChain 1.x、LangGraph、OpenAI 兼容模型接口 |
| 异步任务 | Celery 5.5、Redis 7；生产环境使用 threads 池、并发 2 |
| 向量检索 | ChromaDB、Embedding API、Rerank API |
| 语音 | DashScope 实时/文件 ASR、ffmpeg |
| 文档处理 | MarkItDown、pypdf、docx2txt、openpyxl、LibreOffice 可选 |
| 存储 | 阿里云 OSS，本地/Docker Volume 临时与持久化数据 |
| 鉴权 | PyJWT、passlib、Access/Refresh Token |
| 依赖管理 | uv、`pyproject.toml`、`uv.lock` |

### 前端

| 类别 | 技术 |
|---|---|
| 框架 | Vue 3.5、TypeScript 5.7、Vite 6 |
| UI | Element Plus、SCSS、响应式布局 |
| 状态与路由 | Pinia、Vue Router |
| 网络 | Axios、SSE、WebSocket、WebRTC |
| 内容展示 | markdown-it、highlight.js、虚拟列表 |
| 工程校验 | vue-tsc、ESLint |

### 部署

- Docker Compose + Nginx HTTPS/WSS 反向代理。
- MySQL、Redis、ChromaDB、会议音频、上传文件和 checkpoint 使用独立数据卷。
- Coturn 使用 Docker secret 读取共享密钥，并签发短期 REST 凭据。
- 当前生产配置面向 4 核 4G 服务器（CentOS 7.6），正式入口 `https://meeting.meetilyai.cn`，建议配置 2 GB swap 兜底。

## 目录结构

```text
the_graduation_project/
├── backend/
│   ├── main.py                         # FastAPI 入口
│   ├── settings.py                     # 环境变量 + config.yaml 配置
│   ├── config.yaml                     # MySQL/Redis/Celery 地址
│   ├── pyproject.toml / uv.lock         # Python 依赖与锁文件
│   ├── app/
│   │   ├── api/router.py               # /api/v1 路由聚合
│   │   ├── api/deps.py                 # 当前用户鉴权依赖
│   │   └── api/v1/                     # auth/user/meeting/chat/session/kb/knowledge
│   ├── agent/
│   │   ├── chat/                       # 多路 RAG ChatAgent
│   │   ├── meeting/                    # 会议分析工作流 + Map-Reduce
│   │   └── minutes/                    # 四模板纪要引擎（schema + prompts）
│   ├── services/
│   │   ├── meeting_service.py          # 房间生命周期、信令、音频与广播
│   │   ├── resilient_realtime_asr.py   # ASR 缓冲、重连与重试
│   │   ├── transcript_history_store.py # Redis 转录序列与分页
│   │   ├── meeting_processing_service.py # 分析和持久化编排
│   │   ├── meeting_indexing_service.py # 幂等会议向量索引
│   │   ├── audio_service.py            # 多路 PCM 合并
│   │   └── document_service.py         # 多格式知识文件解析
│   ├── rag/                            # 分块、Embedding、检索、Rerank、记忆
│   ├── core/
│   │   ├── database/models/            # SQLModel 业务模型（10 张表）
│   │   ├── cache/                      # Redis 客户端
│   │   ├── llm/                        # 模型工厂与流式客户端
│   │   └── storage/                    # OSS/MinIO/上传工具
│   ├── task/                           # Celery 应用与后台任务
│   ├── sql/                            # 数据库建表脚本与初始化工具
│   └── utils/                          # 环境、JWT、格式化与文件工具
├── frontend/
│   ├── src/
│   │   ├── views/                      # 登录、工作台、会议、对话、知识库、个人中心
│   │   ├── components/                 # 会话范围、确认框、页脚等组件
│   │   ├── composables/                # WebRTC、WebSocket、SSE、音频采集
│   │   ├── stores/                     # auth/chat/knowledge/meeting
│   │   ├── api/                        # Axios 与 API 类型/模块
│   │   ├── utils/                      # 音频帧协议、会议状态合并、Markdown
│   │   ├── styles/                     # 设计变量与全局样式
│   │   └── assets/                     # 默认头像等静态资源
│   ├── package.json
│   └── Dockerfile                      # Vite 构建 + Nginx 镜像
├── nginx/
│   ├── nginx.conf                      # 旧 HTTP 配置
│   └── nginx.https.conf                # 当前生产 HTTPS/WSS 配置
├── docs/
│   ├── DEPLOY.md                       # 完整生产部署指南
│   ├── TROUBLESHOOTING.md              # 故障排查
│   └── agents/                         # Agent 协作与领域文档
├── docker-compose.yml
├── .env.production                     # 生产环境变量模板
└── README.md
```

## API 概览

所有 HTTP API 使用 `/api/v1` 前缀。

| 模块 | 前缀 | 主要能力 |
|---|---|---|
| 认证 | `/auth` | 注册、登录、刷新 Token |
| 用户 | `/user` | 资料、头像、密码、用户列表 |
| 会议 | `/meeting` | 创建/加入/列表/统计/结束/删除/转录历史/结果/录音上传/实时 WS |
| 对话 | `/chat` | SSE 对话、临时问答、消息记录 |
| 会话 | `/session` | 会话列表、上下文更新、删除 |
| 知识库 | `/kb` | 知识库 CRUD、搜索、授权 |
| 知识文件 | `/knowledge` | 上传、状态、列表、分块、删除 |

启动后可访问 `http://localhost:31818/docs` 查看 OpenAPI 文档。

## 数据模型

MySQL（库名 `meetily_db`）包含十张业务表：

| 表 | 作用 |
|---|---|
| `user` | 用户、密码哈希和头像 URL |
| `meeting` | 会议、主持人、参会者、状态和解析任务关联 |
| `transcription` | 转录、结构化结果、实时文本和录音 URL |
| `transcript_segment` | 实时转录最终句段（说话人/时间/序号） |
| `minutes` | 四模板结构化纪要，按版本管理 |
| `knowledge` | 知识库、创建者和授权用户 |
| `knowledgefile` | 知识文件、类型、解析状态和失败原因 |
| `chatsession` | 对话会话及选中的会议/知识库范围 |
| `chatmessage` | 对话消息和轮次 |
| `config` | 可动态读取的配置项 |

## 本地开发

### 环境要求

| 组件 | 要求 |
|---|---|
| Python | `>=3.11,<3.14` |
| Node.js | 建议 20 或更高版本 |
| MySQL | 8.x |
| Redis | 7.x |
| ffmpeg | 需加入 `PATH`，用于会议音频合并 |
| uv | 推荐使用 |
| LibreOffice | 可选；Linux 解析旧版 `.doc` 时使用 |

此外需要按使用功能准备模型、DashScope、Embedding、Rerank 和 OSS 凭据。

### 1. 克隆代码

```bash
git clone https://github.com/xxlpossible/Meetily_AI.git
cd Meetily_AI
```

### 2. 配置根目录环境变量

后端统一读取项目根目录的 `.env`，不要创建 `backend/.env`：

```bash
cp .env.production .env
```

至少需要修改以下配置：

- `MYSQL_ROOT_PASSWORD`（`MYSQL_DATABASE` 默认 `meetily_db`，与 `backend/config.yaml`、`sql/meetily_db.sql` 一致）
- `JWT_SECRET_KEY`
- `LLM_MODEL` / `LLM_BASE_URL` / `LLM_API_KEY`：纪要生成与对话的统一模型（默认 `deepseek-v4.1-flash-1214`）；未配置时逐字段回退 `CHAT_MODEL_*`
- `DECISION_MODEL_*`：意图路由专用决策模型；未配置时 base_url/api_key 回退 `DASHSCOPE_*`
- `REALTIME_ASR_*`：DashScope 实时 ASR 模型、VAD 模型与句末静音参数
- `DASHSCOPE_*` 和 `TRANSCRIPTION_*`（上传录音的文件 ASR）
- `EMBEDDINGS_*`、`RERANK_*`
- `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`、`OSS_BUCKET_NAME`、`OSS_ENDPOINT`

长会议切块参数可按需调整（`.env.production` 中的默认值）：

```ini
MEETING_CHUNK_CHARACTER_LIMIT=100000
MEETING_CHUNK_OVERLAP_SEGMENTS=1
```

本地运行 MySQL/Redis 时还应设置：

```ini
LOCAL_DEV=true
CORS_ORIGINS=http://localhost:5173
WEBRTC_REQUIRE_TURN=false
WEBRTC_STUN_URLS=stun:stun.l.google.com:19302
WEBRTC_TURN_URLS=
```

`LOCAL_DEV=true` 会把 `config.yaml` 中的 Docker 服务名 `mysql`、`redis` 自动替换为 `127.0.0.1`。本地跨公网会议仍需要自行部署 TURN；关闭强制 TURN 只适合开发环境。

### 3. 安装并启动后端

```bash
cd backend

python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate

pip install uv
uv sync --frozen

python sql/init_db.py
python main.py
```

后端监听 `http://localhost:31818`。

### 4. 启动 Celery Worker

在另一个已激活后端虚拟环境的终端中执行：

```bash
cd backend
celery -A task.celery_app worker -l info -P eventlet
```

Celery 负责知识文件解析、录音文件 ASR、会议分析、音频归档和向量索引；不启动 Worker 时这些任务会停留在队列中。

### 5. 启动前端

```bash
cd frontend
npm ci
npm run dev
```

前端地址为 `http://localhost:5173`，Vite 会把 `/api`（包括 WebSocket）代理到 `http://localhost:31818`。

### 6. 工程校验

```bash
cd frontend
npm run type-check
npm run build
```

## 生产部署

生产环境使用 Docker Compose、Nginx HTTPS、Let's Encrypt 和 Coturn。首次部署需要先完成 DNS、证书、安全组、TURN secret 和 `.env` 配置，不能直接使用占位配置启动。

完整步骤见 [docs/DEPLOY.md](docs/DEPLOY.md)，常见问题见 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。

## Agent 工作流

### ChatAgent

```text
START → router
          ├→ meeting_retrieval ─┐
          ├→ memory_retrieval  ─┼→ context_builder → llm_call → END
          └→ knowledge_retrieval ┘  （按 need_kb 选择）
```

Router 输出结构化意图、说话人、主题和关键词。三个检索节点完成后由 `context_builder` 汇总，并根据可用上下文给出分级降级提示；`llm_call` 最终以流式方式生成回答。

### 纪要引擎（MeetingAgent 工作流）

```text
START → acquire_transcript
             ├→ 短/中会议 → analyse_transcript → END
             └→ 长会议 → map_chunk × N → reduce_analysis → END
```

所有转录片段都会获得稳定的 `seg-*` 编号。长会议 Map 阶段只提取带证据的事实、决定、行动候选、争议和主题标记，Reduce 阶段按原始顺序去重并生成全局结果，从而降低跨分块错配和无依据补充的风险。

## 项目文档

- [生产部署指南](docs/DEPLOY.md)
- [故障排查](docs/TROUBLESHOOTING.md)
- [前端技术说明](frontend/TECH_STACK.md)
- [领域模型约定](docs/agents/domain.md)

## 分支模型

- `main`：生产分支，应始终保持可部署。
- `test`：集成测试分支。
- 功能开发分支从 `main` 创建，验证后先合入 `test`，通过后再合入 `main`。

## License

个人项目，仅供学习与交流使用。
