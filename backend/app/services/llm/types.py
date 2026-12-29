"""
LLM服务类型定义
"""

import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional
from urllib.parse import urlsplit

from app.core.config import settings
from app.utils.network import public_ip
from app.utils.redaction import redact_secrets


class LLMProvider(str, Enum):
    """支持的LLM提供商类型"""

    GEMINI = "gemini"  # Google Gemini
    OPENAI = "openai"  # OpenAI (GPT系列)
    OPENROUTER = "openrouter"
    CLAUDE = "claude"  # Anthropic Claude
    QWEN = "qwen"  # 阿里云通义千问
    DEEPSEEK = "deepseek"  # DeepSeek
    ZHIPU = "zhipu"  # 智谱AI (GLM系列)
    MOONSHOT = "moonshot"  # 月之暗面 Kimi
    BAIDU = "baidu"  # 百度文心一言
    MINIMAX = "minimax"  # MiniMax
    DOUBAO = "doubao"  # 字节豆包
    OLLAMA = "ollama"  # Ollama 本地大模型

    XAI = "xai"
    MISTRAL = "mistral"
    SILICONFLOW = "siliconflow"
    GROQ = "groq"
    TOGETHER = "together"
    FIREWORKS = "fireworks"
    AZURE = "azure"
    OPENAI_COMPATIBLE = "openai_compatible"


@dataclass
class LLMConfig:
    """LLM配置"""

    provider: LLMProvider
    api_key: str
    model: str
    base_url: str | None = None
    timeout: int = 150
    temperature: float = 0.2
    max_tokens: int = 4096
    top_p: float | None = None
    frequency_penalty: float = 0
    presence_penalty: float = 0
    custom_headers: dict[str, str] = field(default_factory=dict)
    reasoning_effort: str | None = None
    llm_first_token_timeout: float | None = None
    llm_stream_timeout: float | None = None

    def output_token_limit(self, requested: int | None = None, effort: str | None = None) -> int:
        if requested is not None:
            return requested
        if (effort or self.reasoning_effort) not in (None, "none"):
            return max(self.max_tokens, 32768)
        if self.provider == LLMProvider.OLLAMA:
            return max(self.max_tokens, 4096)
        if self.provider == LLMProvider.DEEPSEEK:
            return max(self.max_tokens, 8192)
        return max(self.max_tokens, 16384)

    def __post_init__(self):
        self.base_url = trusted_model_endpoint(self.base_url)
        self.custom_headers = parse_custom_headers(self.custom_headers)
        if self.model:
            validate_model_name(self.model)


@dataclass
class LLMMessage:
    """LLM请求消息"""

    role: str
    content: str | None = ""
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None
    reasoning_content: str | None = None

    @classmethod
    def from_dict(cls, message: dict[str, Any]) -> "LLMMessage":
        return cls(
            role=message["role"],
            content=message.get("content", ""),
            tool_calls=message.get("tool_calls"),
            tool_call_id=message.get("tool_call_id"),
            name=message.get("name"),
            reasoning_content=message.get("reasoning_content"),
        )

    def to_dict(self) -> dict[str, Any]:
        message = {"role": self.role, "content": self.content}
        fields = {
            "assistant": ("tool_calls", "reasoning_content"),
            "tool": ("tool_call_id", "name"),
        }
        for key in fields.get(self.role, ()):
            value = getattr(self, key)
            if value is not None:
                message[key] = value
        return message


@dataclass
class LLMRequest:
    """LLM请求参数"""

    messages: list[LLMMessage]
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any | None = None
    parallel_tool_calls: bool | None = None
    reasoning_effort: str | None = None
    extra_body: dict[str, Any] | None = None
    custom_headers: dict[str, str] | None = None


@dataclass
class LLMUsage:
    """Token使用统计"""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float | None = None


@dataclass
class LLMResponse:
    """LLM响应"""

    content: str
    model: str | None = None
    usage: LLMUsage | None = None
    finish_reason: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    reasoning_content: str | None = None


