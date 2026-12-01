"""
LiteLLM 统一适配器
支持通过 LiteLLM 调用多个 LLM 提供商，使用统一的 OpenAI 兼容格式

增强功能:
- Prompt Caching: 为支持的 LLM（如 Claude）添加缓存标记
- 智能重试: 指数退避重试策略
- 流式输出: 支持逐 token 返回
"""

import asyncio
import json
import logging
from dataclasses import asdict
from urllib.parse import urlsplit
from typing import Dict, Any, Optional
from ..tokenizer import TokenEstimator
from ..base_adapter import BaseLLMAdapter, model_http_client, _reject_redirect
from ..types import (
    LLMConfig,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    LLMProvider,
    LLMError,
    DEFAULT_BASE_URLS,
    is_allowlisted_endpoint, parse_custom_headers, trusted_model_endpoint, validate_outbound_endpoint_ip,
)
from ..prompt_cache import prompt_cache_manager, estimate_tokens

logger = logging.getLogger(__name__)


def _field(value, name, default=None):
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _reasoning(message):
    for source in (message, _field(message, "provider_specific_fields")):
        for key in ("reasoning_content", "reasoning"):
            value = _field(source, key)
            if isinstance(value, str) and value:
                return value
    return None


def _usage(raw):
    if raw is None or all(_field(raw, key) is None for key in ("prompt_tokens", "completion_tokens", "total_tokens")):
        return None
    prompt = _field(raw, "prompt_tokens") or 0
    completion = _field(raw, "completion_tokens") or 0
    cached = _field(_field(raw, "prompt_tokens_details"), "cached_tokens")
    if cached is None:
        cached = _field(raw, "cache_read_input_tokens") or 0
    return LLMUsage(
        prompt_tokens=prompt, completion_tokens=completion,
        total_tokens=_field(raw, "total_tokens") or prompt + completion,
        cached_tokens=cached,
        reasoning_tokens=_field(_field(raw, "completion_tokens_details"), "reasoning_tokens") or 0,
        cost_usd=_field(raw, "cost"),
    )


def _tool_call(raw):
    function = _field(raw, "function")
    arguments = _field(function, "arguments")
    if arguments is not None and not isinstance(arguments, str):
        arguments = json.dumps(arguments, ensure_ascii=False)
    return {
        "id": _field(raw, "id") or "", "type": _field(raw, "type") or "function",
        "function": {"name": _field(function, "name") or "", "arguments": arguments or ""},
    }


