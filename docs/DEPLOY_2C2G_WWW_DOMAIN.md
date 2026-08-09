# Meetily 2 核 2G 与 `www.meetilyai.cn` 部署说明

> **暂不启用：** `www.meetilyai.cn` 正在进行 ICP 备案。当前测试环境使用 IP + HTTP，本文件仅保留为备案完成后的上线指南。当前部署请参考 [2 核 2G IP 测试部署说明](./DEPLOY_2C2G_IP_TEST.md)。

本文说明如何将 Meetily 从 2 核 4G 调整到 2 核 2G，并使用 `https://www.meetilyai.cn` 作为正式网站入口。

## 1. 本次项目配置

生产环境由以下容器组成：Nginx、FastAPI、Celery、MySQL、Redis 和 Coturn。2G 内存下的容器上限合计为 1568MiB，预留约 480MiB 给 Ubuntu、Docker daemon 和文件缓存。

| 服务 | 内存上限 | 内存预留 | 关键调整 |
| --- | ---: | ---: | --- |
| Nginx | 64MiB | 32MiB | 开放 80/443 |
| FastAPI | 640MiB | 384MiB | 保持单 Uvicorn worker |
| Celery | 320MiB | 192MiB | 并发从 4 降至 2 |
| MySQL | 384MiB | 256MiB | buffer pool 256MiB，最大连接数 50 |
| Redis | 96MiB | 64MiB | `maxmemory` 64MiB |
| Coturn | 64MiB | 32MiB | 保留公网中继能力 |

FastAPI、MySQL 和 Redis 端口不再映射到宿主机公网，只允许容器通过 `meetily-net` 内部网络访问。

## 2. 变配前备份

ECS 降配会重启或停止实例。先在服务器上备份数据库，并为 ECS 创建快照：

```bash
cd /home/meetily/meetily
docker compose exec -T mysql sh -c \
  'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' \
  > "mysql-backup-$(date +%Y%m%d-%H%M%S).sql"
```

确认备份文件非空后，再在阿里云控制台创建系统盘快照并安排维护窗口。

## 3. 配置宿主机 swap

2G 内存必须配置 swap 作为峰值保护。以下命令创建 2G swap；如果服务器已经存在足够的 swap，不要重复执行：

```bash
free -h
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

swap 只能降低突发 OOM 风险，不能代替物理内存。应避免同时处理多个大型知识库文件和长会议录音。

## 4. 配置 DNS

在域名 DNS 控制台添加以下记录：

| 主机记录 | 类型 | 记录值 |
| --- | --- | --- |
| `www` | A | ECS 公网 IPv4 |
| `turn` | A | ECS 公网 IPv4 |

`turn.meetilyai.cn` 必须直接解析到 ECS 公网 IP，不能放在普通 HTTP 反向代理或 CDN 后面。

本配置只将 `www.meetilyai.cn` 作为网站入口。如果需要让 `meetilyai.cn` 自动跳转到 `www`，需要额外添加根域 DNS、为证书增加 `meetilyai.cn`，再给 Nginx 添加根域跳转服务块。

中国内地 ECS 对公网提供网站服务时，应先完成所需的 ICP 备案流程。

## 5. 配置阿里云安全组

入方向仅开放业务需要的端口：

| 端口 | 协议 | 来源 | 用途 |
| --- | --- | --- | --- |
| 80 | TCP | `0.0.0.0/0` | HTTP 跳转与证书验证 |
| 443 | TCP | `0.0.0.0/0` | HTTPS 网站与 WSS |
| 3478 | TCP/UDP | `0.0.0.0/0` | TURN/STUN |
| 49152-50175 | UDP | `0.0.0.0/0` | TURN relay |
| 22 | TCP | 管理员固定 IP | SSH 管理 |

删除或禁用 31818、3306 和 6379 的公网入方向规则。

## 6. 配置生产环境变量

首次部署时从模板创建 `.env`；已有 `.env` 时只补充或修改下面列出的配置，不要覆盖现有密钥：

```bash
cd /home/meetily/meetily
cp .env.production .env
chmod 600 .env
```

编辑 `.env`：

```ini
CORS_ORIGINS=https://www.meetilyai.cn