class LLMError(Exception):
    """LLM错误"""

    def __init__(
        self,
        message: str,
        provider: LLMProvider | None = None,
        status_code: int | None = None,
        original_error: Any | None = None,
        api_response: str | None = None,
    ):
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.original_error = original_error
        self.api_response = api_response  # API 服务器返回的原始错误信息


_FATAL_LLM_MESSAGES = {
    401: "API Key 无效或已过期",
    402: "账户余额不足或配额已用尽",
    403: "API Key 无权访问该模型",
}


def llm_error_status(
    error: BaseException | str, *, status_code: int | None = None, api_response: str | None = None
) -> int | None:
    """Use the provider status first. Some providers report depleted credit as a 429."""
    status = (
        getattr(error, "status_code", None)
        or getattr(getattr(error, "response", None), "status_code", None)
        or status_code
    )
    message = f"{error} {getattr(error, 'code', '')} {api_response or getattr(error, 'api_response', '') or ''}".lower()
    if status is None:
        match = re.search(
            r"\b(?:http(?: error)?|status[_ ]code|error code)\s*[:=]?\s*(401|402|403|429)\b",
            message,
        )
        if match:
            status = int(match[1])
    if status in _FATAL_LLM_MESSAGES:
        return status
    if re.search(
        r"insufficient[_ -](?:quota|credits?|balance|funds)|payment required|out of credits|"
        r"not enough credits|credit balance is too low|exceeded your current quota|"
        r"billing[_ -]hard[_ -]limit|quota (?:(?:is|has been) )?exhausted|"
        r"余额不足|配额已用尽|额度已用尽|请充值",
        message,
    ):
        return 402
    if status is None:
        if re.search(
            r"authenticationerror|authentication failed|unauthorized|(?:invalid|incorrect|expired)[_ -]api[_ -]key|"
            r"api[_ -]key\s*(?:(?:is |has )?(?:invalid|expired)|无效|已过期|未配置)|认证失败",
            message,
        ):
            return 401
        if re.search(
            r"permissiondeniederror|permission denied|insufficient permissions?|forbidden|无访问权限",
            message,
        ):
            return 403
    return status


def sanitized_llm_detail(value: str | None, *secrets: str | None) -> str:
    """Return a single displayable provider message. Redact before truncating."""
    if not value:
        return ""
    text = str(value)
    # SDKs sometimes embed a JSON error or its Python repr in the exception message.
    field = re.search(r"""["']message["']\s*:\s*(["'])(.*?)\1(?:\s*[,}])""", text, re.S)
    if field:
        text = field[2]
    text = re.sub(r"^(?:(?:[\w.]+(?:Error|Exception))\s*[:-]\s*)+", "", text.strip(), flags=re.I)
    text = redact_secrets(text, *secrets)
    return " ".join(text.replace("\x00", "").split())[:160]


class FatalLLMError(LLMError):
    """An account or credential failure shared by all calls using this configuration."""

    @classmethod
    def from_provider(
        cls,
        error: Exception | str,
        config: LLMConfig,
        *,
        status_code: int | None = None,
        api_response: str | None = None,
    ) -> Optional["FatalLLMError"]:
        if isinstance(error, cls):
            return error
        status = llm_error_status(error, status_code=status_code, api_response=api_response)
        if status not in _FATAL_LLM_MESSAGES:
            return None
        reason = _FATAL_LLM_MESSAGES[status]
        detail = sanitized_llm_detail(
            api_response or getattr(error, "api_response", None) or str(error),
            config.api_key,
            *config.custom_headers.values(),
        )
        message = f"{reason} (HTTP {status})"
        if detail and detail not in message:
            message += f": {detail}"
        return cls(message, config.provider, status, api_response=detail)


