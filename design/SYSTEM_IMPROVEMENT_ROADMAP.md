# 系统改进与优化路线图

> 状态：Draft（执行前应按优先级拆分为 Issue）  
> 基线分支：`fix/realtime-meeting`  
> 更新日期：2026-08-09  
> 适用范围：前端、FastAPI 后端、实时会议、异步任务、RAG、数据与生产部署

## 1. 文档目的

本文记录当前系统仍可改进的地方，并给出能够分阶段执行、验证和回滚的方案。它不是要求一次性重写系统，也不是承诺任何网络环境下都绝对无故障，而是用于回答三个问题：

1. 当前方案在什么规模和条件下仍然合适；
2. 哪些风险已经接近当前方案的能力上限；
3. 下一步应改变哪个 **Seam（接缝）**、收窄哪个 **Interface（接口）**，以及如何用验收指标证明优化有效。

本路线图遵循“深 Module（模块）”原则：对外 Interface 尽量小，把复杂 Implementation（实现）封装在内部，以提高 Leverage（杠杆率）和 Locality（局部性）。只有在已经存在两个真实 Adapter（适配器），或近期迁移确实需要两个实现并存时，才新增可替换 Seam，避免为了“以后可能会换”而制造浅层抽象。

## 2. 当前系统基线

当前实现适合毕业设计、内部试用和小规模部署，主要结构如下：

- 前端：Vue 3、Pinia、Element Plus；实时会议使用浏览器 WebRTC Full Mesh。
- 实时控制面：FastAPI WebSocket 负责参会者列表、SDP/ICE 信令、PCM 上行和实时转写事件。
- 媒体面：浏览器之间直接传输音频；coturn 在直连失败时提供 relay，不负责混流或转发拓扑优化。
- 数据层：MySQL 保存业务记录，Redis 用于缓存、Celery broker，ChromaDB 保存向量。
- 后台处理：Celery 执行整段转录、纪要生成、知识文件解析和向量入库。
- 外部能力：DashScope/兼容 OpenAI 的模型服务、Embedding/Rerank 服务、阿里云 OSS；代码中还存在 MinIO 实现。
- 部署：Docker Compose 单机部署，Nginx、FastAPI、Celery、MySQL、Redis、coturn 共同编排。

当前实时会议修复已经补齐 TURN、ICE 缓存、PeerConnection 恢复、WebSocket 重连、ASR 缓冲与重连、房间结束竞态保护等能力，但这些修复增强的是“小规模 Mesh 方案的可靠性”，没有改变 Full Mesh 的规模上限。

## 3. 优先级总览

| ID | 优化方向 | 优先级 | 何时启动 | 主要收益 | 预计工作量 |
|---|---|---:|---|---|---:|
| M0 | 当前 Mesh 方案的上线护栏 | P0 | 下一次生产发布前 | 避免容量或 TURN 配置问题重新表现为“随机听不到” | 2～4 人日 |
| M1 | Full Mesh 迁移到 SFU | P1 | 需要稳定支持 5 人以上时 | 降低客户端上行、连接数和多方会议故障概率 | 2～4 周 |
| R1 | 实时房间状态共享化 | P1 | 后端需要多副本或故障切换时 | 支持水平扩容，减少单进程状态丢失 | 1～2 周 |
| R2 | 转写事件持久化与断点续传 | P1 | 长会议或转写完整性成为核心指标时 | 重连不丢文本，音频与文本可追溯对齐 | 1～2 周 |
| J1 | 后台任务幂等化与可恢复执行 | P1 | 文件量/会议量增长前 | 降低重复向量、卡死状态和人工补偿 | 1～2 周 |
| D1 | 数据库迁移与事务 Module | P1 | 多环境持续发布前 | 可审计升级、原子业务操作、降低连接风险 | 1～2 周 |
| S1 | 对象存储统一 Interface | P1 | 上线私有文件或切换存储前 | 安全 URL、可替换实现、避免临时文件冲突 | 4～7 人日 |
| G1 | RAG 索引一致性与质量评测 | P2 | 知识库成为主功能后 | 可重建、可核对、可量化检索质量 | 1～3 周 |
| A1 | AI Provider 的韧性与成本治理 | P2 | 模型调用量明显增长时 | 故障隔离、配额控制、成本可见 | 1～2 周 |
| F1 | 前端按 Feature 深化 Module | P2 | 页面继续增加功能前 | 降低大文件耦合和回归范围 | 1～2 周/批次 |
| Q1 | 测试金字塔与 CI 发布门禁 | P0/P1 | 立即开始 | 防止关键路径回归，使其他优化可安全推进 | 3～8 人日首期 |
| O1 | 可观测性、备份与安全基线 | P0/P1 | 下一次生产发布前开始 | 更快定位故障，保证可恢复和可审计 | 1～3 周分批 |

