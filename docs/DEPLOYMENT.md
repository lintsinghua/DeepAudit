# DeepAudit v4.0.0 部署指南

生产 Compose 使用预构建镜像，源码 Compose 在本机构建前后端和基础沙箱。两种方式都使用 PostgreSQL 15 和 Redis 7，并会在 API 启动前执行 Alembic 迁移。

## 首次启动前

### 配置签名密钥

运行 `openssl rand -hex 32` 生成部署专用的 `SECRET_KEY`，保存到受保护的配置中。所有后端副本、迁移任务和后续重启都应使用相同值。它用于 JWT 签名和凭据加密。缺失、少于 32 字节或仍使用旧示例值时，后端会拒绝启动。

升级前核对旧后端实际使用的密钥。沿用已有的强密钥。如果必须换钥，先备份并准备重新配置模型、Git 和 SSH 凭据。换钥会使旧会话失效。使用过公开密钥的实例应轮换可能暴露的凭据。

### 初始化管理员

首次启动需设置 `BOOTSTRAP_ADMIN_EMAIL` 和 `BOOTSTRAP_ADMIN_PASSWORD`。选择未注册的邮箱和专用密码，密码至少 12 个字符且最多 72 个 UTF-8 字节。已有可用管理员时会保留该账户。升级会停用仍在使用旧默认密码的演示账户，并保留其项目与审计记录。如果这是唯一管理员，升级前配置新管理员。

首次登录成功后可移除初始化变量并重新创建后端容器。设置 `PUBLIC_REGISTRATION_ENABLED=false` 可关闭公开注册。

## 使用预构建镜像

在运行 Compose 的 shell 中导出上述三个变量，以及 `LLM_PROVIDER`、`LLM_MODEL` 和 `LLM_API_KEY`。生产清单转发通用模型密钥，使用 OpenRouter 时可将其密钥填入 `LLM_API_KEY`。也可在本地受保护的配置文件保存这些值，调用 Compose 时传入 `--env-file 文件名`。

```bash
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.yml -o docker-compose.prod.yml
docker compose -f docker-compose.prod.yml up -d
docker compose -f docker-compose.prod.yml ps -a
```

国内可通过南京大学 GHCR 镜像站拉取镜像。

```bash
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.cn.yml -o docker-compose.prod.cn.yml
docker compose -f docker-compose.prod.cn.yml up -d
```

`db-migrate` 成功退出后后端启动。浏览器访问 `http://localhost:3000`，API 健康检查为 `http://localhost:8000/health`。生产清单在容器网络内提供 Redis。如启用密码，请向 Redis 和后端传入同一 `REDIS_PASSWORD`。

## 从源码部署

```bash
git clone --branch master https://github.com/lintsinghua/DeepAudit.git
cd DeepAudit
cp backend/env.example backend/.env
```

在 `backend/.env` 中填写密钥、管理员和模型配置，再从仓库根目录启动。

```bash
docker compose up -d --build
docker compose ps -a
docker compose logs --tail=80 backend
```

开发用的 `docker-compose.override.yml` 会额外启动 Adminer。仅需本地开发后端时，参见[后端开发指南](../backend/README.md)。前端开发使用 `frontend/` 下的 `pnpm install` 和 `pnpm dev`，默认端口为 5173。

## 模块化沙箱镜像

默认部署只准备基础镜像。请在后端连接的 Docker 主机上按需拉取扩展，再新建审计任务。以生产清单的 `latest` 为例，Java 项目只需执行第一条。

```bash
docker pull ghcr.io/lintsinghua/deepaudit-sandbox:jvm-go-latest
docker pull ghcr.io/lintsinghua/deepaudit-sandbox:native-latest
docker pull ghcr.io/lintsinghua/deepaudit-sandbox:deep-latest
```

后端优先使用下表中的本地构建标签，再查找与 `SANDBOX_IMAGE` 同仓库、同版本的扩展标签（`<扩展名>-<基础镜像标签>`）。国内生产清单请把命令中的 `ghcr.io` 换成 `ghcr.nju.edu.cn`。源码部署默认也能识别上面的 GHCR 标签。任务不会自动下载镜像，更新基础镜像后请同步拉取需要的扩展。

Release 发布版本标签和 `latest`，手动 Docker Publish 勾选沙箱时只发布指定标签及对应扩展。预构建的 `deep` 包含 Joern，不含 CodeQL。使用 CodeQL 或 v4.0.4 等尚未提供扩展的版本时，请在对应版本的源码根目录按下表构建。

