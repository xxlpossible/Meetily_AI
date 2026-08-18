# Meetily 2 核 2G IP 测试部署说明

> **历史配置：** ICP 备案已经完成，当前生产入口已切换到 `https://meetilyai.cn`。本文仅保留用于排障或临时回退；正常部署请使用 [域名与 HTTPS 部署说明](./DEPLOY_2C2G_WWW_DOMAIN.md)。

本文用于 ICP 备案期间，将 Meetily 以 `http://<ECS公网IP>` 部署到 2 核 2G 阿里云 ECS 进行资源与基础功能测试。当前配置不启用域名、HTTPS、443 端口或证书挂载。

## 1. 当前运行模式

- 网站入口：`http://<ECS公网IP>`
- Nginx：仅监听 80，使用 `nginx/nginx.conf`
- 前端 API：同源 `/api/v1`
- 前端 WebSocket：自动使用 `ws://<ECS公网IP>`
- 后端、MySQL、Redis：只允许 Docker 内部网络访问
- Coturn：使用 ECS 公网 IP 提供 STUN/TURN

浏览器通常要求 HTTPS 才能使用麦克风等安全上下文能力。因此 IP + HTTP 适合验证登录、知识库、普通接口、资源占用和基础连通性，不应作为会议麦克风/WebRTC 完整验收环境。完整会议能力应在备案完成并启用 HTTPS 后复测。

## 2. 2G 内存预算

| 服务 | 内存上限 | 内存预留 | 关键调整 |
| --- | ---: | ---: | --- |
| Nginx | 64MiB | 32MiB | 仅监听 80 |
| FastAPI | 640MiB | 384MiB | 单 Uvicorn worker |
| Celery | 320MiB | 192MiB | 并发数 2 |
| MySQL | 384MiB | 256MiB | buffer pool 256MiB，最大连接数 50 |
| Redis | 96MiB | 64MiB | `maxmemory` 64MiB |
| Coturn | 64MiB | 32MiB | IP 形式的 STUN/TURN |

容器内存上限合计为 1568MiB，约为宿主机保留 480MiB。建议再配置 2G swap 保护短时峰值。

## 3. 上线前备份

降配 ECS 前先创建系统盘快照，并备份 MySQL：

```bash
cd /home/meetily/meetily
docker compose exec -T mysql sh -c \
  'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' \
  > "mysql-backup-$(date +%Y%m%d-%H%M%S).sql"
```

确认备份文件存在且非空后再执行 ECS 降配。

## 4. 配置 2G swap

先检查现有 swap：

```bash
free -h
```

如果没有足够的 swap，再创建 2G swap：

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

## 5. 配置服务器 `.env`

保留服务器 `.env` 中现有数据库、OSS、JWT 和模型密钥，只修改或补充以下配置。将示例 IP 替换为真实 ECS 公网 IPv4：

```ini
# 前端与 API 由同一个 Nginx 提供，属于同源请求。
CORS_ORIGINS=

# IP 测试阶段 Coturn realm 和 external-ip 均使用公网 IPv4。
COTURN_REALM=<ECS公网IPv4>
COTURN_EXTERNAL_IP=<ECS公网IPv4>
WEBRTC_STUN_URLS=stun:<ECS公网IPv4>:3478
WEBRTC_TURN_URLS=turn:<ECS公网IPv4>:3478?transport=udp,turn:<ECS公网IPv4>:3478?transport=tcp
WEBRTC_REQUIRE_TURN=true
COTURN_CREDENTIAL_TTL_SECONDS=86400
COTURN_MIN_PORT=49152
COTURN_MAX_PORT=50175
```

`COTURN_EXTERNAL_IP` 必须是数字形式的公网 IPv4，不能填写容器 IP、私网 IP 或尚未生效的域名。

如果还没有 Coturn 密钥，在项目目录执行：

```bash
mkdir -p .secrets
openssl rand -hex 32 > .secrets/coturn_shared_secret
chmod 600 .secrets/coturn_shared_secret
```

`.env` 和 `.secrets` 已被 Git 与 Docker 构建上下文排除，不要手动提交。

## 6. 阿里云安全组

IP 测试阶段需要以下入方向规则：

| 端口 | 协议 | 来源 | 用途 |
| --- | --- | --- | --- |
| 80 | TCP | `0.0.0.0/0` | 测试网站 |
| 3478 | TCP/UDP | `0.0.0.0/0` | STUN/TURN |
| 49152-50175 | UDP | `0.0.0.0/0` | TURN relay |
| 22 | TCP | 管理员固定 IP | SSH |

当前不需要开放 443。删除或禁用 31818、3306 和 6379 的公网入方向规则。

## 7. 校验并启动

在服务器项目目录执行：

```bash
cd /home/meetily/meetily
docker compose config
docker compose up -d --build
docker compose ps
```

`docker compose config` 如果提示 `COTURN_REALM` 或 `COTURN_EXTERNAL_IP` 缺失，说明服务器 `.env` 尚未填写完整，不要跳过该错误。

## 8. 验证

基础访问：

```bash
curl -i http://<ECS公网IPv4>/health
curl -I http://<ECS公网IPv4>
```

资源与日志：

```bash
docker stats --no-stream
free -h
docker compose logs --tail=100 nginx backend celery-worker mysql redis coturn
```

检查以下项目：

- `/health` 返回 `OK`。
- 首页、登录、知识库和普通 API 请求正常。
- 31818、3306、6379 无法从公网直接连接。
- 所有容器均为 `Up`，MySQL 和 Coturn 健康检查正常。
- 容器没有持续逼近内存上限，宿主机没有频繁使用大量 swap。

## 9. OOM 排查

```bash
docker inspect <容器名> --format '{{.State.OOMKilled}}'
dmesg -T | grep -i -E 'oom|killed process'
```

如果 Celery OOM，先减少同时上传和解析的文件数量。如果 FastAPI 或 Celery 在单任务场景仍频繁 OOM，不要同时调高所有容器上限；应考虑暂停非必要 Worker、迁移 MySQL，或恢复 2 核 4G。

## 10. 备案完成后的切换

按照 [meetilyai.cn HTTPS 部署说明](./DEPLOY_2C2G_WWW_DOMAIN.md) 完成 DNS、证书、Nginx、443 和环境变量切换，并重新验证会议麦克风与 WSS。