P0 表示发布门禁；P1 表示达到对应规模前必须完成；P2 表示有明确收益，但不应阻塞当前小规模交付。

## 4. 目标架构方向

```mermaid
flowchart LR
    UI["Vue Feature Modules"] --> API["FastAPI Control Plane"]
    UI --> SFU["SFU Media Plane"]
    SFU --> TURN["coturn / TURN"]
    API --> ROOM["RealtimeRoom Module"]
    ROOM --> BUS["Redis Streams / Presence"]
    API --> DB["MySQL + Outbox"]
    DB --> JOB["Celery ProcessingJob Module"]
    JOB --> STORE["ObjectStore Interface"]
    JOB --> INDEX["Indexing Module / Vector Store"]
    JOB --> AI["ASR / LLM / Embedding Adapters"]
    UI -. "resume cursor" .-> BUS
    API --> OBS["Logs / Metrics / Traces"]
    SFU --> OBS
    JOB --> OBS
```

这是一条演进方向，不是一次性替换清单。短期继续使用 Compose、MySQL、Redis、Celery 和 ChromaDB是合理的；只有当对应瓶颈被指标证实时才替换基础设施。

## 5. 具体优化方案

### M0. 为当前 Full Mesh 增加明确的上线护栏

**当前方案与问题**

修复后的代码能让三人 Mesh 在常见 NAT 环境下建立完整连接，但“PeerConnection 已创建”不等于“媒体已可用”。当前 coturn relay 端口为 `49152-50175/udp`，共有 1024 个端口，而 `total-quota` 可高于物理端口池；会议人数增加后，端口、带宽、浏览器编码能力和设备网络都会成为独立限制。README 也把 Mesh 定位为不超过 4 人的方案。

**可执行方案**

1. 在创建/加入会议的业务规则中增加可配置人数上限，SFU 上线前生产默认设为 4；达到上限返回明确错误，不继续尝试不完整连接。
2. 将 coturn `total-quota` 调整为不大于 relay 端口数，并预留 20%～30% 运维余量；根据实际单机出口带宽设置 `bps-capacity`。
3. 发布流水线执行一次强制 `iceTransportPolicy: "relay"` 的双浏览器冒烟，确认凭据、DNS、防火墙、NAT 和 relay 全链路可用。
4. 前端采集匿名化的 `getStats()` 指标：candidate 类型、RTT、jitter、packetsLost、音频接收字节和 ICE 状态；后端按 meeting_id 聚合而不记录 SDP、IP 明文或音频内容。
5. 设置告警：TURN allocation failure、端口池使用率、连续 `disconnected/failed`、某参会者 10 秒无入站音频。

**当前方案 vs 优化后**

| 维度 | 当前方案 | 加护栏后 |
|---|---|---|
| 优点 | 逻辑简单，不限制试验人数 | 失败可预期、可告警，避免静默缺边 |
| 缺点 | 人数增加时可能以随机缺音频的方式暴露容量问题 | 暂时限制大会议，需要维护监控和容量参数 |
| 适用范围 | 开发与小规模实测 | SFU 上线前的生产小会议 |

**验收标准**

- 第 5 名用户无法进入 Mesh 房间，并收到明确的人数上限提示；
- 强制 relay 冒烟在生产网络成功，失败会阻断发布；
- 监控可以区分 host/srflx/relay 路径，并定位到缺少入站音频的具体连接。

---

### M1. 将媒体拓扑从 Full Mesh 演进为 SFU

**当前方案与问题**

Mesh 中每个用户要维护 `N-1` 个 PeerConnection，并上传 `N-1` 份音频；全房间连接边数为 `N×(N-1)/2`。TURN 只能提高每条边的可达性，不能降低连接数量。当人数增加时，新增一名用户会同时增加所有客户端和信令状态机的负担。

**建议目标**

采用成熟 SFU（首选评估 LiveKit；也可对比 mediasoup/Janus），浏览器只向 SFU 发布一份音频，并从 SFU 订阅其他人的轨道。FastAPI 继续管理会议业务、权限、转写和纪要；SFU 只管理媒体房间、轨道和网络恢复。TURN 继续作为 SFU 连接的兜底。

定义一个小型 `MeetingMedia` Interface，例如：

- `issue_join_token(meeting_id, user_id, permissions)`
- `close_room(meeting_id)`
- `get_room_stats(meeting_id)`

