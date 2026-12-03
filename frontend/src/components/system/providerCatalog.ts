import type { LLMProvider, ProviderCategory } from "@/shared/api/llmConfig";

function provider(
  id: string, name: string, category: ProviderCategory, defaultBaseUrl: string,
  models: string[], options: Partial<LLMProvider> = {},
): LLMProvider {
  return {
    id, name, category, defaultBaseUrl, models, defaultModel: models[0],
    adapter: "litellm", requiresApiKey: true, requiresBaseUrl: !defaultBaseUrl,
    supportsReasoningEffort: true, ...options,
  };
}

// The server supplies the authoritative catalog. These entries are also available offline.
export const fallbackProviders = [
  provider("openai", "OpenAI", "international", "https://api.openai.com/v1", ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.2-luna"]),
  provider("claude", "Anthropic Claude", "international", "https://api.anthropic.com/v1", ["claude-sonnet-5-5", "claude-opus-5-5"]),
  provider("gemini", "Google Gemini", "international", "https://generativelanguage.googleapis.com/v1beta", ["gemini-4-carbon", "gemini-4-argon", "gemini-4-neon"]),
  provider("xai", "xAI", "international", "https://api.x.ai/v1", ["grok-4", "grok-4-fast"]),
  provider("mistral", "Mistral", "international", "https://api.mistral.ai/v1", ["mistral-large-latest", "codestral-latest"]),
  provider("openrouter", "OpenRouter", "aggregator", "https://openrouter.ai/api/v1", ["deepseek/deepseek-v4.1-flash-1017", "openrouter/auto", "openai/gpt-6.2-astra", "anthropic/claude-sonnet-5.5"]),
  provider("siliconflow", "SiliconFlow", "aggregator", "https://api.siliconflow.cn/v1", ["deepseek-ai/DeepSeek-V4", "Qwen/Qwen4-Max"]),
  provider("groq", "Groq", "aggregator", "https://api.groq.com/openai/v1", ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"]),
  provider("together", "Together AI", "aggregator", "https://api.together.xyz/v1", ["deepseek-ai/DeepSeek-V4", "Qwen/Qwen3.8-235B-A22B-Instruct"]),
  provider("fireworks", "Fireworks AI", "aggregator", "https://api.fireworks.ai/inference/v1", ["accounts/fireworks/models/deepseek-v4"]),
  provider("azure", "Azure OpenAI / AI Foundry", "aggregator", "", ["gpt-6.2-astra"]),
  provider("deepseek", "DeepSeek", "china", "https://api.deepseek.com", ["deepseek-v4.1-flash", "deepseek-v4-pro"]),
  provider("qwen", "Alibaba Qwen", "china", "https://dashscope.aliyuncs.com/compatible-mode/v1", ["qwen4-max", "qwen3.8-max"]),
  provider("zhipu", "Zhipu GLM", "china", "https://open.bigmodel.cn/api/paas/v4", ["glm-5.4", "glm-5.3"]),
  provider("moonshot", "Moonshot Kimi", "china", "https://api.moonshot.cn/v1", ["kimi-k3.1-pro", "kimi-k2.5"]),
  provider("baidu", "Baidu Wenxin", "china", "https://aip.baidubce.com/rpc/2.0/ai_custom/v1", ["ernie-4.5"], { adapter: "native", supportsReasoningEffort: false }),
  provider("minimax", "MiniMax", "china", "https://api.minimax.chat/v1", ["minimax-m2"], { adapter: "native", supportsReasoningEffort: false }),
  provider("doubao", "Volcengine Doubao", "china", "https://ark.cn-beijing.volces.com/api/v3", ["doubao-1.6-pro"], { adapter: "native", supportsReasoningEffort: false }),
  provider("ollama", "Ollama", "local", "http://localhost:11434/v1", ["deepseek-v4", "qwen3.8"], { requiresApiKey: false }),
  provider("openai_compatible", "OpenAI-Compatible", "custom", "", ["gpt-6.2-astra"]),
];