class LiteLLMAdapter(BaseLLMAdapter):
    """
    LiteLLM 统一适配器
    
    支持的提供商:
    - OpenAI (openai/gpt-4o-mini)
    - Claude (anthropic/claude-3-5-sonnet-20241022)
    - Gemini (gemini/gemini-1.5-flash)
    - DeepSeek (deepseek/deepseek-chat)
    - Qwen (qwen/qwen-turbo) - 通过 OpenAI 兼容模式
    - Zhipu (zhipu/glm-4-flash) - 通过 OpenAI 兼容模式
    - Moonshot (moonshot/moonshot-v1-8k) - 通过 OpenAI 兼容模式
    - Ollama (ollama/llama3)
    """

    # LiteLLM 模型前缀映射
    PROVIDER_PREFIX_MAP = {
        LLMProvider.OPENAI: "openai",
        LLMProvider.OPENROUTER: "openai",
        LLMProvider.XAI: "openai",
        LLMProvider.MISTRAL: "openai",
        LLMProvider.SILICONFLOW: "openai",
        LLMProvider.GROQ: "openai",
        LLMProvider.TOGETHER: "openai",
        LLMProvider.FIREWORKS: "openai",
        LLMProvider.AZURE: "openai",
        LLMProvider.OPENAI_COMPATIBLE: "openai",
        LLMProvider.CLAUDE: "anthropic",
        LLMProvider.GEMINI: "gemini",
        LLMProvider.DEEPSEEK: "deepseek",
        LLMProvider.QWEN: "openai",  # 使用 OpenAI 兼容模式
        LLMProvider.ZHIPU: "openai",  # 使用 OpenAI 兼容模式
        LLMProvider.MOONSHOT: "openai",  # 使用 OpenAI 兼容模式
        LLMProvider.OLLAMA: "ollama",
    }

    # 需要自定义 base_url 的提供商
    CUSTOM_BASE_URL_PROVIDERS = {
        LLMProvider.XAI,
        LLMProvider.MISTRAL,
        LLMProvider.SILICONFLOW,
        LLMProvider.GROQ,
        LLMProvider.TOGETHER,
        LLMProvider.FIREWORKS,
        LLMProvider.OPENROUTER,
        LLMProvider.QWEN,
        LLMProvider.ZHIPU,
        LLMProvider.MOONSHOT,
        LLMProvider.DEEPSEEK,
    }

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self._api_base = self._get_api_base()
        self._is_openrouter = (config.provider == LLMProvider.OPENROUTER
                               or urlsplit(self._api_base or "").hostname == "openrouter.ai")
        self._litellm_model = self._get_litellm_model()
        self._provider_client = None

    def _get_litellm_model(self) -> str:
        """获取 LiteLLM 格式的模型名称
        
        对于使用第三方 OpenAI 兼容 API（如 SiliconFlow）的情况：
        - 如果用户设置了自定义 base_url，且模型名包含 / (如 Qwen/Qwen3-8B)
        - 需要将其转换为 openai/Qwen/Qwen3-8B 格式
        - 因为 LiteLLM 只认识 openai 作为有效前缀
        """
        provider = self.config.provider
        model = self.config.model

        if (self._is_openrouter or provider in {
            LLMProvider.OPENAI_COMPATIBLE, LLMProvider.SILICONFLOW, LLMProvider.TOGETHER,
            LLMProvider.FIREWORKS, LLMProvider.GROQ, LLMProvider.AZURE,
        } or (provider == LLMProvider.OPENAI and self._api_base
              and self._api_base != DEFAULT_BASE_URLS[LLMProvider.OPENAI])):
            # LiteLLM consumes the outer prefix. The relay needs the complete vendor/model slug.
            return f"openai/{model}"
        prefix = self.PROVIDER_PREFIX_MAP[provider]
        if model.startswith(f"{prefix}/"):
            return model
        if "/" in model and self.config.base_url:
            prefix = "openai"
        return f"{prefix}/{model}"

    def _request_client(self):
        """Use the provider's supported client type with redirects disabled."""
        import litellm
        from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler
        from litellm.secret_managers.main import get_secret_bool
        from openai import AsyncOpenAI

        # Deferred streams use LiteLLM's shared handler even when given a per-call client.
        shared = litellm.module_level_aclient
        shared.client.follow_redirects = False
        hooks = shared.client.event_hooks["response"]
        if _reject_redirect not in hooks:
            hooks.append(_reject_redirect)
            shared.event_hooks = shared.client.event_hooks

        if self._provider_client is None or self._client is None:
            if (self._litellm_model.startswith("openai/")
                    and not get_secret_bool("EXPERIMENTAL_OPENAI_BASE_LLM_HTTP_HANDLER")):
                self._provider_client = AsyncOpenAI(
                    api_key=self.config.api_key,
                    base_url=self._api_base or DEFAULT_BASE_URLS[LLMProvider.OPENAI],
                    default_headers=self.config.custom_headers,
                    http_client=self.client,
                    timeout=self.config.timeout,
                )
            else:
                # LiteLLM passes the same event hooks to replacement connections on retry.
                handler_type = AsyncHTTPHandler
                if self._api_base and not is_allowlisted_endpoint(self._api_base):
                    base_url = self._api_base

                    class RelayHTTPHandler(AsyncHTTPHandler):
                        def create_client(self, timeout, **kwargs):
                            return model_http_client(base_url, timeout)

                    handler_type = RelayHTTPHandler
                handler = handler_type(timeout=self.config.timeout,
                                       event_hooks={"response": [_reject_redirect]})
                handler.client.follow_redirects = False
                self._client = handler.client
                self._provider_client = handler
        return self._provider_client

    def _extract_api_response(self, error: Exception) -> Optional[str]:
        """从异常中提取 API 服务器返回的原始响应信息"""
        error_str = str(error)

        # 尝试提取 JSON 格式的错误信息
        import re
        import json

        # 匹配 {'error': {...}} 或 {"error": {...}} 格式
        json_pattern = r"\{['\"]error['\"]:\s*\{[^}]+\}\}"
        match = re.search(json_pattern, error_str)
        if match:
            try:
                # 将单引号替换为双引号以便 JSON 解析
                json_str = match.group().replace("'", '"')
                error_obj = json.loads(json_str)
                if 'error' in error_obj:
                    err = error_obj['error']
                    code = err.get('code', '')
                    message = err.get('message', '')
                    return f"[{code}] {message}" if code else message
            except:
                pass

        # 尝试提取 message 字段
        message_pattern = r"['\"]message['\"]:\s*['\"]([^'\"]+)['\"]"
        match = re.search(message_pattern, error_str)
        if match:
            return match.group(1)

        # 尝试从 litellm 异常中获取原始消息
        if hasattr(error, 'message'):
            return error.message
        if hasattr(error, 'llm_provider'):
            # litellm 异常通常包含原始错误信息
            return error_str.split(' - ')[-1] if ' - ' in error_str else None

        return None

    def _get_api_base(self) -> Optional[str]:
        """获取 API 基础 URL"""
        # 优先使用用户配置的 base_url
        if self.config.base_url:
            return self.config.base_url

        # 对于需要自定义 base_url 的提供商，使用默认值
        if self.config.provider in self.CUSTOM_BASE_URL_PROVIDERS:
            return DEFAULT_BASE_URLS.get(self.config.provider)

        # Ollama 使用本地地址
        if self.config.provider == LLMProvider.OLLAMA:
            return DEFAULT_BASE_URLS.get(LLMProvider.OLLAMA, "http://localhost:11434")

        return None

    async def complete(self, request: LLMRequest) -> LLMResponse:
        """使用 LiteLLM 发送请求"""
        try:
            self._validate_request_config()
            return await self.retry(lambda: self._send_request(request))
        except Exception as error:
            self.handle_error(error, f"LiteLLM ({self.config.provider.value}) API调用失败")

    def _request_kwargs(self, request: LLMRequest) -> Dict[str, Any]:
        messages = [msg.to_dict() for msg in request.messages]
        if self._is_openrouter:
            for msg in messages:
                if "reasoning_content" in msg:
                    msg["reasoning"] = msg.pop("reasoning_content")
        if self.config.provider == LLMProvider.CLAUDE or (
            self._is_openrouter and self.config.model.startswith("anthropic/")
        ):
            messages = prompt_cache_manager.mark_static_prefix(messages, self.config.model)

        effort = request.reasoning_effort or self.config.reasoning_effort
        kwargs = {
            "model": self._litellm_model, "messages": messages, "timeout": self.config.timeout,
            "temperature": request.temperature if request.temperature is not None else self.config.temperature,
            "max_tokens": self.config.output_token_limit(request.max_tokens, effort),
        }
        if self.config.provider != LLMProvider.CLAUDE:
            kwargs["top_p"] = request.top_p if request.top_p is not None else self.config.top_p
        if self.config.provider == LLMProvider.OPENAI:
            kwargs.update(frequency_penalty=self.config.frequency_penalty, presence_penalty=self.config.presence_penalty)
        headers = {**self.config.custom_headers, **parse_custom_headers(request.custom_headers)}
        if headers:
            kwargs["extra_headers"] = headers
        if self.config.api_key:
            kwargs["api_key"] = self.config.api_key
        if self._api_base:
            kwargs["api_base"] = self._api_base
        for name in ("tools", "tool_choice", "parallel_tool_calls", "extra_body"):
            value = getattr(request, name)
            if value is not None:
                kwargs[name] = value
        if effort:
            if self._is_openrouter:
                body = dict(request.extra_body or {})
                reasoning = body.get("reasoning")
                body["reasoning"] = {**(reasoning if isinstance(reasoning, dict) else {}), "effort": effort}
                kwargs["extra_body"] = body
            else:
                kwargs["reasoning_effort"] = effort
        return kwargs

    async def _send_request(self, request: LLMRequest) -> LLMResponse:
        """发送请求到 LiteLLM"""
        import litellm

        litellm.cache = None
        litellm.drop_params = True
        kwargs = self._request_kwargs(request)
        try:
            # 调用 LiteLLM
            response = await litellm.acompletion(client=self._request_client(), **kwargs)
        except litellm.exceptions.AuthenticationError as e:
            api_response = self._extract_api_response(e)
            raise LLMError(f"API Key 无效或已过期", self.config.provider, 401, api_response=api_response)
        except litellm.exceptions.RateLimitError as e:
            error_msg = str(e)
            api_response = self._extract_api_response(e)
            # 区分"余额不足"和"频率超限"
            if any(keyword in error_msg for keyword in ["余额不足", "资源包", "充值", "quota", "insufficient", "balance"]):
                raise LLMError(f"账户余额不足或配额已用尽，请充值后重试", self.config.provider, 402, api_response=api_response)
            raise LLMError(f"API 调用频率超限，请稍后重试", self.config.provider, 429, api_response=api_response)
        except litellm.exceptions.APIConnectionError as e:
            api_response = self._extract_api_response(e)
            raise LLMError(f"无法连接到 API 服务", self.config.provider, api_response=api_response)
        except litellm.exceptions.APIError as e:
            api_response = self._extract_api_response(e)
            raise LLMError(f"API 错误", self.config.provider, getattr(e, 'status_code', None), api_response=api_response)
        except Exception as e:
            # 捕获其他异常并重新抛出
            error_msg = str(e)
            api_response = self._extract_api_response(e)
            if "invalid_api_key" in error_msg.lower() or "incorrect api key" in error_msg.lower():
                raise LLMError(f"API Key 无效", self.config.provider, 401, api_response=api_response)
            elif "authentication" in error_msg.lower():
                raise LLMError(f"认证失败", self.config.provider, 401, api_response=api_response)
            elif any(keyword in error_msg for keyword in ["余额不足", "资源包", "充值", "quota", "insufficient", "balance"]):
                raise LLMError(f"账户余额不足或配额已用尽", self.config.provider, 402, api_response=api_response)
            raise

        # 解析响应
        if not response:
            raise LLMError("API 返回空响应", self.config.provider)
            
        choice = response.choices[0] if response.choices else None
        if not choice:
            raise LLMError("API响应格式异常: 缺少choices字段", self.config.provider)

        raw_usage = _field(response, "usage")
        usage = _usage(raw_usage)
        if usage and self.config.provider == LLMProvider.CLAUDE:
            prompt_cache_manager.update_stats(
                cache_creation_input_tokens=_field(raw_usage, "cache_creation_input_tokens") or 0,
                cache_read_input_tokens=usage.cached_tokens, total_input_tokens=usage.prompt_tokens,
            )

        return LLMResponse(
            content=choice.message.content or "", model=response.model, usage=usage,
            finish_reason=choice.finish_reason, reasoning_content=_reasoning(choice.message),
            tool_calls=[_tool_call(call) for call in (_field(choice.message, "tool_calls") or [])] or None,
        )

    async def stream_complete(self, request: LLMRequest):
        """Stream text, reasoning and indexed function deltas, then one metered result."""
        import litellm
        from openai import AsyncStream

        self._validate_request_config()
        litellm.cache = None
        litellm.drop_params = True
        kwargs = self._request_kwargs(request)
        kwargs["stream"] = True
        # LiteLLM also uses this flag to expose normalized native-provider usage.
        kwargs["stream_options"] = {"include_usage": True}

        input_tokens_estimate = TokenEstimator.estimate_messages_tokens(
            [m.to_dict() for m in request.messages], self.config.model, request.tools,
        )
        accumulated_content = ""
        accumulated_reasoning = ""
        calls = {}
        final_usage = None
        finish_reason = None
        response = None
        sdk_stream = None
        provider_usage = None

        async def provider_chunks(stream):
            # LiteLLM 1.x filters reasoning-only deltas and rebuilds usage without the upstream cost.
            nonlocal provider_usage
            async for chunk in stream:
                if chunk.usage is not None:
                    provider_usage = _usage(chunk.usage)
                for choice in chunk.choices:
                    delta = choice.delta
                    reasoning = _reasoning(delta)
                    if reasoning and not _field(delta, "reasoning_content"):
                        delta.reasoning_content = reasoning
                yield chunk

        try:
            first_timeout = self.config.llm_first_token_timeout
            deadline = asyncio.get_running_loop().time() + first_timeout if first_timeout is not None else None
            async with asyncio.timeout_at(deadline):
                client = self._request_client()
                response = await litellm.acompletion(client=client, **kwargs)
                # Deferred native streams otherwise switch to LiteLLM's shared HTTP client.
                if (self._api_base and not is_allowlisted_endpoint(self._api_base)
                        and getattr(response, "completion_stream", None) is None and getattr(response, "make_call", None)):
                    response.completion_stream = await response.make_call(client=client)
                    response._stream_iter = aiter(response.completion_stream)
            sdk_stream = getattr(response, "completion_stream", None)
            if isinstance(sdk_stream, AsyncStream):
                response.completion_stream = provider_chunks(sdk_stream)
            chunks = aiter(response)
            while True:
                try:
                    async with asyncio.timeout_at(deadline):
                        chunk = await anext(chunks)
                except StopAsyncIteration:
                    break
                usage = _usage(_field(chunk, "usage"))
                if usage is not None:
                    final_usage = usage
                choices = _field(chunk, "choices")
                if not choices:
                    continue
                choice = choices[0]
                finish_reason = _field(choice, "finish_reason") or finish_reason
                delta = _field(choice, "delta")
                reasoning = _reasoning(delta)
                content = _field(delta, "content")
                if reasoning or content or _field(delta, "tool_calls"):
                    interval = self.config.llm_stream_timeout
                    deadline = asyncio.get_running_loop().time() + interval if interval is not None else None
                if reasoning:
                    accumulated_reasoning += reasoning
                    yield {"type": "reasoning", "content": reasoning, "accumulated": accumulated_reasoning}
                if content:
                    accumulated_content += content
                    yield {"type": "token", "content": content, "accumulated": accumulated_content}
                for position, raw in enumerate(_field(delta, "tool_calls") or []):
                    index = _field(raw, "index")
                    if index is None:
                        index = position
                    part = _tool_call(raw)
                    call = calls.setdefault(index, _tool_call(None))
                    if part["id"] and part["id"] != call["id"]:
                        call["id"] += part["id"]
                    call["type"] = part["type"]
                    for key in ("name", "arguments"):
                        call["function"][key] += part["function"][key]
                    yield {"type": "tool_call_delta", "index": index, "delta": part}

            tool_calls = [calls[index] for index in sorted(calls)]
            final_usage = provider_usage or final_usage
            if not (finish_reason or accumulated_content or accumulated_reasoning or tool_calls):
                raise LLMError("Empty completion stream", self.config.provider)
            if final_usage is None:
                reasoning_tokens = estimate_tokens(accumulated_reasoning, self.config.model)
                output = estimate_tokens(accumulated_content, self.config.model) + reasoning_tokens
                if tool_calls:
                    output += estimate_tokens(json.dumps(tool_calls, ensure_ascii=False), self.config.model)
                final_usage = LLMUsage(input_tokens_estimate, output, input_tokens_estimate + output,
                                       reasoning_tokens=reasoning_tokens)
            yield {
                "type": "done", "content": accumulated_content, "reasoning_content": accumulated_reasoning,
                "tool_calls": tool_calls, "usage": asdict(final_usage), "finish_reason": finish_reason or "complete",
            }

        except TimeoutError:
            yield {"type": "error", "error_type": "timeout", "error": "Model stream timed out",
                   "user_message": "等待模型输出超时", "accumulated": accumulated_content, "usage": None}

        except litellm.exceptions.RateLimitError as e:
            # 速率限制错误 - 需要特殊处理
            logger.error(f"Stream rate limit error: {e}")
            error_msg = str(e)
            # 区分"余额不足"和"频率超限"
            if any(keyword in error_msg.lower() for keyword in ["余额不足", "资源包", "充值", "quota", "exceeded", "billing"]):
                error_type = "quota_exceeded"
                user_message = "API 配额已用尽，请检查账户余额或升级计划"
            else:
                error_type = "rate_limit"
                # 尝试从错误消息中提取重试时间
                import re
                retry_match = re.search(r"retry\s*(?:in|after)\s*(\d+(?:\.\d+)?)\s*s", error_msg, re.IGNORECASE)
                retry_seconds = float(retry_match.group(1)) if retry_match else 60
                user_message = f"API 调用频率超限，建议等待 {int(retry_seconds)} 秒后重试"

            output_tokens_estimate = estimate_tokens(
                accumulated_content, self.config.model
            ) if accumulated_content else 0
            yield {
                "type": "error",
                "error_type": error_type,
                "error": error_msg,
                "user_message": user_message,
                "accumulated": accumulated_content,
                "usage": {
                    "prompt_tokens": input_tokens_estimate,
                    "completion_tokens": output_tokens_estimate,
                    "total_tokens": input_tokens_estimate + output_tokens_estimate,
                } if accumulated_content else None,
            }

        except litellm.exceptions.AuthenticationError as e:
            # 认证错误 - API Key 无效
            logger.error(f"Stream authentication error: {e}")
            yield {
                "type": "error",
                "error_type": "authentication",
                "error": str(e),
                "user_message": "API Key 无效或已过期，请检查配置",
                "accumulated": accumulated_content,
                "usage": None,
            }

        except litellm.exceptions.APIConnectionError as e:
            # 连接错误 - 网络问题
            logger.error(f"Stream connection error: {e}")
            yield {
                "type": "error",
                "error_type": "connection",
                "error": str(e),
                "user_message": "无法连接到 API 服务，请检查网络连接",
                "accumulated": accumulated_content,
                "usage": None,
            }

        except Exception as e:
            # 其他错误 - 检查是否是包装的速率限制错误
            error_msg = str(e)
            logger.error(f"Stream error: {e}")

            # 检查是否是包装的速率限制错误（如 ServiceUnavailableError 包装 RateLimitError）
            is_rate_limit = any(keyword in error_msg.lower() for keyword in [
                "ratelimiterror", "rate limit", "429", "resource_exhausted",
                "quota exceeded", "too many requests"
            ])

            if is_rate_limit:
                # 按速率限制错误处理
                import re
                # 检查是否是配额用尽
                if any(keyword in error_msg.lower() for keyword in ["quota", "exceeded", "billing"]):
                    error_type = "quota_exceeded"
                    user_message = "API 配额已用尽，请检查账户余额或升级计划"
                else:
                    error_type = "rate_limit"
                    retry_match = re.search(r"retry\s*(?:in|after)\s*(\d+(?:\.\d+)?)\s*s", error_msg, re.IGNORECASE)
                    retry_seconds = float(retry_match.group(1)) if retry_match else 60
                    user_message = f"API 调用频率超限，建议等待 {int(retry_seconds)} 秒后重试"
            else:
                error_type = "unknown"
                user_message = "LLM 调用发生错误，请重试"

            output_tokens_estimate = estimate_tokens(
                accumulated_content, self.config.model
            ) if accumulated_content else 0
            yield {
                "type": "error",
                "error_type": error_type,
                "error": error_msg,
                "user_message": user_message,
                "accumulated": accumulated_content,
                "usage": {
                    "prompt_tokens": input_tokens_estimate,
                    "completion_tokens": output_tokens_estimate,
                    "total_tokens": input_tokens_estimate + output_tokens_estimate,
                } if accumulated_content else None,
            }

        finally:
            if isinstance(sdk_stream, AsyncStream):
                await sdk_stream.close()
            close = getattr(response, "aclose", None)
            if close is not None:
                await close()

    async def validate_config(self) -> bool:
        """Explicit preflight, including DNS for custom endpoints."""
        self._validate_request_config()
        if self._api_base and not is_allowlisted_endpoint(self._api_base):
            await asyncio.to_thread(validate_outbound_endpoint_ip, self._api_base)
        return True

    def _validate_request_config(self) -> bool:
        """Actual requests resolve and pin the destination in the HTTP request hook."""
        if self.config.provider in {LLMProvider.OPENAI_COMPATIBLE, LLMProvider.AZURE} and not self._api_base:
            raise LLMError("该提供商需要配置 Base URL", self.config.provider)
        if self._api_base:
            trusted_model_endpoint(self._api_base)
        # LiteLLM treats this prefix as a reference to a process secret.
        if self.config.api_key and self.config.api_key.startswith("os.environ/"):
            raise LLMError("API Key 必须是密钥值", self.config.provider)
        # Ollama 不需要 API Key
        if self.config.provider == LLMProvider.OLLAMA:
            if not self.config.model:
                raise LLMError("未指定 Ollama 模型", LLMProvider.OLLAMA)
            return True

        # 其他提供商需要 API Key
        if not self.config.api_key:
            raise LLMError(
                f"API Key未配置 ({self.config.provider.value})",
                self.config.provider,
            )

        # check for placeholder keys
        if (self.config.api_key.lower().startswith("sk-your-") or "***" in self.config.api_key
                or self.config.api_key.lower() == "your-api-key-here"):
             raise LLMError(
                "无效的 API Key (使用了占位符)",
                self.config.provider,
                401
            )

        if not self.config.model:
            raise LLMError(
                f"未指定模型 ({self.config.provider.value})",
                self.config.provider,
            )

        return True

    @classmethod
    def supports_provider(cls, provider: LLMProvider) -> bool:
        """检查是否支持指定的提供商"""
        return provider in cls.PROVIDER_PREFIX_MAP