不要把 WebRTC 的所有细节包装成一个庞大通用 Interface。迁移期间存在两个真实 Adapter：当前 Mesh 控制 Adapter 和目标 SFU Adapter，因此这个 Seam 是有实际价值的；迁移完成并删除 Mesh 后，应重新评估是否还需要保留该抽象。

**可执行迁移**

1. 用 ADR 固定选择标准：并发人数、部署复杂度、录制/音频 egress、SDK 成熟度、运维成本和许可证。
2. 增加 SFU token endpoint，token 只允许进入指定 meeting，携带 publish/subscribe 权限和短 TTL。
3. 在前端新增 SFU Adapter，通过 feature flag 选择 Mesh 或 SFU；先在内部测试房间启用。
4. 将实时转写改为服务端订阅每个参与者的独立音轨，保留 speaker/user 映射；不要从混音轨猜测说话人。
5. 建立 4、8、16 人自动化房间测试，模拟弱网、刷新、网络切换、强制 relay 和中途加入/退出。
6. SFU 达到 SLO 后，把生产大于 4 人的会议切到 SFU，观察至少两周；最后删除 Mesh 的大会议路径和相应浅层测试。

**当前方案 vs SFU**

| 维度 | Full Mesh + TURN | SFU + TURN |
|---|---|---|
| 客户端上行 | `N-1` 份 | 通常 1 份 |
| 房间连接复杂度 | 约 `O(N²)` | 客户端侧约 `O(N)` |
| 小会议延迟/成本 | 路径直接，服务器带宽低 | 多一跳，服务器带宽和运维成本更高 |
| 录制与服务端 ASR | 需额外上传 PCM 或分别处理 | 服务端可订阅独立音轨，链路更统一 |
| 故障域 | 某一 P2P 边可单独失败 | SFU 成为中心故障域，需要 HA/监控 |
| 适用范围 | 2～4 人、小成本部署 | 5 人以上、强调稳定性和可运营性 |

**验收标准**

- 8 人会议中每个客户端只发布一条音频上行；
- 30 分钟弱网测试中，任一用户连续无音频超过 3 秒的次数满足约定 SLO；
- 用户刷新或切换网络后能恢复订阅，且不会重复渲染音轨；
- 每位用户的 ASR 文本能够关联原始 speaker/user 和媒体时间戳。

---

### R1. 将实时房间从进程内状态深化为 RealtimeRoom Module

**当前方案与问题**

当前 MeetingManager 把 WebSocket、参会者、房间 generation、结束任务和部分转写状态保存在单个 FastAPI 进程内，`uvicorn` 也配置为 1 worker。优点是延迟低且实现直观；代价是无法直接增加后端副本，进程重启会丢失房间状态，负载均衡若把连接分到不同副本会破坏信令路由。

**可执行方案**

构建深 `RealtimeRoom` Module，对业务层只暴露：

- `join(room, participant, connection_id)`
- `leave(room, connection_id)`
- `route_signal(room, source_connection, target_user, payload)`
- `snapshot(room)`
- `claim_end(room, generation)`

Implementation 内使用 Redis 保存 presence、generation 和短期事件；使用 TTL lease 避免僵尸成员，用 Redis Streams 或等价机制承载需要恢复的事件，用 Pub/Sub 承载允许丢失的瞬时通知。WebSocket 对象仍留在本地进程，由 connection registry 负责最后一跳。

**当前方案 vs 共享状态**

| 维度 | 进程内 Manager | Redis 支撑的 RealtimeRoom |
|---|---|---|
| 优点 | 最少依赖、低延迟、易调试 | 多副本可路由、可恢复、状态有统一 owner |
| 缺点 | 单点、不能水平扩容、重启丢状态 | 分布式时序更复杂，Redis 成为关键依赖 |

**验收标准**

- 两个 FastAPI 副本之间可以完成 join、participant snapshot 和应用事件广播；
- 杀死承载某 WebSocket 的副本后，其他用户能在 grace period 后看到准确成员列表；
- 同账号旧连接不能向新 connection 注入信令或转写事件；
- `claim_end` 在并发执行时最多一个调用者成功。

只有在确实部署多副本前才实施这一项；当前单机规模下，进程内实现仍有更好的成本收益比。

---

### R2. 把实时转写改为可重放的有序事件

**当前方案与问题**

实时 ASR 已能缓冲和重连，但浏览器断线期间收到的文本主要依赖在线广播；文本与音频也来自不同链路，因此可能出现到达顺序不同。仅靠前端渲染时间无法判断“转写领先”还是“音频播放落后”。

**可执行方案**