COTURN_REALM=turn.meetilyai.cn
COTURN_EXTERNAL_IP=<ECS公网IPv4>
WEBRTC_STUN_URLS=stun:turn.meetilyai.cn:3478
WEBRTC_TURN_URLS=turn:turn.meetilyai.cn:3478?transport=udp,turn:turn.meetilyai.cn:3478?transport=tcp
WEBRTC_REQUIRE_TURN=true
COTURN_CREDENTIAL_TTL_SECONDS=86400
COTURN_MIN_PORT=49152
COTURN_MAX_PORT=50175
```

`COTURN_EXTERNAL_IP` 必须填写数字形式的公网 IPv4，不能填写域名、容器 IP 或私网 IP。

生成 Coturn 密钥：

```bash
mkdir -p .secrets
openssl rand -hex 32 > .secrets/coturn_shared_secret
chmod 600 .secrets/coturn_shared_secret
```

不要将 `.env` 或 `.secrets` 上传到 Git。

## 7. 首次签发 HTTPS 证书

确认 `www.meetilyai.cn` 已解析到 ECS 后，先停止占用 80 端口的 Nginx，再使用 Certbot standalone 模式签发证书：

```bash
cd /home/meetily/meetily
docker compose stop nginx || true
sudo apt update
sudo apt install -y certbot
sudo certbot certonly --standalone \
  -d www.meetilyai.cn \
  --email <你的邮箱> \
  --agree-tos \
  --no-eff-email
```

确认以下文件存在：

```bash
sudo ls -l /etc/letsencrypt/live/www.meetilyai.cn/fullchain.pem
sudo ls -l /etc/letsencrypt/live/www.meetilyai.cn/privkey.pem
```

Nginx 容器会以只读方式挂载整个 `/etc/letsencrypt` 目录，从而正确访问证书文件及其位于 `archive` 目录中的符号链接目标。

## 8. 构建并启动

证书存在后，先将 `frontend/Dockerfile` 中的 Nginx 配置切换为：

```dockerfile
COPY nginx/nginx.https.conf /etc/nginx/conf.d/default.conf
EXPOSE 80 443
```

然后在 `docker-compose.yml` 的 Nginx 服务中增加：

```yaml
ports:
  - "80:80"
  - "443:443"
volumes:
  - /etc/letsencrypt:/etc/letsencrypt:ro
  - ./certbot/www:/var/www/certbot:ro
```

完成这些切换后再构建生产镜像：

```bash
cd /home/meetily/meetily
mkdir -p certbot/www
docker compose config
docker compose up -d --build
docker compose ps
```

检查日志和资源占用：

```bash
docker compose logs --tail=100 nginx backend celery-worker mysql redis coturn
docker stats --no-stream
free -h
```

## 9. 验证清单

```bash
curl -I http://www.meetilyai.cn
curl -I https://www.meetilyai.cn
curl https://www.meetilyai.cn/health
```

预期结果：

- HTTP 返回 301，跳转到 `https://www.meetilyai.cn`。
- HTTPS 证书域名为 `www.meetilyai.cn`。
- `/health` 返回 `OK`。
- 浏览器 API 请求使用 `/api/v1`，会议 WebSocket 自动使用 `wss://www.meetilyai.cn`。
- `docker stats` 中所有容器没有持续逼近内存上限。

如果容器被 OOM kill，可执行：

```bash
docker inspect <容器名> --format '{{.State.OOMKilled}}'
dmesg -T | grep -i -E 'oom|killed process'
```

优先减少同时执行的文件解析任务；不要直接把所有容器上限一起调高。若 FastAPI 或 Celery 在正常单任务场景仍超过上限，2G 规格不适合当前工作负载，应考虑将 MySQL 迁移到 RDS，或恢复 4G 内存。

## 10. 证书自动续期

项目已将宿主机 `certbot/www` 挂载为 Nginx 的 ACME webroot。首次签发后可测试 webroot 续期：

```bash
sudo certbot renew --dry-run --webroot \
  --webroot-path /home/meetily/meetily/certbot/www
```

续期成功后添加定时任务：

```bash
(sudo crontab -l 2>/dev/null; echo \
  "20 3 * * * certbot renew --quiet --webroot --webroot-path /home/meetily/meetily/certbot/www --deploy-hook 'docker compose -f /home/meetily/meetily/docker-compose.yml exec -T nginx nginx -s reload'") \
  | sudo crontab -
```

如果实际项目目录不是 `/home/meetily/meetily`，必须同步替换以上路径。

## 11. 回滚

如果降配后服务无法稳定运行：

1. 停止高内存任务，保留数据库和基础 API。
2. 查看 `docker stats`、容器日志和 OOM 记录。
3. 恢复 ECS 到 2 核 4G，重启实例。
4. 必要时使用变配前快照和 MySQL 备份恢复。

容器数据保存在命名卷中，普通的 `docker compose down` 不会删除数据。不要执行 `docker compose down -v`。
