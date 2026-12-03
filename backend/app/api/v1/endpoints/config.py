"""
用户配置API端点
"""

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.api import deps
from app.core.config import OptionalTopP, settings
from app.core.encryption import (
    SENSITIVE_LLM_FIELDS,
    SENSITIVE_OTHER_FIELDS,
    decrypt_config,
    encrypt_config,
    without_embedding_key,
)
from app.db.session import get_db
from app.models.user import User
from app.models.user_config import UserConfig
from app.services.llm.factory import NATIVE_ONLY_PROVIDERS, LLMFactory
from app.services.llm.service import LLMService, _clean_api_key
from app.services.llm.types import (
    DEFAULT_BASE_URLS,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    custom_endpoints_enabled,
    llm_error_status,
    parse_custom_headers,
    sanitized_llm_detail,
    trusted_model_endpoint,
)

router = APIRouter()

ReasoningEffort = Literal["", "none", "low", "medium", "high", "xhigh", "max"]


def _header_string(value):
    headers = parse_custom_headers(value)
    return json.dumps(headers, ensure_ascii=False) if isinstance(value, dict) else value


class LLMConfigSchema(BaseModel):
    """LLM配置Schema"""

    llmProvider: str | None = None
    llmApiKey: str | None = None
    llmModel: str | None = None
    llmBaseUrl: str | None = None
    llmTimeout: int | None = None
    llmTemperature: float | None = None
    llmTopP: OptionalTopP = None
    llmMaxTokens: int | None = None
    llmCustomHeaders: str | None = None
    llmReasoningEffort: ReasoningEffort | None = None

    _check_headers = field_validator("llmCustomHeaders", mode="before")(_header_string)

    @field_validator("llmProvider")
    @classmethod
    def validate_provider(cls, value):
        return LLMService._parse_provider(value).value if value else value

    # Agent超时配置
    llmFirstTokenTimeout: int | None = None  # 首Token超时（秒）
    llmStreamTimeout: int | None = None  # 流式超时（秒）
    agentTimeout: int | None = None  # Agent总超时（秒）
    subAgentTimeout: int | None = None  # 子Agent超时（秒）
    toolTimeout: int | None = None  # 工具执行超时（秒）

    # 平台专用配置
    geminiApiKey: str | None = None
    openaiApiKey: str | None = None
    openrouterApiKey: str | None = None
    siliconflowApiKey: str | None = None
    xaiApiKey: str | None = None
    mistralApiKey: str | None = None
    groqApiKey: str | None = None
    togetherApiKey: str | None = None
    fireworksApiKey: str | None = None
    azureApiKey: str | None = None
    claudeApiKey: str | None = None
    qwenApiKey: str | None = None
    deepseekApiKey: str | None = None
    zhipuApiKey: str | None = None
    moonshotApiKey: str | None = None
    baiduApiKey: str | None = None
    minimaxApiKey: str | None = None
    doubaoApiKey: str | None = None
    ollamaBaseUrl: str | None = None

    _check_endpoint = field_validator("llmBaseUrl", "ollamaBaseUrl")(trusted_model_endpoint)


class OtherConfigSchema(BaseModel):
    """其他配置Schema"""

    githubToken: str | None = None
    gitlabToken: str | None = None
    giteaToken: str | None = None
    bitbucketToken: str | None = None
    gitblitToken: str | None = None
    maxAnalyzeFiles: int | None = None
    llmConcurrency: int | None = None
    llmGapMs: int | None = None
    outputLanguage: str | None = None


class UserConfigRequest(BaseModel):
    """用户配置请求"""

    llmConfig: LLMConfigSchema | None = None
    otherConfig: OtherConfigSchema | None = None


class UserConfigResponse(BaseModel):
    """用户配置响应"""

    id: str
    user_id: str
    llmConfig: dict
    otherConfig: dict
    created_at: str
    updated_at: str | None = None
    hasEnvApiKey: bool = False
    envProvider: str = ""
    allowCustomEndpoints: bool = True

    class Config:
        from_attributes = True


