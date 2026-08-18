# Meetily 2 核 2G 域名与 HTTPS 部署说明

本文是当前生产部署基准：网站主入口为 `https://meetilyai.cn`，`www.meetilyai.cn` 自动跳转到根域，会议使用 `turn.meetilyai.cn` 提供 STUN/TURN。

## 1. 当前服务配置

| 服务 | 内存上限 | 内存预留 | 说明 |
| --- | ---: | ---: | --- |
| Nginx | 48MiB | 24MiB | 80 跳转、443 HTTPS、API/WSS 代理 |
| FastAPI | 416MiB | 256MiB | 单 Uvicorn worker |
| Celery | 352MiB | 192MiB | solo pool，单任务并发 |
| MySQL | 256MiB | 160MiB | buffer pool 128MiB，最大连接数 30 |
| Redis | 80MiB | 48MiB | `maxmemory` 48MiB |
| Coturn | 48MiB | 24MiB | 32 个 UDP relay 端口 |

FastAPI、MySQL 和 Redis 只通过 Docker 内部网络访问，不映射到公网。

## 2. DNS 与安全组

DNS 记录：

| 主机记录 | 类型 | 记录值 |
| --- | --- | --- |
| `@` | A | ECS 公网 IPv4 |
| `www` | CNAME 或 A | `meetilyai.cn` 或 ECS 公网 IPv4 |
| `turn` | A | ECS 公网 IPv4 |

验证：

```bash
getent ahostsv4 meetilyai.cn
getent ahostsv4 www.meetilyai.cn
getent ahostsv4 turn.meetilyai.cn
```

安全组入方向只开放：

| 端口 | 协议 | 来源 | 用途 |
| --- | --- | --- | --- |
| 80 | TCP | `0.0.0.0/0` | HTTP 跳转及证书验证 |
| 443 | TCP | `0.0.0.0/0` | HTTPS 与 WSS |
| 3478 | TCP/UDP | `0.0.0.0/0` | STUN/TURN |
| 49152-49183 | UDP | `0.0.0.0/0` | TURN relay |
| 22 | TCP | 管理员固定 IP | SSH |

不要向公网开放 31818、3306 或 6379。

## 3. HTTPS 证书

证书必须同时覆盖根域和 `www`。服务器当前项目目录为 `/root/meetily`：

```bash
cd /root/meetily
docker compose stop nginx

sudo certbot certonly \
  --standalone \
  --cert-name meetilyai.cn \
  -d meetilyai.cn \
  -d www.meetilyai.cn \
  --email <你的邮箱> \
  --agree-tos \
  --no-eff-email
```

尖括号仅表示占位符，实际执行时邮箱不能带 `<` 或 `>`。如果 `sudo certbot certificates` 已显示证书有效，可以跳过签发命令。

验证证书：

```bash
sudo certbot certificates
sudo test -r /etc/letsencrypt/live/meetilyai.cn/fullchain.pem
sudo test -r /etc/letsencrypt/live/meetilyai.cn/privkey.pem
```

`live` 中的证书是指向 `archive` 的符号链接，因此 Compose 必须只读挂载整个 `/etc/letsencrypt`。

## 4. 服务器环境变量

保留服务器 `.env` 中原有数据库、JWT、OSS 和模型密钥，只更新以下项目：

```ini
CORS_ORIGINS=https://meetilyai.cn,https://www.meetilyai.cn

COTURN_REALM=turn.meetilyai.cn
COTURN_EXTERNAL_IP=<ECS公网IPv4>
WEBRTC_STUN_URLS=stun:turn.meetilyai.cn:3478
WEBRTC_TURN_URLS=turn:turn.meetilyai.cn:3478?transport=udp,turn:turn.meetilyai.cn:3478?transport=tcp
WEBRTC_REQUIRE_TURN=true
COTURN_CREDENTIAL_TTL_SECONDS=86400
COTURN_MIN_PORT=49152
COTURN_MAX_PORT=49183
```

