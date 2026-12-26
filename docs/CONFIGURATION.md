# DeepAudit v4.0.0 配置说明

源码部署将后端配置放在 `backend/.env`。新实例可从 `backend/env.example` 复制模板。生产 Compose 通过其 `backend.environment` 中声明的变量向容器传值。任务的审计范围、并发和预算则在创建任务时设置。

## 服务启动

| 配置 | 用途 |
| :--- | :--- |
| `SECRET_KEY` | 必填。用 `openssl rand -hex 32` 生成并持久保存。所有后端副本和迁移进程使用同一密钥签发 JWT、加密凭据。 |
| `BOOTSTRAP_ADMIN_EMAIL`、`BOOTSTRAP_ADMIN_PASSWORD` | 首次启动或升级后没有可用管理员时，用未注册的邮箱创建管理员。密码至少 12 个字符、最多 72 个 UTF-8 字节。 |
| `PUBLIC_REGISTRATION_ENABLED` | 设为 `false` 关闭公开注册，管理员仍可管理账户。 |
| `DATABASE_URL` | 完整的异步 PostgreSQL 连接串，优先于 `POSTGRES_SERVER`、`POSTGRES_USER`、`POSTGRES_PASSWORD` 和 `POSTGRES_DB`。本地从源码运行时数据库主机通常为 `localhost`，Compose 内为 `db`。 |
| `REDIS_URL`、`REDIS_PASSWORD` | 本地通常为 `redis://localhost:6379/0`，Compose 内为 `redis://redis:6379/0`。启用认证时后端和 Redis 使用相同密码。 |