定义 `TranscriptEvent`：`event_id`、`meeting_id`、`speaker_id`、`sequence`、`audio_start_ms`、`audio_end_ms`、`text`、`is_final`、`provider_generation`、`created_at`。由 `TranscriptTimeline` Module 提供 `append_final()`、`append_partial()`、`resume(after_sequence)` 和 `finalize()`。

- partial 可只保留在 Redis 并设置 TTL；
- final 事件写入 Redis Stream，并批量持久化到 MySQL；
- WebSocket 重连携带最后 sequence，服务端先补发缺失 final，再切回实时；
- 前端按媒体时间轴展示，partial 只替换同一 utterance，不参与永久排序；
- 会议结束后校验 final sequence 连续性，并把整段离线转写作为可追溯的修订版本，而不是覆盖原始事件。

**当前方案 vs 事件时间线**

| 维度 | 在线广播 | 可重放事件 |
|---|---|---|
| 优点 | 代码少、延迟最低 | 断线补发、去重、顺序明确、可审计 |
| 缺点 | 重连可能缺文本，难解释音文时序 | 增加存储和事件版本治理 |

**验收标准**

- 客户端断网 30 秒后重连，最终文本条数和顺序与未断网客户端一致；
- 重复投递不会产生重复 final 文本；
- UI 可以显示“识别时间”和“音频时间”，并量化端到端延迟 P50/P95。

---

### J1. 后台任务幂等化、重试和补偿

**当前方案与问题**

Celery 任务当前直接串联模型调用、MySQL 状态更新和 Chroma 写入。`transcription` 和 `parse_knowledge_file` 捕获异常后写 ERROR，但没有统一的自动重试、幂等键、阶段 checkpoint 或死信处理；会议向量使用随机 UUID，任务重复执行可能写入重复内容。API 在数据库写入后调用 `.delay()`，进程在两步之间崩溃也可能留下永远不执行的记录。

**可执行方案**

建立 `ProcessingJob` Module，Interface 只暴露 `submit()`、`run_stage()`、`retry()`、`cancel()` 和 `status()`；内部实现：

1. MySQL 记录 job、stage、attempt、idempotency_key、lease_until 和最后错误；
2. 业务事务同时写 job/outbox，独立 dispatcher 提交 Celery，消除“记录成功但消息未发出”的窗口；
3. 外部网络调用按错误类型设置 timeout、指数退避和 jitter；参数错误不重试，429/5xx/超时可重试；
4. 向量 ID 改为 `source_id + content_hash + index_version + chunk_index`，重复运行执行 upsert；
5. 超过上限进入 dead-letter 状态，提供后台重试和从指定 stage 恢复；
6. Celery 配置 `acks_late`、合理的 prefetch 和 worker-lost 策略，并用幂等性承担 at-least-once 投递。

**当前方案 vs ProcessingJob**

| 维度 | 单体 Celery 函数 | 分阶段幂等 Job |
|---|---|---|
| 优点 | 开发快、链路短 | 可恢复、可观察、重复执行安全 |
| 缺点 | 失败需人工重跑，存在双写窗口 | 状态机和补偿逻辑增加开发成本 |

**验收标准**

- 同一任务并发执行两次，MySQL 结果和向量条数不增加一倍；
- Redis/Celery 在提交瞬间不可用，恢复后 outbox 会继续投递；
- 任一 stage 失败可从该 stage 重试，不重复调用已成功且昂贵的模型步骤。

---

### D1. 引入数据库迁移、事务边界和连接预算

**当前方案与问题**

当前 SQLModel 使用同步 Session，连接池设置为 `pool_size=100`、`max_overflow=20`，并启用 SQL echo；不少 FastAPI `async` endpoint 直接调用同步 DAO。仓库没有被追踪的数据库 migration 历史。该方案在单机低并发时直接，但持续发布时缺少可回滚的 schema 版本，多个容器的连接池也可能超过 MySQL 上限。

**可执行方案**

1. 引入 Alembic，先根据生产 schema 建立 baseline revision，之后禁止手工修改生产表结构。
2. 按一个业务用例定义 `UnitOfWork` Module，事务在应用层用例结束时统一 commit/rollback；DAO 不在每个方法内隐式提交。
3. 盘点 async endpoint 的同步 I/O：短期使用受控 threadpool；中期只有在压测证明需要时才迁移 SQLAlchemy async engine。
4. 按 `副本数 × worker数 × pool_size` 计算全局连接预算，把当前硬编码池参数移到 typed settings；生产关闭 SQL echo。
5. 为慢查询、N+1 和连接池等待增加指标，先优化高频查询再引入缓存。

**当前方案 vs 优化后**