| 任务模式 / 语言 | 构建命令 | 路由器使用的镜像 |
| :--- | :--- | :--- |
| `standard` 基础 | `bash docker/sandbox/build.sh base` | `deepaudit/sandbox-base:latest` |
| `standard`，Java / Kotlin / Go | `bash docker/sandbox/build.sh jvm-go` | `deepaudit/sandbox-jvm-go:latest` |
| `standard`，C / C++ / Rust | `bash docker/sandbox/build.sh native` | `deepaudit/sandbox-native:latest` |
| `deep_joern`，Joern CPG | `bash docker/sandbox/build.sh deep` | `deepaudit/sandbox-deep:latest` |
| `deep_codeql`，已获许可的 CodeQL | `bash docker/sandbox/build.sh deep --with-codeql` | 同一 `deepaudit/sandbox-deep:latest`，构建时加入 CLI 与查询包 |

构建扩展时脚本会按需补建基础镜像。构建阶段需要下载依赖，任务容器运行时断网。缺少语言扩展会回退到基础镜像并提示原因，缺少基础镜像时只使用可用的源码索引能力。[安全工具与许可](SECURITY_TOOLS_SETUP.md)

## 反向代理、缓存与升级

- **SPA 缓存。** Nginx 对 `/index.html` 及回退到入口页的前端路由发送 `Cache-Control: no-cache, no-store, must-revalidate`。带哈希的 JS/CSS 可长期缓存。额外的网关或 CDN 也需保留这一区别。[Nginx 配置](../frontend/nginx.conf)
- **事件流。** 对 `/api/` 转发到后端，关闭响应缓冲与代理缓存，保留长连接。否则日志可能等到缓冲区填满才显示。
- **升级。** 备份 PostgreSQL 和上传卷，核对持久化密钥。在使用的生产清单上运行 `docker compose -f docker-compose.prod.yml pull` 与 `docker compose -f docker-compose.prod.yml up -d`，国内清单替换为对应文件名。核对迁移服务退出码、API 健康及工作台事件。v3 历史任务继续以只读方式查看。[部署验收清单](AGENT_DEPLOYMENT_CHECKLIST.md)

## 常见部署排障速查

| 现象 | 常见原因 | 排查与解决 |
| :--- | :--- | :--- |
| `docker compose up -d` 提示 `backend is unhealthy` 或登录页提示无法连接后端 | `backend/.env` 中 `SECRET_KEY` 留空/不足 32 字节，或首次启动未配置 `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD`（12–72 UTF-8 字节） | 执行 `docker compose logs --tail=80 backend` 查看具体报错，补齐配置后重新执行 `docker compose up -d`。 |
| 配置局域网或公网 HTTP Ollama 时测试连接被策略拦截 | 默认仅允许内置地址与公网 HTTPS，防止 SSRF 与凭据泄漏 | 在 `backend/.env` 中设置 `OLLAMA_BASE_URL=http://<host>:11434/v1`（推荐，不影响其他公网 HTTPS 中转站），或将其加入 `MODEL_ALLOWED_ENDPOINTS`；个人单机/受信任隔离环境也可显式开启 `ALLOW_PRIVATE_MODEL_ENDPOINTS=true` 后重启后端。 |
| 配置 Kimi / 官方平台自定义地址被拦截 | 官方域名仅接受完整基础路径（如 `https://api.moonshot.cn/v1`），或 `MODEL_ALLOWED_ENDPOINTS` 非空触发了严格白名单 | 使用官方默认端点时直接留空 Base URL；如需自定义 HTTPS 中转且此前为 Ollama 配置过 `MODEL_ALLOWED_ENDPOINTS`，改为配置 `OLLAMA_BASE_URL` 并留空 `MODEL_ALLOWED_ENDPOINTS`。 |
| ZIP 上传后解压报单文件/总体积配额超限 | 压缩包内包含超大源码/数据文件超过 `ZIP_MAX_FILE_BYTES`（默认 100 MB）或总解压超 `ZIP_MAX_EXTRACTED_BYTES`（默认 2 GB） | 按报错中的具体文件名排除大文件后重新打包，或在 `backend/.env` 中调大对应 `ZIP_MAX_*` 参数（注意 `MAX_FILE_SIZE_BYTES` 仅控制逐文件扫描跳过阈值，不控制 ZIP 解压）。 |