# 各平台默认模型
DEFAULT_MODELS: dict[LLMProvider, str] = {
    LLMProvider.GEMINI: "gemini-4-carbon",
    LLMProvider.OPENAI: "gpt-6.2-astra",
    LLMProvider.OPENROUTER: "deepseek/deepseek-v4.1-flash-1017",
    LLMProvider.CLAUDE: "claude-sonnet-5-5",
    LLMProvider.QWEN: "qwen4-max",
    LLMProvider.DEEPSEEK: "deepseek-v4.1-flash",
    LLMProvider.ZHIPU: "glm-5.4",
    LLMProvider.MOONSHOT: "kimi-k3.1-pro",
    LLMProvider.BAIDU: "ernie-4.5",
    LLMProvider.MINIMAX: "minimax-m2",
    LLMProvider.DOUBAO: "doubao-1.6-pro",
    LLMProvider.OLLAMA: "deepseek-v4",
    LLMProvider.XAI: "grok-4",
    LLMProvider.MISTRAL: "mistral-large-latest",
    LLMProvider.SILICONFLOW: "deepseek-ai/DeepSeek-V4",
    LLMProvider.GROQ: "llama-3.3-70b-versatile",
    LLMProvider.TOGETHER: "deepseek-ai/DeepSeek-V4",
    LLMProvider.FIREWORKS: "accounts/fireworks/models/deepseek-v4",
    LLMProvider.AZURE: "gpt-6.2-astra",
    LLMProvider.OPENAI_COMPATIBLE: "gpt-6.2-astra",
}


# 各平台API端点
DEFAULT_BASE_URLS: dict[LLMProvider, str] = {
    LLMProvider.OPENAI: "https://api.openai.com/v1",
    LLMProvider.OPENROUTER: "https://openrouter.ai/api/v1",
    LLMProvider.QWEN: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    LLMProvider.DEEPSEEK: "https://api.deepseek.com",
    LLMProvider.ZHIPU: "https://open.bigmodel.cn/api/paas/v4",
    LLMProvider.MOONSHOT: "https://api.moonshot.cn/v1",
    LLMProvider.BAIDU: "https://aip.baidubce.com/rpc/2.0/ai_custom/v1",
    LLMProvider.MINIMAX: "https://api.minimax.chat/v1",
    LLMProvider.DOUBAO: "https://ark.cn-beijing.volces.com/api/v3",
    LLMProvider.OLLAMA: "http://localhost:11434/v1",
    LLMProvider.GEMINI: "https://generativelanguage.googleapis.com/v1beta",
    LLMProvider.CLAUDE: "https://api.anthropic.com/v1",
    LLMProvider.XAI: "https://api.x.ai/v1",
    LLMProvider.MISTRAL: "https://api.mistral.ai/v1",
    LLMProvider.SILICONFLOW: "https://api.siliconflow.cn/v1",
    LLMProvider.GROQ: "https://api.groq.com/openai/v1",
    LLMProvider.TOGETHER: "https://api.together.xyz/v1",
    LLMProvider.FIREWORKS: "https://api.fireworks.ai/inference/v1",
    LLMProvider.AZURE: "",
    LLMProvider.OPENAI_COMPATIBLE: "",
}


EMBEDDING_BASE_URLS = {
    "openai": DEFAULT_BASE_URLS[LLMProvider.OPENAI],
    "ollama": "http://localhost:11434",
    "cohere": "https://api.cohere.com/v2",
    "huggingface": "https://router.huggingface.co",
    "jina": "https://api.jina.ai/v1",
    "qwen": DEFAULT_BASE_URLS[LLMProvider.QWEN],
}


_LITELLM_ROUTING_PREFIXES = frozenset({"responses", "speech"})


def validate_model_name(model: str) -> str:
    parts = model.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_:.@+-]+", part) or part in (".", "..") for part in parts):
        raise ValueError("模型名称格式无效")
    if len(parts) > 1 and parts[0].lower() in _LITELLM_ROUTING_PREFIXES:
        raise ValueError("模型名称格式无效")
    return model


_ENDPOINT_ERROR = "模型服务地址未获部署者授权，请检查地址或联系管理员"
_PRIVATE_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