| 维度 | 同步 DAO + 隐式边界 | Migration + UnitOfWork |
|---|---|---|
| 优点 | 代码直接，学习成本低 | schema 可演进，跨表操作原子，连接可预算 |
| 缺点 | 迁移不可审计，async loop 可能被阻塞 | 需要整理 DAO 职责和发布流程 |

**验收标准**

- 全新数据库可从 migration 零步骤升级到当前版本；
- 任一中间写入失败时，同一用例内数据全部回滚；
- 压测时连接总数不超过预算，event loop 阻塞有可观察指标。

---

### S1. 以 ObjectStore Interface 统一 OSS 与 MinIO

**当前方案与问题**

代码里已经有 OSS 和 MinIO 两个真实实现，但上传工具直接导入全局 `oss_client`。部分头像依赖 public-read URL；从 URL 下载文件没有显式 timeout，并使用固定临时文件名 `temp_audio_file.mp3`，并发任务可能互相覆盖。这是一个已有两个真实 Adapter 的合理 Seam。

**可执行方案**

定义深 `ObjectStore` Interface：

- `put(key, stream, content_type, metadata)`
- `get_stream(key)`
- `delete(key)`
- `sign_download(key, ttl)`

由 `OSSObjectStore` 和 `MinIOObjectStore` 实现 Adapter；业务数据库只保存 object key，不保存供应商 URL。所有对象默认私有，读取时经权限校验签发短期 URL。下载使用流式传输、大小上限、连接/读取 timeout 和唯一临时目录；更理想的是避免落盘，或用 `NamedTemporaryFile`。

**当前方案 vs ObjectStore**

| 维度 | 直接全局 OSS Client | ObjectStore + 两个 Adapter |
|---|---|---|
| 优点 | 调用简单、代码少 | 本地/生产一致、对象私有、并发安全、测试可替换 |
| 缺点 | 供应商耦合、公开 URL 和临时文件风险 | 需要迁移旧 URL、维护 Adapter 契约测试 |

**验收标准**

- 同一契约测试同时通过 OSS、MinIO 和测试 fake；
- 数据库不再新增供应商 URL，旧 URL 有一次性迁移脚本；
- 100 个并发上传/转存不会发生临时文件覆盖；
- 未授权用户无法获得对象的有效签名 URL。

---

### G1. 建立可重建、可核对的 RAG 索引

**当前方案与问题**

MySQL 保存文件和会议业务状态，ChromaDB 保存向量，两者不是同一个事务。Embedding 调用缺少显式 timeout；全局 `db_manager` 在 import 时创建本地持久化客户端。会议向量部分使用随机 ID，索引版本、模型版本和内容 checksum 没有形成完整的重建协议。因此可能出现 MySQL 显示成功但向量不完整，或重跑后重复向量。

**可执行方案**

1. 建立 `Indexing` Module，输入为不可变 `SourceRevision(source_id, checksum, parser_version, embedding_model)`；输出为 index manifest。
2. 使用确定性 chunk ID 并执行 upsert；新版本先写 staging collection/namespace，完成计数和抽样校验后原子切换 active version。
3. MySQL 保存 expected_chunks、indexed_chunks、index_version、last_verified_at；定时 reconciliation job 对比并修复漂移。
4. 所有模型 HTTP 调用加入 timeout、批大小、重试和并发上限；记录 token/字符数、耗时和失败类型。
5. 建立一组匿名化 golden questions，记录 Recall@K、MRR、答案引用正确率和无答案拒答率；每次更换 splitter、embedding 或 rerank 前后对比。
6. 仅当 Chroma 的单机并发、备份或过滤能力被指标证明不足时，再评估 pgvector/Qdrant；不要仅为技术栈统一而迁移。

**当前方案 vs 版本化索引**

| 维度 | MySQL + Chroma 直接双写 | Manifest + 版本化构建 |
|---|---|---|
| 优点 | 本地部署简单，开发迭代快 | 可重建、可核对、可灰度、质量可量化 |
| 缺点 | 漂移难发现，更新易重复 | 需要额外元数据、存储和评测集维护 |

**验收标准**

- 任意知识文件可以只根据源文件和 manifest 重建出相同 chunk ID；
- 人为删除 10% 向量后，reconciliation 能发现并修复；
- RAG 变更必须附带 golden set 指标，不能只用主观回答质量验收。

---

### A1. 分离 AI 能力 Seam，统一韧性与成本治理

**当前方案与问题**

实时 ASR 已有专门的韧性包装，但 Embedding、Rerank、Chat/Rewrite/Router 模型仍有不同的 timeout、重试、日志和配置方式，部分调用直接依赖全局实例。把所有模型硬塞进一个“万能 AI Interface”会形成浅 Module，因此应按能力和故障语义拆分。