def get_default_config() -> dict:
    """获取系统默认配置"""
    return {
        "llmConfig": {
            "llmProvider": settings.LLM_PROVIDER,
            **dict.fromkeys(SENSITIVE_LLM_FIELDS, ""),
            "llmModel": settings.LLM_MODEL or "",
            "llmBaseUrl": settings.LLM_BASE_URL or "",
            "llmTimeout": settings.LLM_TIMEOUT * 1000,  # 转换为毫秒
            "llmTemperature": settings.LLM_TEMPERATURE,
            "llmTopP": settings.LLM_TOP_P,
            "llmMaxTokens": settings.LLM_MAX_TOKENS,
            "llmReasoningEffort": settings.LLM_REASONING_EFFORT or "",
            # Agent超时配置（秒）
            "llmFirstTokenTimeout": getattr(settings, "LLM_FIRST_TOKEN_TIMEOUT", 30),
            "llmStreamTimeout": getattr(settings, "LLM_STREAM_TIMEOUT", 60),
            "agentTimeout": settings.AGENT_TIMEOUT_SECONDS,
            "subAgentTimeout": getattr(settings, "SUB_AGENT_TIMEOUT_SECONDS", 600),
            "toolTimeout": getattr(settings, "TOOL_TIMEOUT_SECONDS", 60),
            # 平台专用配置
            "ollamaBaseUrl": settings.OLLAMA_BASE_URL or "http://localhost:11434/v1",
        },
        "otherConfig": {
            **dict.fromkeys(SENSITIVE_OTHER_FIELDS, ""),
            "maxAnalyzeFiles": settings.MAX_ANALYZE_FILES,
            "llmConcurrency": settings.LLM_CONCURRENCY,
            "llmGapMs": settings.LLM_GAP_MS,
            "outputLanguage": settings.OUTPUT_LANGUAGE,
        },
    }


def _env_metadata(llm_config: dict) -> dict:
    try:
        provider = LLMService._parse_provider(
            llm_config.get("llmProvider") or settings.LLM_PROVIDER
        )
        has_env_key = provider == LLMProvider.OLLAMA or bool(LLMService.env_api_key(provider))
    except ValueError:
        # A legacy row with an unknown provider must still be editable.
        has_env_key = False
    return {
        "hasEnvApiKey": has_env_key,
        "envProvider": settings.LLM_PROVIDER,
        "allowCustomEndpoints": custom_endpoints_enabled(),
    }


def _merge_llm_defaults(defaults: dict, saved: dict) -> dict:
    merged = {**defaults, **saved}
    if saved.get("llmTopP") in (None, ""):
        merged["llmTopP"] = defaults["llmTopP"]
    provider = merged.get("llmProvider") or settings.LLM_PROVIDER
    try:
        same_provider = LLMService._parse_provider(provider) == LLMService._parse_provider(
            settings.LLM_PROVIDER
        )
    except ValueError:
        same_provider = False
    if not same_provider:
        merged["llmBaseUrl"] = saved.get("llmBaseUrl") or ""
        merged["llmModel"] = saved.get("llmModel") or ""
    return merged


@router.get("/defaults")
async def get_default_config_endpoint() -> Any:
    """获取系统默认配置（无需认证）"""
    return {
        **get_default_config(),
        "publicRegistrationEnabled": settings.PUBLIC_REGISTRATION_ENABLED,
    }