class EndpointPolicyError(ValueError):
    """Structured policy error raised when a model endpoint is blocked or invalid."""

    def __init__(self, message: str, *, reason: str = "endpoint_blocked"):
        super().__init__(message)
        self.reason = reason


def explicit_endpoints() -> set[str]:
    return {entry.strip() for entry in settings.MODEL_ALLOWED_ENDPOINTS.split(",") if entry.strip()}


def custom_endpoints_enabled() -> bool:
    entries = explicit_endpoints()
    return settings.ALLOW_CUSTOM_MODEL_ENDPOINTS and (not entries or "*" in entries)


def private_endpoints_enabled() -> bool:
    return settings.ALLOW_PRIVATE_MODEL_ENDPOINTS and custom_endpoints_enabled()


def operator_endpoints() -> set[str]:
    urls = (
        settings.LLM_BASE_URL,
        settings.OPENAI_BASE_URL,
        settings.OLLAMA_BASE_URL,
        *(explicit_endpoints() - {"*"}),
    )
    return {url.strip().rstrip("/") for url in urls if url}


def is_allowlisted_endpoint(value: str) -> bool:
    urls = (*DEFAULT_BASE_URLS.values(), *EMBEDDING_BASE_URLS.values(), settings.EMBEDDING_BASE_URL)
    return value.rstrip("/") in operator_endpoints() | {url.rstrip("/") for url in urls if url}


def requires_public_endpoint_check(value: str | None) -> bool:
    return bool(value) and not is_allowlisted_endpoint(value) and not private_endpoints_enabled()


def _official_defaults_for_host(host: str) -> list[str]:
    if _is_private_or_local_host(host):
        return []
    return sorted(
        {
            base.rstrip("/")
            for base in DEFAULT_BASE_URLS.values()
            if base and (urlsplit(base).hostname or "").lower().rstrip(".") == host
        }
    )


def _is_private_or_local_host(host: str) -> bool:
    if host == "localhost" or host.endswith(_PRIVATE_HOST_SUFFIXES):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    try:
        public_ip(host, _ENDPOINT_ERROR)
    except ValueError:
        return True
    return False