**可执行方案**

分别定义小 Interface：`RealtimeTranscriber`、`EmbeddingModel`、`Reranker`、`ChatModel`。每个 Interface 至少有一个生产 Adapter 和一个用于测试的 deterministic fake；只有要实际启用第二供应商时才增加第二生产 Adapter。

通用 Implementation 复用基础 HTTP policy：连接/读取 timeout、可重试错误分类、指数退避、并发 semaphore、circuit breaker、请求 ID、成本和配额指标。日志严禁记录 API key、完整音频和完整私有文档。

**当前方案 vs 能力化 Interface**

| 维度 | 各处直接调用 | 按能力划分的深 Module |
|---|---|---|
| 优点 | 接入新 SDK 快 | 行为一致、可测、可限流、故障隔离 |
| 缺点 | 策略重复，供应商故障扩散 | 需要维护语义明确的契约，不能过度统一 |

**验收标准**

- provider 返回 429、5xx、超时和无效响应时有不同且可测试的处理；
- 能按能力、模型和租户查看 P50/P95 延迟、错误率与估算成本；
- circuit open 时快速失败或降级，不堆积无上限任务。

---

### F1. 前端按 Feature 深化 Module，并生成 API 契约

**当前方案与问题**

`KnowledgeView.vue`、`DashboardView.vue`、`MeetingRoomView.vue` 和 `ChatView.vue` 已经很大。页面同时承担请求、状态机、定时器、媒体生命周期和视图渲染，导致一个改动会跨越较大测试面。API 类型与调用由前端手写，而已有设计文档中的部分 endpoint/通信方式与当前代码不一致，存在文档和契约漂移。

**可执行方案**

1. 按 Feature 建目录，例如 `features/meeting-room`、`features/knowledge`、`features/chat`，不要按“所有 hooks/所有 utils”横向堆放。
2. 对会议页提取深 `MeetingSession` Module，Interface 为 `join()`、`leave()`、`toggleMute()`、`state`；把 WebSocket、WebRTC、重连和 disposed 生命周期留在内部。
3. 对知识库提取 `KnowledgeIngestion` Module，统一上传、状态轮询、取消和错误展示。
4. 从 FastAPI OpenAPI 生成 TypeScript schema/client；在 CI 比较生成结果，禁止手写重复 response 类型。业务层可包一层语义化方法，但不复制字段定义。
5. 每完成一个深 Module，就把测试移到其 Interface；删除只验证内部调用顺序、且不再提供价值的浅层测试。
6. 继续使用路由级 lazy loading，并根据构建分析结果拆分真正的大依赖；不要只为了降低 warning 人为制造大量 chunk。

**当前方案 vs Feature Module**

| 维度 | 大型 View + 通用目录 | Feature 内聚 + 生成契约 |
|---|---|---|
| 优点 | 初期查找直观、改动快 | 状态和生命周期局部化，接口更小，契约不漂移 |
| 缺点 | 回归范围大，卸载/定时器问题易遗漏 | 迁移期目录和旧代码会暂时并存 |

**验收标准**

- MeetingRoom View 只负责组合 UI，不直接管理重连 timer 或 PeerConnection map；
- 后端 response schema 变化会使生成检查或 type-check 失败；
- 新 Module 的关键行为可以不挂载整个页面完成测试。

---

### Q1. 建立与风险匹配的测试和 CI 门禁

**当前方案与问题**

当前实时会议已有针对三人连接矩阵、WebSocket 重连、信令恢复和策略的 Node 回归脚本，后端也有会议竞态、ASR 和 ICE 单测，这些测试对本次修复很有价值。但前端尚无统一的 Vitest/Playwright 测试体系，后端测试目录/忽略规则不统一，也未发现仓库 CI 工作流。自定义脚本不能替代真实浏览器、真实 TURN、数据库和队列集成测试。

**可执行方案**

1. PR 快速门禁：Ruff/format、pyright 或 mypy、pytest unit、Vue type-check、Vitest、build、secret scan、migration check。
2. 合并后集成：Testcontainers 启动 MySQL/Redis/MinIO，验证 API、outbox、Celery 和对象存储契约。
3. 每日/发布前 E2E：Playwright 启动多个真实 Chromium context，覆盖 2/4/8 人、强制 TURN、刷新、断网恢复、权限拒绝和音频轨道统计。
4. 容量测试：使用 k6/自定义 WebSocket 驱动测控制面；媒体压力应使用真实 WebRTC 客户端，不能用普通 HTTP 负载代替。
5. 测试遵守替代规则：本地可替代依赖优先运行真实轻量实例；远程自有依赖在端口后测试 Adapter；真正外部供应商才 mock。
6. 逐步删除重复、只锁定 Implementation 细节的测试，保留在深 Module Interface 上验证业务行为的测试。