@router.get("/me", response_model=UserConfigResponse)
async def get_my_config(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """获取当前用户的配置（合并用户配置和系统默认配置）"""
    result = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
    config = result.scalar_one_or_none()

    # 获取系统默认配置
    default_config = get_default_config()

    if not config:
        print(f"[Config] 用户 {current_user.id} 没有保存的配置，返回默认配置")
        # 返回系统默认配置
        return UserConfigResponse(
            id="",
            user_id=current_user.id,
            llmConfig=default_config["llmConfig"],
            otherConfig=default_config["otherConfig"],
            created_at="",
            **_env_metadata(default_config["llmConfig"]),
        )

    # 合并用户配置和默认配置（用户配置优先）
    user_llm_config = json.loads(config.llm_config) if config.llm_config else {}
    user_other_config = json.loads(config.other_config) if config.other_config else {}

    # 解密敏感字段
    user_llm_config = decrypt_config(user_llm_config, SENSITIVE_LLM_FIELDS)
    user_other_config = decrypt_config(user_other_config, SENSITIVE_OTHER_FIELDS)

    merged_llm_config = _merge_llm_defaults(default_config["llmConfig"], user_llm_config)
    merged_other_config = {
        **default_config["otherConfig"],
        **without_embedding_key(user_other_config),
    }

    return UserConfigResponse(
        id=config.id,
        user_id=config.user_id,
        llmConfig=merged_llm_config,
        **_env_metadata(merged_llm_config),
        otherConfig=merged_other_config,
        created_at=config.created_at.isoformat() if config.created_at else "",
        updated_at=config.updated_at.isoformat() if config.updated_at else None,
    )


@router.put("/me", response_model=UserConfigResponse)
async def update_my_config(
    config_in: UserConfigRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """更新当前用户的配置"""
    result = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
    config = result.scalar_one_or_none()

    # 准备要保存的配置数据（加密敏感字段）
    llm_data = config_in.llmConfig.model_dump(exclude_none=True) if config_in.llmConfig else {}
    other_data = (
        config_in.otherConfig.model_dump(exclude_none=True) if config_in.otherConfig else {}
    )

    # 加密敏感字段
    llm_data_encrypted = encrypt_config(llm_data, SENSITIVE_LLM_FIELDS)
    other_data_encrypted = encrypt_config(other_data, SENSITIVE_OTHER_FIELDS)

    if not config:
        # 创建新配置
        config = UserConfig(
            user_id=current_user.id,
            llm_config=json.dumps(llm_data_encrypted),
            other_config=json.dumps(other_data_encrypted),
        )
        db.add(config)
    else:
        # 更新现有配置
        if config_in.llmConfig:
            existing_llm = json.loads(config.llm_config) if config.llm_config else {}
            # 先解密现有数据，再合并新数据，最后加密
            existing_llm = decrypt_config(existing_llm, SENSITIVE_LLM_FIELDS)
            if (
                "llmTopP" in config_in.llmConfig.model_fields_set
                and config_in.llmConfig.llmTopP is None
            ):
                existing_llm.pop("llmTopP", None)
            existing_llm.update(llm_data)  # 使用未加密的新数据合并
            config.llm_config = json.dumps(encrypt_config(existing_llm, SENSITIVE_LLM_FIELDS))

        if config_in.otherConfig:
            existing_other = json.loads(config.other_config) if config.other_config else {}
            # 先解密现有数据，再合并新数据，最后加密
            existing_other = decrypt_config(existing_other, SENSITIVE_OTHER_FIELDS)
            existing_other.update(other_data)  # 使用未加密的新数据合并
            config.other_config = json.dumps(encrypt_config(existing_other, SENSITIVE_OTHER_FIELDS))

    await db.commit()
    await db.refresh(config)

    # 获取系统默认配置并合并（与 get_my_config 保持一致）
    default_config = get_default_config()
    user_llm_config = json.loads(config.llm_config) if config.llm_config else {}
    user_other_config = json.loads(config.other_config) if config.other_config else {}

    # 解密后返回给前端
    user_llm_config = decrypt_config(user_llm_config, SENSITIVE_LLM_FIELDS)
    user_other_config = decrypt_config(user_other_config, SENSITIVE_OTHER_FIELDS)

    merged_llm_config = _merge_llm_defaults(default_config["llmConfig"], user_llm_config)
    merged_other_config = {
        **default_config["otherConfig"],
        **without_embedding_key(user_other_config),
    }

    return UserConfigResponse(
        id=config.id,
        user_id=config.user_id,
        llmConfig=merged_llm_config,
        **_env_metadata(merged_llm_config),
        otherConfig=merged_other_config,
        created_at=config.created_at.isoformat() if config.created_at else "",
        updated_at=config.updated_at.isoformat() if config.updated_at else None,
    )


@router.delete("/me")
async def delete_my_config(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """删除当前用户的配置（恢复为默认）"""
    result = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
    config = result.scalar_one_or_none()

    if config:
        await db.delete(config)
        await db.commit()

    return {"message": "配置已删除"}


class LLMTestRequest(BaseModel):
    """LLM测试请求"""

    provider: str
    apiKey: str | None = ""
    model: str | None = None
    baseUrl: str | None = None
    reasoningEffort: ReasoningEffort | None = None
    topP: OptionalTopP = None
    customHeaders: str | None = None

    _check_headers = field_validator("customHeaders", mode="before")(_header_string)

    _check_endpoint = field_validator("baseUrl")(trusted_model_endpoint)


class LLMTestResponse(BaseModel):
    """LLM测试响应"""

    success: bool
    message: str
    model: str | None = None
    response: str | None = None
    # 调试信息
    debug: dict | None = None


@router.post("/test-llm", response_model=LLMTestResponse)
async def test_llm_connection(
    request: LLMTestRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """测试LLM连接是否正常"""
    import time

    start_time = time.time()

    # 获取用户保存的配置
    result = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
    user_config_record = result.scalar_one_or_none()

    # 解析用户配置
    saved_llm_config = {}
    saved_other_config = {}
    if user_config_record:
        if user_config_record.llm_config:
            saved_llm_config = decrypt_config(
                json.loads(user_config_record.llm_config), SENSITIVE_LLM_FIELDS
            )
        if user_config_record.other_config:
            saved_other_config = decrypt_config(
                json.loads(user_config_record.other_config), SENSITIVE_OTHER_FIELDS
            )

    # 从保存的配置中获取参数（用于调试显示）
    saved_timeout_ms = saved_llm_config.get("llmTimeout", settings.LLM_TIMEOUT * 1000)
    saved_temperature = saved_llm_config.get("llmTemperature", settings.LLM_TEMPERATURE)
    saved_max_tokens = saved_llm_config.get("llmMaxTokens", settings.LLM_MAX_TOKENS)
    saved_concurrency = saved_other_config.get("llmConcurrency", settings.LLM_CONCURRENCY)
    saved_gap_ms = saved_other_config.get("llmGapMs", settings.LLM_GAP_MS)
    saved_max_files = saved_other_config.get("maxAnalyzeFiles", settings.MAX_ANALYZE_FILES)
    saved_output_lang = saved_other_config.get("outputLanguage", settings.OUTPUT_LANGUAGE)

    debug_info = {
        "provider": request.provider,
        "model_requested": request.model,
        "base_url_requested": request.baseUrl,
        "api_key_length": len(request.apiKey) if request.apiKey else 0,
        # 用户保存的配置参数
        "saved_config": {
            "timeout_ms": saved_timeout_ms,
            "temperature": saved_temperature,
            "max_tokens": saved_max_tokens,
            "concurrency": saved_concurrency,
            "gap_ms": saved_gap_ms,
            "max_analyze_files": saved_max_files,
            "output_language": saved_output_lang,
        },
    }

    secrets = (request.apiKey,)
    try:
        try:
            provider = LLMService._parse_provider(request.provider)
        except ValueError:
            debug_info["error_type"] = "unsupported_provider"
            return LLMTestResponse(
                success=False, message=f"不支持的LLM提供商: {request.provider}", debug=debug_info
            )

        effective = saved_llm_config.copy()
        saved_provider = effective.get("llmProvider") or settings.LLM_PROVIDER
        try:
            same_provider = provider == LLMService._parse_provider(saved_provider)
        except ValueError:
            same_provider = False
        if not same_provider:
            for field in ("llmApiKey", "llmModel", "llmBaseUrl", "llmCustomHeaders"):
                effective.pop(field, None)
        effective["llmProvider"] = provider.value
        if _clean_api_key(request.apiKey):
            effective["llmApiKey"] = request.apiKey
        if "topP" in request.model_fields_set:
            effective["llmTopP"] = request.topP
        for field, value in (
            ("llmModel", request.model),
            ("llmBaseUrl", request.baseUrl),
            ("llmReasoningEffort", request.reasoningEffort),
            ("llmCustomHeaders", request.customHeaders),
        ):
            if value is not None:
                effective[field] = value
        config = LLMService({"llmConfig": effective}).config
        secrets = (config.api_key, *config.custom_headers.values())
        model = config.model
        test_max_tokens = config.max_tokens
        adapter = LLMFactory._instantiate_adapter(config)
        debug_info.update(
            model_used=model,
            base_url_used=config.base_url or DEFAULT_BASE_URLS[provider],
            is_native_adapter=provider in NATIVE_ONLY_PROVIDERS,
            adapter_type=type(adapter).__name__,
            test_params={
                "timeout": config.timeout,
                "temperature": config.temperature,
                "max_tokens": test_max_tokens,
            },
        )
        if hasattr(adapter, "_litellm_model"):
            debug_info["litellm_model"] = adapter._litellm_model
        test_request = LLMRequest(
            messages=[LLMMessage(role="user", content="Say 'Hello' in one word.")],
            temperature=config.temperature,
            top_p=config.top_p,
            max_tokens=test_max_tokens,
            reasoning_effort=config.reasoning_effort,
            custom_headers=config.custom_headers,
        )

        print("[LLM Test] 发送测试请求...")
        try:
            response = await adapter.complete(test_request)
        finally:
            await adapter.close()

        elapsed_time = time.time() - start_time
        debug_info["elapsed_time_ms"] = round(elapsed_time * 1000, 2)

        # 验证响应内容
        if response and response.finish_reason == "length":
            debug_info["finish_reason"] = "length"
            return LLMTestResponse(
                success=True,
                model=model,
                debug=debug_info,
                message=f"连接成功，模型达到 {test_max_tokens} tokens 输出上限",
            )
        if not response or not response.content:
            debug_info["error_type"] = "empty_response"
            debug_info["raw_response"] = str(response) if response else None
            print(f"[LLM Test] 空响应: {response}")
            return LLMTestResponse(
                success=False, message="LLM 返回空响应，请检查 API Key 和配置", debug=debug_info
            )

        debug_info["response_length"] = len(response.content)
        debug_info["usage"] = {
            "prompt_tokens": getattr(response, "prompt_tokens", None),
            "completion_tokens": getattr(response, "completion_tokens", None),
            "total_tokens": getattr(response, "total_tokens", None),
        }

        print(f"[LLM Test] 成功! 响应: {response.content[:50]}... 耗时: {elapsed_time:.2f}s")

        return LLMTestResponse(
            success=True,
            message=f"连接成功 ({elapsed_time:.2f}s)",
            model=model,
            response=response.content[:100] if response.content else None,
            debug=debug_info,
        )

    except Exception as e:
        elapsed_time = time.time() - start_time
        error_msg = sanitized_llm_detail(str(e), *secrets)
        error_type = type(e).__name__
        detail = sanitized_llm_detail(getattr(e, "api_response", None), *secrets)
        status = llm_error_status(e)

        debug_info["elapsed_time_ms"] = round(elapsed_time * 1000, 2)
        debug_info["error_type"] = error_type
        debug_info["error_message"] = error_msg

        # 提取 LLMError 中的 api_response
        if detail:
            debug_info["api_response"] = detail
        if hasattr(e, "status_code") and e.status_code:
            debug_info["status_code"] = e.status_code

        print(f"[LLM Test] 失败: {error_type}: {error_msg}")

        # 提供更友好的错误信息
        friendly_message = error_msg

        # 优先检查余额不足（因为某些 API 用 429 表示余额不足）
        if status == 402 or (status is None and "402" in error_msg):
            friendly_message = "账户余额不足或配额已用尽，请充值后重试"
            debug_info["error_category"] = "insufficient_balance"
        elif status == 401 or (status is None and "401" in error_msg):
            friendly_message = "API Key 无效或已过期，请检查后重试"
            debug_info["error_category"] = "auth_invalid_key"
        elif status == 403 or (status is None and "403" in error_msg):
            friendly_message = "无权访问该模型，请检查 API Key 权限"
            debug_info["error_category"] = "permission_denied"
        elif status == 429 or (status is None and "429" in error_msg):
            friendly_message = "API 请求频率超限，请稍后重试"
            debug_info["error_category"] = "rate_limit"
        elif "authentication" in error_msg.lower():
            friendly_message = "认证失败，请检查 API Key 是否正确"
            debug_info["error_category"] = "auth_failed"
        elif "timeout" in error_msg.lower():
            friendly_message = "连接超时，请检查网络或 API 地址是否正确"
            debug_info["error_category"] = "timeout"
        elif "connection" in error_msg.lower() or "connect" in error_msg.lower():
            friendly_message = "无法连接到 API 服务，请检查网络或 API 地址"
            debug_info["error_category"] = "connection"
        elif "rate" in error_msg.lower() and "limit" in error_msg.lower():
            friendly_message = "API 请求频率超限，请稍后重试"
            debug_info["error_category"] = "rate_limit"
        elif "model" in error_msg.lower() and (
            "not found" in error_msg.lower() or "does not exist" in error_msg.lower()
        ):
            friendly_message = f"模型 '{debug_info.get('model_used', 'unknown')}' 不存在或无权访问"
            debug_info["error_category"] = "model_not_found"
        else:
            debug_info["error_category"] = "unknown"

        if detail and detail not in friendly_message:
            friendly_message += f"（上游返回: {detail}）"
        return LLMTestResponse(success=False, message=friendly_message, debug=debug_info)


@router.get("/llm-providers")
async def get_llm_providers() -> Any:
    """获取支持的LLM提供商列表"""
    catalog = {
        LLMProvider.OPENAI: ("OpenAI", "international"),
        LLMProvider.CLAUDE: ("Anthropic Claude", "international"),
        LLMProvider.GEMINI: ("Google Gemini", "international"),
        LLMProvider.XAI: ("xAI", "international"),
        LLMProvider.MISTRAL: ("Mistral AI", "international"),
        LLMProvider.AZURE: ("Azure OpenAI / AI Foundry", "international"),
        LLMProvider.OPENROUTER: ("OpenRouter", "aggregator"),
        LLMProvider.SILICONFLOW: ("SiliconFlow", "aggregator"),
        LLMProvider.GROQ: ("Groq", "aggregator"),
        LLMProvider.TOGETHER: ("Together AI", "aggregator"),
        LLMProvider.FIREWORKS: ("Fireworks AI", "aggregator"),
        LLMProvider.DEEPSEEK: ("DeepSeek", "china"),
        LLMProvider.QWEN: ("Qwen", "china"),
        LLMProvider.ZHIPU: ("Zhipu AI", "china"),
        LLMProvider.MOONSHOT: ("Moonshot AI", "china"),
        LLMProvider.BAIDU: ("Baidu", "china"),
        LLMProvider.MINIMAX: ("MiniMax", "china"),
        LLMProvider.DOUBAO: ("Doubao", "china"),
        LLMProvider.OLLAMA: ("Ollama", "local"),
        LLMProvider.OPENAI_COMPATIBLE: ("Custom OpenAI-compatible relay", "custom"),
    }
    return {
        "providers": [
            {
                "id": provider.value,
                "name": name,
                "category": category,
                "adapter": "native" if provider in NATIVE_ONLY_PROVIDERS else "litellm",
                "defaultModel": LLMFactory.get_default_model(provider),
                "models": LLMFactory.get_available_models(provider),
                "defaultBaseUrl": DEFAULT_BASE_URLS[provider],
                "requiresApiKey": provider != LLMProvider.OLLAMA,
                "requiresBaseUrl": provider in {LLMProvider.OPENAI_COMPATIBLE, LLMProvider.AZURE},
                "supportsReasoningEffort": provider not in NATIVE_ONLY_PROVIDERS,
            }
            for provider, (name, category) in catalog.items()
        ]
    }
