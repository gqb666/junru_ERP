# 云端试用站的 HTTPS 入口

员工直接使用 HTTPS 域名和高端口。网关通过 Docker 只映射这个端口。域名请求经专用 Unix 套接字到达应用，回环的 17321 端口供管理通道使用。试用站的 MySQL 仅通过容器内的本地套接字连接。不要转发管理接口、快登、关机或本地授权回调。MCP 客户端使用网站「MCP 接入」中给出的 HTTPS 地址和个人令牌。

## 切换版本

1. 从私有仓库取得经校验的发布目录。下文的 RELEASE 为该目录的绝对路径。PUBLIC_NAME 使用已解析的完整域名，PUBLIC_IP 为对应公网 IPv4，PUBLIC_PORT 为外部映射的高端口。部署账号需拥有专用目录和 Docker 权限。
2. 云端目录为 ~/junru-worker/public-edge。证书目录 certs 下的 tls.pem 与 tls.key 供原 IP 入口使用，该入口只跳到域名首页。域名证书由 Certbot 写入 config/live/junru-public。证书私钥、独立连接器、管理员口令和网关配置留在服务器或指定的管理员设备。
3. 首次开通先运行 prepare。脚本验证域名、证书链和密钥配对，检查网关语法，写入权限受限的站点配置。运行应用发布脚本后，先在内部验证健康状态和测试库。只在首次部署空白试用库时使用 owner_init.py 从标准输入读取 Argon2id 口令摘要，交给管理员的初始密码在指定 Windows 账户下加密保存。管理员首次通过公网登录时必须换密。已有账号不重复初始化。
4. 启动入口。已运行时执行语法检查并平滑重载。后续应用发布保持相同的入口配置。域名或端口变化要另行迁移，不能覆盖未知站点。

```sh
umask 077
python3 -I "$RELEASE/cloud/edge.py" prepare --ip "$PUBLIC_IP" --domain "$PUBLIC_NAME" --port "$PUBLIC_PORT"
python3 -I "$RELEASE/cloud/site.py"
# 首次部署时先经受保护的标准输入初始化空白负责人账号。
python3 -I "$RELEASE/cloud/edge.py" start
curl --fail --silent --show-error "https://$PUBLIC_NAME:$PUBLIC_PORT/api/health"
```

外网核对证书主机名和有效期，健康结果应显示 cloud、public 和 trial，未登录访问业务状态应返回 401。用浏览器核对登录、首次改密和退出。若需隔离公网请求，先停 junru-trial-https，保留回环站点。应用发布脚本会在启动验证失败后恢复旧容器。网关单独回退时使用上一个已验证的同域名配置和证书重新加载。

## 证书续期

使用手动 DNS 验证。当前部署没有自动更新 DNS 的权限。建议在证书到期前 30 天检查。以下步骤使用部署目录中已安装的 Certbot，在两个私有终端操作。保留现有 A 记录。域名证书续签期间，正在使用的证书仍可服务。

在第一个终端运行以下命令。若 Certbot 提示暂时无需续签，不必添加记录。

```sh
cd "$HOME/junru-worker/public-edge"
umask 077
cp "$RELEASE/cloud/dns_wait.py" ./dns_wait.py
docker run --rm --pull=never --user 1000:1000 --read-only --cap-drop=ALL \
  --security-opt no-new-privileges --memory=300m --pids-limit=28 \
  --tmpfs /tmp:rw,nosuid,nodev,size=140m,mode=1777 \
  -e PYTHONPATH=/acme/packages -e HOME=/tmp -e PUBLIC_NAME="$PUBLIC_NAME" \
  -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/acme" python:3.11-slim \
  python -B /acme/packages/bin/certbot renew --cert-name junru-public \
  --config-dir /acme/config --work-dir /acme/work --logs-dir /acme/work/logs \
  --non-interactive --manual-auth-hook 'python -B /acme/dns_wait.py'
```

在第二个终端确认 work/current-dns.txt 的更新时间属于本次请求，将其中的值放在 _acme-challenge 加完整站点域名的 TXT 记录下。逐个向该域名的权威 DNS 服务器查询，确认均返回本轮精确值后再执行以下命令。

```sh
cd "$HOME/junru-worker/public-edge"
cp work/current-dns.txt work/verified-dns.txt
```

等待首个终端成功退出。核对 config/live/junru-public/cert.pem 的新到期时间，再依次执行 prepare 和 start。相同域名和端口的常规续期无需重启业务应用。检查外网证书与新证书指纹相同后可清理本轮 TXT 值。若验证失败，保留正在运行的入口，核对记录、权威 DNS 和签发日志。