**当前方案 vs 完整门禁**

| 维度 | 手工 + 定制回归脚本 | 分层 CI + 真实浏览器/依赖 |
|---|---|---|
| 优点 | 启动快，针对已知 bug 精确 | 覆盖环境契约，发布风险可量化 |
| 缺点 | 覆盖面窄，依赖人工执行 | CI 时间和维护成本增加，E2E 可能抖动 |

**验收标准**

- 所有 PR 在 10 分钟内得到快速门禁结果；
- 发布前 forced-relay 多浏览器测试为必过项；
- 失败 E2E 保留浏览器日志、WebRTC stats、后端 correlation ID，但不保留敏感媒体内容。

---

### O1. 可观测性、备份与生产安全基线

**当前方案与问题**

当前主要依赖 Loguru 日志、容器 healthcheck 和 Nginx 静态 `/health`。静态 Nginx 200 不能证明 FastAPI、MySQL、Redis、Celery、TURN relay 或外部模型可用。Compose 使用单机持久卷，但尚未形成可验证的备份恢复流程。安全方面仍需关注默认 JWT secret、配置占位值、上传内容、公共对象 URL、接口限流和审计。

**可执行方案**

1. 增加 `/livez`（仅进程存活）和 `/readyz`（关键依赖可服务）；外部 provider 不应全部作为 readiness 硬依赖，避免供应商故障使控制面整体下线。
2. 全链路生成 correlation ID，并在 meeting、connection、job、source revision 维度关联日志；采用结构化 JSON，生产禁止 SQL echo。
3. 指标至少覆盖：HTTP/WS 活跃数与错误、房间人数、ICE/媒体质量、TURN allocation/带宽、ASR queue/重连、Celery queue age、任务阶段、DB pool、RAG 延迟与命中。
4. 对关键链路接入 OpenTelemetry traces；严格控制高基数字段，不把 user_id、完整 query 或文本作为 metric label。
5. 每日备份 MySQL、对象存储清单、Chroma volume/manifest 和关键配置；每月至少在隔离环境执行一次恢复演练并记录 RPO/RTO。
6. 启动时校验生产 secret 和占位值，拒绝默认 JWT/数据库密码；敏感值使用 Docker secret 或外部 secret manager。
7. 增加登录、上传、会议创建、ICE 凭据、聊天和重任务 endpoint 的按用户/IP 限流；上传验证真实 MIME、大小和解压上限，必要时异步杀毒。
8. 对成员、文件、会议结束、知识库授权等敏感操作写不可变审计事件；日志脱敏。

**当前方案 vs 生产基线**

| 维度 | 容器日志 + 静态 health | SLI/trace + 可恢复部署 |
|---|---|---|
| 优点 | 成本低、部署简单 | 故障可定位、容量可规划、数据可恢复、安全可审计 |
| 缺点 | 只能看到结果，难找到跨链路原因 | 引入采集存储成本和告警治理工作 |

**验收标准**

- 一次“听不到声音”告警能关联 ICE 路径、媒体 stats、TURN 和房间事件；
- Celery worker 停止、Redis 不可用、TURN 无法 relay 时有不同告警；
- 从备份恢复到隔离环境的 RPO/RTO 达到约定值；
- 使用任何默认/占位生产密钥时容器拒绝启动。

## 6. 推荐执行顺序

### 阶段 0：下一次生产发布前（1 周内）

1. 完成 M0：人数上限、TURN quota、forced-relay 冒烟；
2. 完成 Q1 首期：把现有实时会议测试纳入 CI，并增加 lint/type-check/build；
3. 完成 O1 首期：真实 backend readiness、关键 secret 启动校验、MySQL 备份与恢复演练；
4. 修复对象下载 timeout 和固定临时文件名，这两项可以作为 S1 的独立小改动先交付。

### 阶段 1：建立可持续交付基础（2～4 周）

1. D1：Alembic baseline、连接预算、事务 Module；
2. J1：job/outbox 和确定性向量 ID；
3. S1：ObjectStore Interface、私有对象与旧 URL 迁移；
4. Q1 集成层：MySQL/Redis/MinIO/Celery 契约测试。

### 阶段 2：扩大实时会议规模（2～4 周）