`COTURN_EXTERNAL_IP` 必须是数字公网 IPv4。不要重新生成 `.secrets/coturn_shared_secret`，也不要提交 `.env` 或 `.secrets`。

## 5. 项目配置

项目已完成以下切换：

- `frontend/Dockerfile` 将 `nginx/nginx.https.conf` 复制为默认配置并声明 80/443。
- `docker-compose.yml` 发布 80/443，并将 `/etc/letsencrypt` 只读挂载进 Nginx。
- `nginx/nginx.https.conf` 将 HTTP 和 `www` 统一跳转到 `https://meetilyai.cn`。
- `.env.production` 提供正式域名与 TURN 模板；服务器 `.env` 仍需填写实际公网 IP。

## 6. 构建与部署

先校验，再替换正在运行的 Nginx：

```bash
cd /root/meetily

docker compose config
docker compose build nginx
docker compose run --rm --no-deps nginx nginx -t
docker compose up -d --build
docker compose exec nginx nginx -t
docker compose ps
```

如果预检提示无法解析 `backend`，先确认后端容器在运行，然后重试：

```bash
docker compose ps backend
```

查看日志和资源：

```bash
docker compose logs --tail=100 nginx backend celery-worker mysql redis coturn
docker stats --no-stream
free -h
```

## 7. 上线验证

```bash
curl -I http://meetilyai.cn
curl -I http://www.meetilyai.cn
curl -I https://meetilyai.cn
curl -I https://www.meetilyai.cn
curl https://meetilyai.cn/health
```

预期结果：

- 两个 HTTP 地址均 301 到 `https://meetilyai.cn`。
- `https://www.meetilyai.cn` 301 到 `https://meetilyai.cn`。
- 根域 HTTPS 正常返回，`/health` 返回 `OK`。
- API 使用同源 `/api/v1`，会议 WebSocket 自动使用 `wss://meetilyai.cn`。

检查证书 SAN：

```bash
openssl s_client \
  -connect meetilyai.cn:443 \
  -servername meetilyai.cn </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -issuer -dates -ext subjectAltName
```

证书必须同时包含 `DNS:meetilyai.cn` 和 `DNS:www.meetilyai.cn`。

## 8. Certbot 1.21 自动续期

Ubuntu 22.04 apt 安装的 Certbot 1.21 已创建 `certbot.timer`，但 standalone 续期时必须临时释放 80 端口。使用续期 hook 目录让 Certbot 自动停止并恢复容器。

创建 `/etc/letsencrypt/renewal-hooks/pre/meetily-stop-nginx.sh`：

```sh
#!/bin/sh
/usr/bin/docker compose \
  -f /root/meetily/docker-compose.yml \
  --project-directory /root/meetily \
  stop nginx
```

创建 `/etc/letsencrypt/renewal-hooks/post/meetily-start-nginx.sh`：

```sh
#!/bin/sh
/usr/bin/docker compose \
  -f /root/meetily/docker-compose.yml \
  --project-directory /root/meetily \
  start nginx
```

授权并验证：

```bash
sudo chmod 755 \
  /etc/letsencrypt/renewal-hooks/pre/meetily-stop-nginx.sh \
  /etc/letsencrypt/renewal-hooks/post/meetily-start-nginx.sh

command -v docker
sudo certbot renew --dry-run
docker compose ps nginx
curl -I https://meetilyai.cn
systemctl list-timers --all | grep certbot
```

如果 `command -v docker` 不是 `/usr/bin/docker`，同步修改两个 hook 中的路径。

## 9. 回滚

如果 HTTPS Nginx 无法启动：

1. 查看 `docker compose logs nginx` 和 `docker compose exec nginx nginx -t`。
2. 确认证书及私钥路径可读。
3. 临时将 `frontend/Dockerfile` 切回 `nginx/nginx.conf` 和 `EXPOSE 80`。
4. 从 Compose 移除 443 与证书挂载，重新构建 Nginx。

普通 `docker compose down` 不会删除数据卷；不要执行 `docker compose down -v`。