def trusted_model_endpoint(value: str | None) -> str | None:
    if not value:
        return value
    if any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise EndpointPolicyError(
            "模型服务地址包含多余空格或控制字符，请去除首尾及中间空白字符后重试",
            reason="invalid_format",
        )
    if any(c in value for c in "\\?#"):
        raise EndpointPolicyError(
            "模型服务地址格式无效，请填写纯净的基础 URL（不含查询参数 ?、片段 # 或反斜杠）",
            reason="invalid_format",
        )
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.port == 0
    ):
        raise EndpointPolicyError(
            "模型服务地址格式无效，请使用完整的 http:// 或 https:// 地址（不能包含用户名、密码或非法端口）",
            reason="invalid_format",
        )
    candidate = value.rstrip("/")
    if is_allowlisted_endpoint(candidate):
        return candidate

    host = url.hostname.lower().rstrip(".")

    # Validate host syntax before policy checks so malformed domains get format errors.
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
        if not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        ):
            raise EndpointPolicyError(
                f"模型服务地址主机名无效：{host}",
                reason="invalid_format",
            ) from None

    official_defaults = _official_defaults_for_host(host)
    if official_defaults:
        expected = " 或 ".join(official_defaults)
        raise EndpointPolicyError(
            f"模型服务地址未获部署者授权：官方服务地址 {candidate} 路径与内置默认值不一致，请填写 {expected} 或留空以使用默认地址",
            reason="official_host_path_mismatch",
        )

    if not settings.ALLOW_CUSTOM_MODEL_ENDPOINTS:
        raise EndpointPolicyError(
            f"模型服务地址未获部署者授权：管理员已关闭自定义端点（ALLOW_CUSTOM_MODEL_ENDPOINTS=false），已拦截 {candidate}。"
            "仅允许内置地址或 backend/.env 中 MODEL_ALLOWED_ENDPOINTS 批准的地址",
            reason="custom_endpoints_disabled",
        )

    entries = explicit_endpoints()
    if entries and "*" not in entries:
        raise EndpointPolicyError(
            f"模型服务地址未获部署者授权：当前 backend/.env 已配置非空的 MODEL_ALLOWED_ENDPOINTS 白名单，已拦截未列出的地址 {candidate}。"
            "请将该地址追加到 MODEL_ALLOWED_ENDPOINTS；若仅需配置 Ollama 而不限制其他公网 HTTPS 端点，"
            "请改用 OLLAMA_BASE_URL 并留空 MODEL_ALLOWED_ENDPOINTS",
            reason="allowlist_restricted",
        )

    if private_endpoints_enabled():
        return candidate

    if _is_private_or_local_host(host):
        raise EndpointPolicyError(
            f"模型服务地址未获部署者授权：{candidate} 属于内网或本地地址，受 SSRF 防护拦截。"
            f"如为 Ollama 请在 backend/.env 设置 OLLAMA_BASE_URL={candidate}；"
            "其他内网模型服务请加入 MODEL_ALLOWED_ENDPOINTS，个人单机/纯内网环境也可显式开启 ALLOW_PRIVATE_MODEL_ENDPOINTS=true 并重启后端",
            reason="private_endpoint",
        )

    if url.scheme != "https" and "*" not in entries:
        raise EndpointPolicyError(
            f"模型服务地址未获部署者授权：默认仅允许 HTTPS 协议的自定义地址，已拦截 HTTP 地址 {candidate}。"
            f"如为公网 Ollama 请在 backend/.env 设置 OLLAMA_BASE_URL={candidate}；"
            "也可将其加入 MODEL_ALLOWED_ENDPOINTS（设为 * 允许任意公网 HTTP，个人单机/隔离环境也可设置 ALLOW_PRIVATE_MODEL_ENDPOINTS=true）并重启后端",
            reason="http_not_allowed",
        )

    if is_ip:
        public_ip(host, _ENDPOINT_ERROR)
    return candidate


def resolve_public_endpoint(host: str, port: int) -> list[str]:
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = []
    for record in records:
        try:
            addresses.append(public_ip(record[4][0], _ENDPOINT_ERROR))
        except ValueError:
            raise EndpointPolicyError(
                f"模型服务地址未获部署者授权：{host} 解析到内网或保留 IP，受 SSRF 防护拦截。"
                "如需访问内网模型服务，请在 backend/.env 中通过 OLLAMA_BASE_URL 或 MODEL_ALLOWED_ENDPOINTS 显式放行，"
                "个人单机/隔离环境也可显式开启 ALLOW_PRIVATE_MODEL_ENDPOINTS=true",
                reason="private_ip_resolved",
            ) from None
    if not addresses:
        raise socket.gaierror("No addresses returned for model endpoint")
    return addresses


def validate_outbound_endpoint_ip(base_url: str | None) -> None:
    if not base_url:
        return
    trusted = trusted_model_endpoint(base_url)
    if not requires_public_endpoint_check(trusted):
        return
    url = urlsplit(trusted)
    try:
        resolve_public_endpoint(url.hostname, url.port or (443 if url.scheme == "https" else 80))
    except socket.gaierror:
        # The HTTP transport resolves again and fails closed before opening the socket.
        pass


def parse_custom_headers(value) -> dict[str, str]:
    if value is None or value == "":
        return {}
    headers = json.loads(value) if isinstance(value, str) else value
    if not isinstance(headers, dict):
        raise ValueError("自定义请求头必须为 JSON 对象")
    for key, item in headers.items():
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key)
            or not isinstance(item, str)
            or "\r" in item
            or "\n" in item
            or key.lower() in {"host", "content-length", "transfer-encoding", "connection"}
        ):
            raise ValueError("自定义请求头格式无效")
    return dict(headers)