1. 用压测确认 4 人 Mesh 基线并记录 SLO；
2. 执行 M1 的 SFU PoC、灰度和 8/16 人测试；
3. 同步推进 R2，使 SFU 音轨与转写时间线统一；
4. 只有要部署多个 FastAPI 副本时才执行 R1。

### 阶段 3：提升 AI 与知识库质量（持续）

1. G1：索引 manifest、reconciliation、golden set；
2. A1：按能力深化模型 Module，加入配额/成本/熔断；
3. F1：按业务变化频率逐个拆分前端 Feature，不做一次性目录重写；
4. O1：补齐 traces、SLO、告警和周期性灾备演练。

## 7. 暂不建议立即执行的改造

### 7.1 暂不因“现代化”直接迁移 Kubernetes

单机 Compose 对当前规模更简单、可理解、成本低。应先完成健康检查、备份、指标、无状态化和负载测试；只有当单机故障恢复、多副本调度或容量成为真实需求时再评估 Kubernetes。否则会增加控制面复杂度，却不自动解决应用内存状态、数据一致性或 TURN 可达性。

### 7.2 暂不直接自研 SFU

SFU 涉及 RTP/RTCP、NACK、拥塞控制、带宽估计、ICE/DTLS/SRTP、录制和兼容性。对本项目而言，成熟 SFU 的可靠性 Leverage 远高于自研；业务差异应留在 FastAPI 控制面，而不是复制媒体服务器实现。

### 7.3 暂不创建一个万能 Repository 或万能 AI Adapter

如果 Interface 只是把底层方法逐一转发，它会增加测试和导航成本而没有增加 Depth。应围绕业务用例或具有不同故障语义的能力设计 Module；没有两个真实实现或明确迁移时，不提前增加 Seam。

### 7.4 暂不只为替换技术而迁移 ChromaDB

优先解决确定性 ID、索引版本、重建、备份和质量评测。只有当实测并发、容量、过滤、HA 或运维限制不能满足 SLO 时，才用数据支持 pgvector/Qdrant 等迁移决策。

## 8. 决策触发条件

| 触发指标 | 建议决策 |
|---|---|
| 生产会议需要稳定支持 5 人以上 | 启动 M1 SFU，不再继续扩大 Mesh 上限 |
| FastAPI 需要两个及以上副本 | 启动 R1，禁止依赖单进程 room state |
| 转写重连后出现不可补回的 final 文本 | 启动 R2，并把 sequence 完整性列为 SLI |
| 任务人工重跑或重复向量每月出现 1 次以上 | 优先 J1，而不是继续增加异常捕获 |
| Chroma/MySQL 漂移无法在 30 分钟内自动修复 | 执行 G1 manifest/reconciliation |
| 单机资源持续超过 70% 或 RTO 不达标 | 先定位资源类型，再决定拆分/多副本/托管服务 |
| 一个 View 的改动反复影响三个以上无关功能 | 将该 Feature 提取为深 Module，并迁移测试面 |

## 9. 每项优化的完成定义

任何优化只有同时满足以下条件才算完成：

1. 有清晰的当前基线和目标 SLO，而不是“感觉更快/更稳定”；
2. Interface 比 Implementation 小，且 owner 明确；
3. 关键行为在 Module Interface 上有自动化测试；
4. 有生产指标、告警和日志脱敏方案；
5. 有数据/配置迁移、灰度和回滚步骤；
6. 更新 OpenAPI、部署文档、故障排查文档和相关 ADR；
7. 删除被替代的旧路径、feature flag 和不再有价值的测试，避免长期维护两套方案。

## 10. 建议拆分的首批 Issue

1. `[P0][realtime]` 限制 Mesh 房间为 4 人并返回明确错误；
2. `[P0][infra]` 对齐 coturn 端口池、total quota 与带宽上限；
3. `[P0][test]` 增加生产 forced-relay 浏览器冒烟并接入 CI；
4. `[P0][ops]` 增加 FastAPI live/readiness 与 MySQL 恢复演练；
5. `[P1][data]` 建立 Alembic baseline 和数据库连接预算；
6. `[P1][jobs]` 为知识文件解析增加 idempotency key 与 deterministic chunk ID；
7. `[P1][storage]` 提取 ObjectStore Interface，先落地 OSS/MinIO 契约测试；
8. `[P1][architecture]` 编写 SFU 选型 ADR，并完成 8 人 LiveKit PoC；
9. `[P1][realtime]` 设计 TranscriptEvent sequence 与断点续传协议；
10. `[P2][rag]` 建立索引 manifest、reconciliation 和首批 golden questions。

这些 Issue 应使用仓库规定的五角色 triage label vocabulary，并在涉及领域术语或关键架构选择时同步更新领域文档与 ADR。