升级时应核对正在运行的密钥和管理员状态。[签名密钥与管理员初始化](DEPLOYMENT.md#配置签名密钥)

## 模型与端点

| 配置 | 运行时含义 |
| :--- | :--- |
| `LLM_PROVIDER`、`LLM_MODEL` | 选择提供商和模型 ID。模型留空时使用适配器的默认值，固定模型 ID 可重复同一路由的评测。 |
| `LLM_API_KEY`、`OPENROUTER_API_KEY` | 通用密钥优先于平台专用密钥。使用 OpenRouter 专用密钥时清空模板中的通用示例值，并选择 `openrouter`。 |
| `LLM_BASE_URL` | 部署者指定的模型服务完整基础地址，含所需路径。OpenRouter 默认使用 `https://openrouter.ai/api/v1`。 |
| `OLLAMA_BASE_URL` | Ollama 服务基础地址（默认 `http://localhost:11434/v1`）。配置局域网或公网 HTTP Ollama 时优先使用此项，不会触发 `MODEL_ALLOWED_ENDPOINTS` 的严格白名单锁定。 |
| `ALLOW_CUSTOM_MODEL_ENDPOINTS` | 默认 `true`，允许公网 HTTPS 自定义中转站（带 DNS/IP 防 SSRF 校验）。设为 `false` 后仅允许内置地址与显式白名单地址。 |
| `ALLOW_PRIVATE_MODEL_ENDPOINTS` | 默认 `false`，保持出站 SSRF 防护。个人单机或受信任的隔离内网环境可显式设为 `true`（且保持 `ALLOW_CUSTOM_MODEL_ENDPOINTS=true`、未启用严格白名单），放行本机/内网及 HTTP 自定义模型地址而无需逐条维护白名单；请勿在公网或开启公开注册的多用户实例中启用。 |
| `MODEL_ALLOWED_ENDPOINTS` | 额外允许用户在运行时选择的完整基础 URL，以逗号分隔（含路径，忽略末尾斜杠）。填写非空列表会进入严格白名单模式；设为 `*` 还允许任意公网 HTTP 地址（仍拦截内网/本地 IP）。 |
| `LLM_MAX_TOKENS` | 单次请求的配置输出长度，后端默认值为 4096。未显式指定本次请求的长度时，适配器还会按推理模式和提供商设置下限。 |
| `LLM_REASONING_EFFORT` | 支持该参数的模型可使用推理强度，例如 `high`。OpenRouter 的适配器将其写入原生 `reasoning.effort`。 |
| `LLM_TIMEOUT` | 环境变量以秒计，默认 150。该值作用于模型请求，任务总时限单独配置。 |

浏览器「系统配置」中保存的模型设置按字段优先于后端默认值。对于密钥，实际查找顺序是用户通用密钥、环境通用密钥、用户平台密钥、环境平台密钥。更换提供商时应同时核对模型 ID、密钥和端点。[配置解析](../backend/app/services/llm/service.py)、[各平台与输出上限](LLM_PROVIDERS.md)

以下片段适用于源码部署的 `backend/.env`。在本地配置中填写实际凭据。

```dotenv
LLM_PROVIDER=openrouter
LLM_MODEL=deepseek/deepseek-v4.1-flash-1017
LLM_API_KEY=
OPENROUTER_API_KEY=
LLM_REASONING_EFFORT=high
LLM_MAX_TOKENS=4096
```

预构建生产清单直接传入 `LLM_PROVIDER`、`LLM_MODEL`、`LLM_API_KEY` 和 `LLM_BASE_URL`。其他后端参数如 `LLM_REASONING_EFFORT` 需在实际部署清单的 `backend.environment` 中显式传递。前端的 `VITE_API_BASE_URL` 默认指向 `/api/v1`，模型密钥存放在后端。

## ZIP 解压配额与扫描文件大小

| 配置 | 默认值 | 作用 |
| :--- | :--- | :--- |
| `MAX_FILE_SIZE_BYTES` | `204800`（200 KB） | **仅作用于传统逐文件扫描模式**的单源码文件跳过阈值，不限制 ZIP 解压体积，也不限制 Agent 深度审计（Agent 索引单文件上限为 1 MB）。 |
| `ZIP_MAX_FILE_BYTES` | `104857600`（100 MB） | ZIP 解压时单个可审计文件的体积上限。解压会自动跳过 `.git/`、`node_modules/`、`__MACOSX/`、`__pycache__/`、`.venv/` 以及超限的二进制/编译产物（如 `.jar`、`.war`、`.pack`、图片视频等）。 |
| `ZIP_MAX_EXTRACTED_BYTES` | `2147483648`（2 GB） | ZIP 解压后的总提取体积上限（防 ZIP 炸弹）。 |
| `ZIP_MAX_ENTRIES` | `50000` | ZIP 可解压条目数上限。 |
| `ZIP_MAX_COMPRESSION_RATIO` | `200` | 单文件大于 1 MB 时的最大压缩比上限（防 ZIP 炸弹）。 |

## 每个 Agent 任务的参数

| 参数 | 默认值 / 范围 | 作用 |
| :--- | :--- | :--- |
| `engine_mode` | `standard`、`deep_joern`、`deep_codeql` | 标准引擎使用 Layer A，两个深度模式可增加 Layer B。 |
| `audit_profile` | `deep` | 默认全仓深扫，聚合切片时按风险安排优先级。 |
| `target_files`、`exclude_patterns` | 可选列表 | 以相对仓库根目录的文件路径选定范围，以 glob 模式排除文件。目标为空表示全仓。 |
| `max_concurrency` | 默认 6，范围 1–16 | 同时工作的最大 Agent 数。降低并发可缓解模型服务限流。 |
| `token_budget` | 0 或省略表示不限 | 整个任务累计 Token 预算。正整数设置上限。 |
| `timeout_seconds` | 0 或省略表示不限，正值最大 86400 | 单次任务执行的总时限（秒）。模型调用和沙箱命令仍受各自超时约束。 |

调用 API 续跑可指定新的 `token_budget`、追加 `additional_token_budget` 或调整 `timeout_seconds`。工作台展示累计活跃时间、已用 Token 和供应商提供的费用数据。[Agent 审计指南](AGENT_AUDIT.md)

## 快速扫描的规则集与提示词

在「审计规则」（`/audit-rules`）管理团队规则集，在「提示词模板」（`/prompts`）维护中英文提示词。创建快速扫描任务时可选择要应用的规则集与模板。Agent 深扫的角色提示在引擎中定义，Hunter 使用的自定义扫描规则随审计记录在共享黑板上。[任务配置界面](../frontend/src/components/audit/CreateTaskDialog.tsx)、[Agent 角色提示](../backend/app/services/audit_engine/agents/prompts.py)
