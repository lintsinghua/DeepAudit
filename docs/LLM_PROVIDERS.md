# DeepAudit v4.0.0 LLM 平台

在后端或「系统配置」中选择提供商，并填写实际端点公布的模型 ID。下表使用 2026 年末的模型系列名称。做对比评测时应记录确切的提供商、模型 ID、推理强度与缓存用量。Agent 审计还需要所选模型及适配器支持结构化工具调用。

| 平台 | `LLM_PROVIDER` | 模型系列 / 路由 |
| :--- | :--- | :--- |
| OpenAI | `openai` | GPT-6.2 Astra / Sol / Luna |
| Anthropic | `claude` | Claude Opus 5.5 / Sonnet 5.5 / Fable 5.2 |
| Google | `gemini` | Gemini 4（Carbon / Argon / Neon） |
| DeepSeek | `deepseek` | DeepSeek-V4-Pro / DeepSeek-V4.1-Flash |
| OpenRouter | `openrouter` | 多模型聚合，指定 `vendor/model`，或使用 Auto Router（`openrouter/auto`） |
| 通义千问 | `qwen` | Qwen4-Max / Qwen3.8 |
| 智谱 | `zhipu` | GLM-5.4 / GLM-5.3 |
| Moonshot | `moonshot` | Kimi K3.1 Pro / K3 |
| 百度文心一言 | `baidu` | 原生适配器，按平台设置模型与凭据 |
| MiniMax | `minimax` | 原生适配器，使用账户已开通的模型 ID |
| 字节豆包 | `doubao` | 原生适配器，使用已部署的模型或推理接入点 |
| 本地 Ollama | `ollama` | 在内网端点使用已安装的 DeepSeek-V4、Qwen3.8、GLM-5 或 Llama 等模型 |

## OpenRouter 和本地端点

- OpenRouter 使用 `https://openrouter.ai/api/v1`，模型 ID 保留厂商前缀。v4.0.0 的 Java 基准使用固定的 `deepseek/deepseek-v4.1-flash-1017`。选择 `openrouter/auto` 会让路由服务按请求选模型。[Auto Router](https://openrouter.ai/docs/guides/routing/routers/auto-router)
- 源码部署可以在 `backend/.env` 设置 `OPENROUTER_API_KEY`（清空通用密钥），生产预构建 Compose 可直接传入 `LLM_API_KEY`。[环境变量示例](CONFIGURATION.md#模型与端点)
- Ollama 使用 `LLM_PROVIDER=ollama`，`LLM_MODEL` 填写本地安装的模型标签。默认地址为 `http://localhost:11434/v1`。容器中使用后端可访问的内网地址，并通过 `OLLAMA_BASE_URL` 或部署者允许的完整端点配置。将模型服务保留在内网即可在本地完成源码推理。

## 推理强度与输出预算

`LLM_REASONING_EFFORT` 可设置默认推理强度，单次请求的 `reasoning_effort` 优先。OpenRouter 收到原生的 `reasoning.effort`，其他兼容端点按适配器传参。使用端点实际支持的档位。

| `output_token_limit` 的选择顺序 | 返回的单次输出上限 |
| :--- | :--- |
| 调用显式传入 `max_tokens` | 使用该请求值。 |
| 启用推理，effort 有值且不是 `none` | 至少 `32768`，取其与配置值的较大值。 |
| Ollama 常规请求 | 使用配置值。 |
| DeepSeek 直连常规请求 | 至少 `8192`。 |
| 其他云端常规请求（含 OpenRouter） | 至少 `16384`。 |

这些数值为输出预留空间，实际用量以响应为准。任务级 Token 预算仍会约束可用于下一次调用的额度。[输出上限实现](../backend/app/services/llm/types.py)

## Prompt Caching 与费用

稳定的系统提示和工具定义可让支持前缀缓存的端点复用输入。Claude 直连及 OpenRouter 的 Anthropic 路由可标记静态前缀。适配器读取供应商返回的缓存 Token 和费用。工作台以缓存输入 Token 占输入 Token 的比例显示命中率。缺失费用数据时，工作台保留未知状态。

本次发布记录的命中率区间为 80%–92%。Java 基准在 48.2M tokens 中取得 82.8% 命中率，费用约 US$2.44。不同模型、路由、上下文及前缀重复程度会改变费用。[本次评测](../README.md#-基准评测表现)、[OpenRouter 缓存文档](https://openrouter.ai/docs/guides/best-practices/prompt-caching)
