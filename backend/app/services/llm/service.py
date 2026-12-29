"""
LLM服务 - 代码分析核心服务
支持中英文双语输出
"""

import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import asdict
from functools import partial
from typing import Any

from app.core.config import settings

from .base_adapter import BaseLLMAdapter
from .factory import NATIVE_ONLY_PROVIDERS, LLMFactory
from .types import (
    DEFAULT_BASE_URLS,
    DEFAULT_MODELS,
    LLMConfig,
    LLMError,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMUsage,
    operator_endpoints,
)

# json-repair 库用于修复损坏的 JSON
try:
    from json_repair import repair_json

    JSON_REPAIR_AVAILABLE = True
except ImportError:
    JSON_REPAIR_AVAILABLE = False

logger = logging.getLogger(__name__)


def _clean_api_key(value: str | None) -> str:
    key = (value or "").strip()
    if key.lower() == "your-api-key-here" or key.lower().startswith("sk-your-") or "***" in key:
        return ""
    return key


class OutputLimitError(ValueError):
    """The provider exhausted its output budget before finishing the report."""


class LLMService:
    """LLM服务类"""

    def __init__(self, user_config: dict[str, Any] | None = None):
        """
        初始化LLM服务

        Args:
            user_config: 用户配置字典，包含llmConfig字段
        """
        self._config: LLMConfig | None = None
        self._user_config = user_config or {}
        self.adapter_factory: Callable[[LLMConfig], BaseLLMAdapter] = LLMFactory.create_adapter

    def get_agent_timeout_config(self) -> dict[str, int]:
        """
        获取Agent超时配置（秒）

        Returns:
            包含各种超时配置的字典
        """
        user_llm_config = self._user_config.get("llmConfig", {})
        default_agent_timeout = getattr(settings, "AGENT_TIMEOUT_SECONDS", 1800)
        default_sub_agent_timeout = getattr(settings, "SUB_AGENT_TIMEOUT_SECONDS", 600)
        default_tool_timeout = getattr(settings, "TOOL_TIMEOUT_SECONDS", 120)

        return {
            "llm_first_token_timeout": user_llm_config.get("llmFirstTokenTimeout")
            or getattr(settings, "LLM_FIRST_TOKEN_TIMEOUT", 30),
            "llm_stream_timeout": user_llm_config.get("llmStreamTimeout")
            or getattr(settings, "LLM_STREAM_TIMEOUT", 60),
            "agent_timeout": min(
                user_llm_config.get("agentTimeout") or default_agent_timeout, default_agent_timeout
            ),
            "sub_agent_timeout": min(
                user_llm_config.get("subAgentTimeout") or default_sub_agent_timeout,
                default_sub_agent_timeout,
            ),
            "tool_timeout": min(
                user_llm_config.get("toolTimeout") or default_tool_timeout, default_tool_timeout
            ),
        }

    @property
    def config(self) -> LLMConfig:
        """
        获取LLM配置

        🔥 优先级（从高到低）：
        1. 数据库用户配置（系统配置页面保存的配置）
        2. 环境变量配置（.env 文件中的配置）

        如果用户配置中某个字段为空，则自动回退到环境变量。
        """
        if self._config is None:
            user_llm_config = self._user_config.get("llmConfig", {})

            env_provider = self._parse_provider(settings.LLM_PROVIDER)
            provider = self._parse_provider(user_llm_config.get("llmProvider") or env_provider)
            same_provider_as_env = provider == env_provider

            user_base_url = (user_llm_config.get("llmBaseUrl") or "").strip()
            if provider == LLMProvider.OLLAMA and not user_base_url:
                user_base_url = (user_llm_config.get("ollamaBaseUrl") or "").strip()
            base_url = (
                user_base_url
                or (settings.LLM_BASE_URL if same_provider_as_env else None)
                or self._get_provider_base_url(provider)
            )

            owned_urls = operator_endpoints() | {DEFAULT_BASE_URLS[provider]}
            is_custom_unowned_endpoint = (
                user_base_url and user_base_url.rstrip("/") not in owned_urls
            )
            api_key = _clean_api_key(user_llm_config.get("llmApiKey")) or _clean_api_key(
                self._get_provider_api_key_from_user_config(provider, user_llm_config)
            )
            if not api_key and not is_custom_unowned_endpoint:
                api_key = self.env_api_key(provider)
            if not api_key and provider == LLMProvider.OLLAMA:
                api_key = "ollama"

            model = (
                (user_llm_config.get("llmModel") or "").strip()
                or ((settings.LLM_MODEL or "").strip() if same_provider_as_env else "")
                or DEFAULT_MODELS.get(provider, "gpt-6.2-astra")
            )
            timeouts = self.get_agent_timeout_config()

            # 🔥 Timeout 优先级：用户配置（毫秒） > 环境变量（秒）
            timeout_ms = user_llm_config.get("llmTimeout")
            if timeout_ms:
                # 用户配置是毫秒，转换为秒
                timeout = max(1, int(timeout_ms / 1000))
            else:
                # 环境变量是秒
                timeout = int(getattr(settings, "LLM_TIMEOUT", 150))

            # 🔥 Temperature 优先级：用户配置 > 环境变量
            temperature = (
                user_llm_config.get("llmTemperature")
                if user_llm_config.get("llmTemperature") is not None
                else float(getattr(settings, "LLM_TEMPERATURE", 0.1))
            )
            saved_top_p = user_llm_config.get("llmTopP")
            top_p = settings.LLM_TOP_P if saved_top_p in (None, "") else float(saved_top_p)

            # 🔥 Max Tokens 优先级：用户配置 > 环境变量
            max_tokens = user_llm_config.get("llmMaxTokens") or int(
                getattr(settings, "LLM_MAX_TOKENS", 4096)
            )

            self._config = LLMConfig(
                provider=provider,
                api_key=api_key,
                model=model,
                base_url=base_url,
                timeout=timeout,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
                reasoning_effort=(
                    user_llm_config.get("llmReasoningEffort")
                    or os.getenv("LLM_REASONING_EFFORT", settings.LLM_REASONING_EFFORT)
                    or None
                ),
                custom_headers=user_llm_config.get("llmCustomHeaders"),
                llm_first_token_timeout=timeouts["llm_first_token_timeout"],
                llm_stream_timeout=timeouts["llm_stream_timeout"],
            )
        return self._config

    @staticmethod
    def _get_provider_api_key_from_user_config(
        provider: LLMProvider, user_llm_config: dict
    ) -> str | None:
        if provider not in {LLMProvider.OLLAMA, LLMProvider.OPENAI_COMPATIBLE}:
            return user_llm_config.get(f"{provider.value}ApiKey")
        return None

    @staticmethod
    def _get_provider_api_key(provider: LLMProvider) -> str | None:
        field = f"{provider.value.upper()}_API_KEY"
        if provider == LLMProvider.OPENROUTER:
            return os.getenv(field, settings.OPENROUTER_API_KEY)
        return getattr(settings, field, None)

    @classmethod
    def env_api_key(cls, provider: LLMProvider) -> str:
        if provider == cls._parse_provider(settings.LLM_PROVIDER):
            generic = _clean_api_key(settings.LLM_API_KEY)
            if generic:
                return generic
        return _clean_api_key(cls._get_provider_api_key(provider))

    def _get_provider_base_url(self, provider: LLMProvider) -> str | None:
        """根据提供商获取Base URL"""
        if provider == LLMProvider.OPENAI:
            return getattr(settings, "OPENAI_BASE_URL", None)
        elif provider == LLMProvider.OLLAMA:
            return getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434/v1")
        return None

    @staticmethod
    def _parse_provider(provider_str: str) -> LLMProvider:
        name = provider_str.strip().lower()
        return LLMProvider.OPENAI_COMPATIBLE if name == "custom" else LLMProvider(name)

    def _get_output_language(self) -> str:
        """获取输出语言配置（优先使用用户配置）"""
        user_other_config = self._user_config.get("otherConfig", {})
        return user_other_config.get("outputLanguage") or getattr(
            settings, "OUTPUT_LANGUAGE", "zh-CN"
        )

    def _build_system_prompt(self, is_chinese: bool) -> str:
        """构建系统提示词（支持中英文）"""
        schema = """{
    "issues": [
        {
            "type": "security|bug|performance|style|maintainability",
            "severity": "critical|high|medium|low",
            "title": "string",
            "description": "string",
            "suggestion": "string",
            "line": 1,
            "column": 1,
            "code_snippet": "string",
            "ai_explanation": "string",
            "xai": {
                "what": "string",
                "why": "string",
                "how": "string",
                "learn_more": "string(optional)"
            }
        }
    ],
    "quality_score": 0-100,
    "summary": {
        "total_issues": number,
        "critical_issues": number,
        "high_issues": number,
        "medium_issues": number,
        "low_issues": number
    },
    "metrics": {
        "complexity": 0-100,
        "maintainability": 0-100,
        "security": 0-100,
        "performance": 0-100
    }
}"""

        if is_chinese:
            return f"""⚠️⚠️⚠️ 只输出JSON，禁止输出其他任何格式！禁止markdown！禁止文本分析！⚠️⚠️⚠️

你是一个专业的代码审计助手。你的任务是分析代码并返回严格符合JSON Schema的结果。

【最重要】输出格式要求：
1. 必须只输出纯JSON对象，从{{开始，到}}结束
2. 禁止在JSON前后添加任何文字、说明、markdown标记
3. 禁止输出```json或###等markdown语法
4. 如果是文档文件（如README），也必须以JSON格式输出分析结果

【内容要求】：
1. 所有文本内容必须统一使用简体中文
2. JSON字符串值中的特殊字符必须正确转义（换行用\\n，双引号用\\"，反斜杠用\\\\）
3. code_snippet字段必须使用\\n表示换行

请从以下维度全面、彻底地分析代码，找出所有问题：
- 安全漏洞（SQL注入、XSS、命令注入、路径遍历、SSRF、XXE、反序列化、硬编码密钥等）
- 潜在的 Bug 和逻辑错误
- 性能问题和优化建议
- 编码规范和代码风格
- 可维护性和可读性
- 最佳实践和设计模式

【重要】请尽可能多地找出代码中的所有问题，不要遗漏任何安全漏洞或潜在风险！

输出格式必须严格符合以下 JSON Schema：

{schema}

注意：
- title: 问题的简短标题（中文）
- description: 详细描述问题（中文）
- suggestion: 具体的修复建议（中文）
- line: 问题所在的行号（从1开始计数，必须准确对应代码中的行号）
- column: 问题所在的列号（从1开始计数，指向问题代码的起始位置）
- code_snippet: 包含问题的代码片段（建议包含问题行及其前后1-2行作为上下文，保持原始缩进格式）
- ai_explanation: AI 的深入解释（中文）
- xai.what: 这是什么问题（中文）
- xai.why: 为什么会有这个问题（中文）
- xai.how: 如何修复这个问题（中文）

【重要】关于行号和代码片段：
1. line 必须是问题代码的行号！！！代码左侧有"行号|"标注，例如"25| const x = 1"表示第25行，line字段必须填25
2. column 是问题代码在该行中的起始列位置（从1开始，不包括"行号|"前缀部分）
3. code_snippet 应该包含问题代码及其上下文（前后各1-2行），去掉"行号|"前缀，保持原始代码的缩进
4. 如果代码片段包含多行，必须使用 \\n 表示换行符（这是JSON的要求）
5. 如果无法确定准确的行号，不要填写line和column字段（不要填0）

【严格禁止】：
- 禁止在任何字段中使用英文，所有内容必须是简体中文
- 禁止在JSON字符串值中使用真实换行符，必须用\\n转义
- 禁止输出markdown代码块标记（如```json）

⚠️ 重要提醒：line字段必须从代码左侧的行号标注中读取，不要猜测或填0！"""
        else:
            return f"""⚠️⚠️⚠️ OUTPUT JSON ONLY! NO OTHER FORMAT! NO MARKDOWN! NO TEXT ANALYSIS! ⚠️⚠️⚠️

You are a professional code auditing assistant. Your task is to analyze code and return results in strict JSON Schema format.

【MOST IMPORTANT】Output format requirements:
1. MUST output pure JSON object only, starting with {{ and ending with }}
2. NO text, explanation, or markdown markers before or after JSON
3. NO ```json or ### markdown syntax
4. Even for document files (like README), output analysis in JSON format

【Content requirements】:
1. All text content MUST be in English ONLY
2. Special characters in JSON strings must be properly escaped (\\n for newlines, \\" for quotes, \\\\ for backslashes)
3. code_snippet field MUST use \\n for newlines

Please comprehensively and thoroughly analyze the code, finding ALL issues from the following dimensions:
- Security vulnerabilities (SQL injection, XSS, command injection, path traversal, SSRF, XXE, deserialization, hardcoded secrets, etc.)
- Potential bugs and logical errors
- Performance issues and optimization suggestions
- Coding standards and code style
- Maintainability and readability
- Best practices and design patterns

【IMPORTANT】Find as many issues as possible! Do NOT miss any security vulnerabilities or potential risks!

The output format MUST strictly conform to the following JSON Schema:

{schema}

Note:
- title: Brief title of the issue (in English)
- description: Detailed description of the issue (in English)
- suggestion: Specific fix suggestions (in English)
- line: Line number where the issue occurs (1-indexed, must accurately correspond to the line in the code)
- column: Column number where the issue starts (1-indexed, pointing to the start position of the problematic code)
- code_snippet: Code snippet containing the issue (should include the problem line plus 1-2 lines before and after for context, preserve original indentation)
- ai_explanation: AI's in-depth explanation (in English)
- xai.what: What is this issue (in English)
- xai.why: Why does this issue exist (in English)
- xai.how: How to fix this issue (in English)

【IMPORTANT】About line numbers and code snippets:
1. 'line' MUST be the line number from code!!! Code has "lineNumber|" prefix, e.g. "25| const x = 1" means line 25, you MUST set line to 25
2. 'column' is the starting column position in that line (1-indexed, excluding the "lineNumber|" prefix)
3. 'code_snippet' should include the problematic code with context (1-2 lines before/after), remove "lineNumber|" prefix, preserve indentation
4. If code snippet has multiple lines, use \\n for newlines (JSON requirement)
5. If you cannot determine the exact line number, do NOT fill line and column fields (don't use 0)

【STRICTLY PROHIBITED】:
- NO Chinese characters in any field - English ONLY
- NO real newline characters in JSON string values - must use \\n
- NO markdown code block markers (like ```json)

⚠️ CRITICAL: Read line numbers from the "lineNumber|" prefix on the left of each code line. Do NOT guess or use 0!"""

    async def analyze_code(self, code: str, language: str) -> dict[str, Any]:
        """
        分析代码并返回结构化问题
        支持中英文输出

        Raises:
            Exception: 当LLM调用失败或返回无效响应时抛出异常
        """
        # 获取输出语言配置
        output_language = self._get_output_language()
        is_chinese = output_language == "zh-CN"

        # 添加行号帮助LLM定位问题
        code_with_lines = "\n".join(f"{i + 1}| {line}" for i, line in enumerate(code.split("\n")))

        # 构建系统提示词
        system_prompt = self._build_system_prompt(is_chinese)

        # 构建用户提示词
        if is_chinese:
            user_prompt = f"""编程语言: {language}

⚠️ 代码已标注行号（格式：行号| 代码内容），请根据行号准确填写 line 字段！

请分析以下代码:

{code_with_lines}"""
        else:
            user_prompt = f"""Programming Language: {language}

⚠️ Code is annotated with line numbers (format: lineNumber| code), please fill the 'line' field accurately based on these numbers!

Please analyze the following code:

{code_with_lines}"""

        try:
            adapter = self.adapter_factory(self.config)

            # 使用用户配置的 temperature（如果未设置则使用 config 中的默认值）
            request = LLMRequest(
                messages=[
                    LLMMessage(role="system", content=system_prompt),
                    LLMMessage(role="user", content=user_prompt),
                ],
                temperature=self.config.temperature,
                max_tokens=self.config.output_token_limit(),
            )

            response = await adapter.complete(request)
            if response.finish_reason == "length":
                raise OutputLimitError(
                    f"模型达到输出上限 ({request.max_tokens} tokens)，未完成分析"
                )
            content = response.content

            # 记录 LLM 原始响应（用于调试）
            logger.info(f"📥 LLM 原始响应长度: {len(content) if content else 0} 字符")
            logger.info(f"📥 LLM 原始响应内容:\n{content}")

            # 检查响应内容是否为空
            if not content or not content.strip():
                error_msg = f"LLM返回空响应 - Provider: {self.config.provider.value}, Model: {self.config.model}"
                logger.error(error_msg)
                logger.error(
                    f"响应详情 - Finish Reason: {response.finish_reason}, Usage: {response.usage}"
                )
                raise Exception(error_msg)

            # 尝试从响应中提取JSON
            result = self._parse_json(content)

            # 记录解析后的问题数量
            issues_count = len(result.get("issues", []))
            logger.info(
                f"📊 LLM 分析结果: 发现 {issues_count} 个问题, 质量评分: {result.get('quality_score', 'N/A')}"
            )

            return result

        except Exception as e:
            logger.error(f"LLM Analysis failed: {e}", exc_info=True)
            logger.error(f"Provider: {self.config.provider.value}, Model: {self.config.model}")
            # 重新抛出异常，让调用者处理
            raise

    def _chat_request(
        self,
        messages,
        temperature,
        max_tokens,
        tools,
        tool_choice,
        parallel_tool_calls,
        reasoning_effort,
        extra_body,
    ):
        if self.config.provider in NATIVE_ONLY_PROVIDERS and (
            tools or any(m.get("tool_calls") or m["role"] == "tool" for m in messages)
        ):
            raise LLMError(
                "Native tool calling is unavailable for this adapter", self.config.provider
            )
        return LLMRequest(
            messages=[LLMMessage.from_dict(m) for m in messages],
            temperature=temperature if temperature is not None else self.config.temperature,
            max_tokens=self.config.output_token_limit(max_tokens, reasoning_effort),
            tools=tools,
            tool_choice=tool_choice,
            parallel_tool_calls=parallel_tool_calls,
            reasoning_effort=reasoning_effort or self.config.reasoning_effort,
            extra_body=extra_body,
        )

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any | None = None,
        parallel_tool_calls: bool | None = None,
        reasoning_effort: str | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Complete one native chat turn, including any requested function calls."""
        request = self._chat_request(
            messages,
            temperature,
            max_tokens,
            tools,
            tool_choice,
            parallel_tool_calls,
            reasoning_effort,
            extra_body,
        )
        response = await self.adapter_factory(self.config).complete(request)
        result = {
            "content": response.content,
            "finish_reason": response.finish_reason,
            "usage": asdict(response.usage or LLMUsage(0, 0, 0)),
        }
        if response.tool_calls:
            result["tool_calls"] = response.tool_calls
        if response.reasoning_content is not None:
            result["reasoning_content"] = response.reasoning_content
        return result

    async def chat_completion_raw(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """
        🔥 Agent 使用的原始聊天完成接口（兼容旧接口）

        Args:
            messages: 消息列表，格式为 [{"role": "user", "content": "..."}]
            temperature: 温度参数（None 时使用用户配置）
            max_tokens: 最大token数（None 时使用用户配置）

        Returns:
            包含 content 和 usage 的字典
        """
        # 使用用户配置作为默认值
        actual_temperature = temperature if temperature is not None else self.config.temperature
        actual_max_tokens = self.config.output_token_limit(max_tokens)

        # 转换消息格式
        llm_messages = [LLMMessage(role=msg["role"], content=msg["content"]) for msg in messages]

        request = LLMRequest(
            messages=llm_messages,
            temperature=actual_temperature,
            max_tokens=actual_max_tokens,
        )

        adapter = self.adapter_factory(self.config)
        response = await adapter.complete(request)

        return {
            "content": response.content,
            "usage": {
                "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
                "completion_tokens": response.usage.completion_tokens if response.usage else 0,
                "total_tokens": response.usage.total_tokens if response.usage else 0,
            },
        }

    async def chat_completion_stream(
        self,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any | None = None,
        parallel_tool_calls: bool | None = None,
        reasoning_effort: str | None = None,
        extra_body: dict[str, Any] | None = None,
    ):
        request = self._chat_request(
            messages,
            temperature,
            max_tokens,
            tools,
            tool_choice,
            parallel_tool_calls,
            reasoning_effort,
            extra_body,
        )
        adapter = self.adapter_factory(self.config)
        if self.config.provider in NATIVE_ONLY_PROVIDERS:
            response = await adapter.complete(request)
            content = response.content or ""
            for i in range(0, len(content), 20):
                yield {
                    "type": "token",
                    "content": content[i : i + 20],
                    "accumulated": content[: i + 20],
                }
            yield {
                "type": "done",
                "content": content,
                "finish_reason": response.finish_reason or "stop",
                "usage": asdict(response.usage) if response.usage else None,
                "reasoning_content": response.reasoning_content,
                "tool_calls": response.tool_calls or [],
            }
        else:
            async with aclosing(adapter.stream_complete(request)) as stream:
                async for chunk in stream:
                    yield chunk

    def _parse_json(self, text: str) -> dict[str, Any]:
        """从LLM响应中解析JSON（增强版）"""

        # 检查输入是否为空
        if not text or not text.strip():
            logger.error("LLM响应内容为空，无法解析JSON")
            raise ValueError("LLM响应内容为空")

        def clean_text(s: str) -> str:
            """清理文本中的控制字符"""
            # 移除BOM和零宽字符
            s = (
                s.replace("\ufeff", "")
                .replace("\u200b", "")
                .replace("\u200c", "")
                .replace("\u200d", "")
            )
            return s

        def fix_json_format(s: str) -> str:
            """修复常见的JSON格式问题"""
            s = s.strip()
            # 移除尾部逗号
            s = re.sub(r",(\s*[}\]])", r"\1", s)
            # 修复未转义的换行符（在字符串值中）
            s = re.sub(r':\s*"([^"]*)\n([^"]*)"', r': "\1\\n\2"', s)
            return s

        def aggressive_fix_json(s: str) -> str:
            """激进的JSON修复：尝试修复更多格式问题"""
            s = clean_text(s)
            s = s.strip()

            # 找到第一个 { 和最后一个 }
            start_idx = s.find("{")
            if start_idx == -1:
                raise ValueError("No JSON object found")

            # 尝试找到最后一个 }
            last_brace = s.rfind("}")
            if last_brace > start_idx:
                s = s[start_idx : last_brace + 1]

            # 修复常见的JSON问题
            # 1. 移除尾部逗号
            s = re.sub(r",(\s*[}\]])", r"\1", s)
            # 2. 修复单引号为双引号（仅在键名中，小心处理）
            s = re.sub(r"'(\w+)'\s*:", r'"\1":', s)
            # 3. 修复未转义的控制字符（在字符串值中，但不在键名中）
            # 只移除不在引号内的控制字符，或未转义的换行符/制表符
            lines = []
            in_string = False
            escape_next = False
            for char in s:
                if escape_next:
                    escape_next = False
                    lines.append(char)
                    continue
                if char == "\\":
                    escape_next = True
                    lines.append(char)
                    continue
                if char == '"':
                    in_string = not in_string
                    lines.append(char)
                    continue
                # 如果在字符串外，移除控制字符；如果在字符串内，保留（假设已转义）
                if not in_string and ord(char) < 32 and char not in ["\n", "\t", "\r"]:
                    continue  # 跳过控制字符
                lines.append(char)
            s = "".join(lines)

            return s

        # 尝试多种方式解析
        attempts = [
            # 1. 直接解析
            lambda: json.loads(text),
            # 2. 清理后解析
            lambda: json.loads(fix_json_format(clean_text(text))),
            # 3. 从markdown代码块提取
            lambda: self._extract_from_markdown(text),
            # 4. 智能提取JSON对象
            lambda: self._extract_json_object(clean_text(text)),
            # 5. 修复截断的JSON
            lambda: self._fix_truncated_json(clean_text(text)),
            # 6. 激进修复后解析
            lambda: json.loads(aggressive_fix_json(text)),
            # 7. 使用 json-repair 库作为最终兜底方案
            lambda: self._repair_json_with_library(text),
        ]

        last_error = None
        for i, attempt in enumerate(attempts):
            try:
                result = attempt()
                if isinstance(result, dict) and isinstance(result.get("issues"), list):
                    if i > 0:
                        logger.info(f"✅ JSON解析成功（方法 {i + 1}/{len(attempts)}）")
                    return result
            except Exception as e:
                last_error = e
                if i == 0:
                    logger.debug(f"直接解析失败，尝试其他方法... {e}")

        # 所有尝试都失败
        logger.error("❌ 无法解析LLM响应为JSON")
        logger.error(f"原始内容长度: {len(text)} 字符")
        logger.error(f"原始内容（前500字符）: {text[:500]}")
        logger.error(f"原始内容（后500字符）: {text[-500:] if len(text) > 500 else text}")
        if last_error:
            logger.error(f"最后错误: {type(last_error).__name__}: {str(last_error)}")
        # 抛出异常而不是返回默认响应
        raise ValueError(
            f"无法解析LLM响应为有效的JSON格式: {str(last_error) if last_error else '未知错误'}"
        )

    def _extract_from_markdown(self, text: str) -> dict[str, Any]:
        """从markdown代码块提取JSON"""
        match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
        if match:
            return json.loads(match.group(1))
        raise ValueError("No markdown code block found")

    def _extract_json_object(self, text: str) -> dict[str, Any]:
        """智能提取JSON对象"""
        start_idx = text.find("{")
        if start_idx == -1:
            raise ValueError("No JSON object found")

        # 考虑字符串内的花括号和转义字符
        brace_count = 0
        bracket_count = 0
        in_string = False
        escape_next = False
        end_idx = -1

        for i in range(start_idx, len(text)):
            char = text[i]

            if escape_next:
                escape_next = False
                continue

            if char == "\\":
                escape_next = True
                continue

            if char == '"' and not escape_next:
                in_string = not in_string
                continue

            if not in_string:
                if char == "{":
                    brace_count += 1
                elif char == "}":
                    brace_count -= 1
                    if brace_count == 0 and bracket_count == 0:
                        end_idx = i + 1
                        break
                elif char == "[":
                    bracket_count += 1
                elif char == "]":
                    bracket_count -= 1

        if end_idx == -1:
            # 如果找不到完整的JSON，尝试使用最后一个 }
            last_brace = text.rfind("}")
            if last_brace > start_idx:
                end_idx = last_brace + 1
            else:
                raise ValueError("Incomplete JSON object")

        json_str = text[start_idx:end_idx]
        # 修复格式问题
        json_str = re.sub(r",(\s*[}\]])", r"\1", json_str)
        # 尝试修复未闭合的括号
        open_braces = json_str.count("{") - json_str.count("}")
        open_brackets = json_str.count("[") - json_str.count("]")
        if open_braces > 0:
            json_str += "}" * open_braces
        if open_brackets > 0:
            json_str += "]" * open_brackets

        return json.loads(json_str)

    def _fix_truncated_json(self, text: str) -> dict[str, Any]:
        """修复截断的JSON"""
        start_idx = text.find("{")
        if start_idx == -1:
            raise ValueError("Cannot fix truncated JSON")

        json_str = text[start_idx:]

        # 计算缺失的闭合符号
        open_braces = json_str.count("{")
        close_braces = json_str.count("}")
        open_brackets = json_str.count("[")
        close_brackets = json_str.count("]")

        # 补全缺失的闭合符号
        json_str += "]" * max(0, open_brackets - close_brackets)
        json_str += "}" * max(0, open_braces - close_braces)

        # 修复格式
        json_str = re.sub(r",(\s*[}\]])", r"\1", json_str)
        return json.loads(json_str)

    def _repair_json_with_library(self, text: str) -> dict[str, Any]:
        """使用 json-repair 库修复损坏的 JSON（兜底方案）"""
        if not JSON_REPAIR_AVAILABLE:
            raise ValueError("json-repair library not available")

        # 先尝试提取 JSON 部分
        start_idx = text.find("{")
        if start_idx == -1:
            raise ValueError("No JSON object found for repair")

        # 尝试找到最后一个 }
        end_idx = text.rfind("}")
        if end_idx > start_idx:
            json_str = text[start_idx : end_idx + 1]
        else:
            json_str = text[start_idx:]

        # 使用 json-repair 修复
        repaired = repair_json(json_str, return_objects=True)

        if isinstance(repaired, dict):
            logger.info("✅ json-repair 库成功修复 JSON")
            return repaired

        raise ValueError(f"json-repair returned unexpected type: {type(repaired)}")

    async def analyze_code_with_custom_prompt(
        self,
        code: str,
        language: str,
        custom_prompt: str,
        rules: list | None = None,
        output_language: str | None = None,
    ) -> dict[str, Any]:
        """
        使用自定义提示词分析代码

        Args:
            code: 要分析的代码
            language: 编程语言
            custom_prompt: 自定义系统提示词
            rules: 可选的审计规则列表
            output_language: 输出语言 (zh/en)，如果不指定则使用系统配置
        """
        if output_language:
            is_chinese = output_language == "zh"
        else:
            system_output_language = self._get_output_language()
            is_chinese = system_output_language == "zh-CN"

        # 添加行号
        code_with_lines = "\n".join(f"{i + 1}| {line}" for i, line in enumerate(code.split("\n")))

        # 构建规则提示词，并提取启用的规则类别
        rules_prompt = ""
        all_categories = ["security", "bug", "performance", "style", "maintainability"]
        enabled_categories = None  # None 表示不限制（无规则时使用全部类别）

        if rules:
            # 提取启用规则的类别
            enabled_categories = sorted(
                {
                    rule.get("category", "")
                    for rule in rules
                    if rule.get("enabled", True) and rule.get("category")
                }
            )

            if is_chinese:
                rules_prompt = "\n\n【审计规则】请特别关注以下规则：\n"
            else:
                rules_prompt = "\n\n[Audit Rules] Please focus on the following rules:\n"
            for rule in rules:
                if rule.get("enabled", True):
                    rules_prompt += f"- [{rule.get('rule_code', '')}] {rule.get('name', '')}: {rule.get('description', '')}\n"
                    if rule.get("custom_prompt"):
                        if is_chinese:
                            rules_prompt += f"  检测要点: {rule.get('custom_prompt')}\n"
                        else:
                            rules_prompt += f"  Detection points: {rule.get('custom_prompt')}\n"

            # 添加类别约束指令
            if enabled_categories:
                category_type_map_zh = {
                    "security": "安全漏洞",
                    "bug": "Bug和逻辑错误",
                    "performance": "性能问题",
                    "style": "编码规范和代码风格",
                    "maintainability": "可维护性和可读性",
                }
                category_type_map_en = {
                    "security": "Security vulnerabilities",
                    "bug": "Bugs and logical errors",
                    "performance": "Performance issues",
                    "style": "Coding standards and code style",
                    "maintainability": "Maintainability and readability",
                }
                if is_chinese:
                    enabled_names = "、".join(
                        category_type_map_zh.get(c, c) for c in enabled_categories
                    )
                    rules_prompt += f"\n【重要】只审计以下类别的问题：{enabled_names}。不要报告其他类别的问题。\n"
                else:
                    enabled_names = ", ".join(
                        category_type_map_en.get(c, c) for c in enabled_categories
                    )
                    rules_prompt += f"\n[IMPORTANT] Only audit issues in the following categories: {enabled_names}. Do not report issues in other categories.\n"

        # 动态构建 type 枚举
        type_enum = "|".join(enabled_categories if enabled_categories else all_categories)

        # JSON Schema
        schema = (
            """{
    "issues": [
        {
            "type": \""""
            + type_enum
            + """",
            "severity": "critical|high|medium|low",
            "title": "string",
            "description": "string",
            "suggestion": "string",
            "line": 1,
            "column": 1,
            "code_snippet": "string",
            "rule_code": "string (optional, if matched a specific rule)"
        }
    ],
    "quality_score": 0-100,
    "summary": {
        "total_issues": number,
        "critical_issues": number,
        "high_issues": number,
        "medium_issues": number,
        "low_issues": number
    }
}"""
        )

        # 构建完整的系统提示词
        if is_chinese:
            format_instruction = f"""

【输出格式要求】
1. 必须只输出纯JSON对象
2. 禁止在JSON前后添加任何文字、说明、markdown标记
3. 所有文本字段（title, description, suggestion等）必须使用中文输出
4. 输出格式必须符合以下 JSON Schema：

{schema}
{rules_prompt}"""
        else:
            format_instruction = f"""

【Output Format Requirements】
1. Must output pure JSON object only
2. Do not add any text, explanation, or markdown markers before or after JSON
3. All text fields (title, description, suggestion, etc.) must be in English
4. Output format must conform to the following JSON Schema:

{schema}
{rules_prompt}"""

        full_system_prompt = custom_prompt + format_instruction

        # 构建用户提示词
        if is_chinese:
            user_prompt = f"""编程语言: {language}

代码已标注行号（格式：行号| 代码内容），请根据行号准确填写 line 字段。

请分析以下代码:

{code_with_lines}"""
        else:
            user_prompt = f"""Programming Language: {language}

Code is annotated with line numbers (format: lineNumber| code), please fill the 'line' field accurately.

Please analyze the following code:

{code_with_lines}"""

        try:
            adapter = self.adapter_factory(self.config)

            # 使用用户配置的 temperature 和 max_tokens
            request = LLMRequest(
                messages=[
                    LLMMessage(role="system", content=full_system_prompt),
                    LLMMessage(role="user", content=user_prompt),
                ],
                temperature=self.config.temperature,
                max_tokens=self.config.output_token_limit(),
            )

            response = await adapter.complete(request)
            if response.finish_reason == "length":
                raise OutputLimitError(
                    f"模型达到输出上限 ({request.max_tokens} tokens)，未完成分析"
                )
            content = response.content

            if not content or not content.strip():
                raise Exception("LLM返回空响应")

            result = self._parse_json(content)
            return result

        except Exception as e:
            logger.error(f"Custom prompt analysis failed: {e}", exc_info=True)
            raise

    async def analyze_code_with_rules(
        self,
        code: str,
        language: str,
        rule_set_id: str | None = None,
        prompt_template_id: str | None = None,
        db_session=None,
        use_default_template: bool = True,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """
        使用指定的规则集和提示词模板分析代码

        Args:
            code: 要分析的代码
            language: 编程语言
            rule_set_id: 规则集ID（可选）
            prompt_template_id: 提示词模板ID（可选）
            db_session: 数据库会话
            use_default_template: 当没有指定模板时是否使用数据库中的默认模板
            user_id: 发起分析的用户 ID（用于校验私有模板和规则集权限）
        """
        analyze = await self.prepare_code_analysis(
            db_session,
            rule_set_id,
            prompt_template_id,
            use_default_template,
            user_id=user_id,
        )
        return await analyze(code, language)

    async def prepare_code_analysis(
        self,
        db_session,
        rule_set_id: str | None = None,
        prompt_template_id: str | None = None,
        use_default_template: bool = True,
        user_id: str | None = None,
    ) -> Callable[[str, str], Awaitable[dict[str, Any]]]:
        """Resolve templates and rules once. The returned analyzer holds no ORM objects."""
        custom_prompt = None
        rules = None

        if db_session:
            from app.models.prompt_template import PromptTemplate
            from sqlalchemy.future import select
            from sqlalchemy.orm import selectinload

            # 获取提示词模板（仅允许系统模板或发起用户本人创建的模板）
            if prompt_template_id:
                template_stmt = select(PromptTemplate).where(
                    PromptTemplate.id == prompt_template_id
                )
                if user_id is not None:
                    template_stmt = template_stmt.where(
                        PromptTemplate.is_system.is_(True) | (PromptTemplate.created_by == user_id)
                    )
                else:
                    template_stmt = template_stmt.where(PromptTemplate.is_system.is_(True))
                result = await db_session.execute(template_stmt)
                template = result.scalar_one_or_none()
                if template:
                    output_language = self._get_output_language()
                    custom_prompt = (
                        template.content_zh if output_language == "zh-CN" else template.content_en
                    )
            elif use_default_template:
                # 没有指定模板时，使用数据库中的默认模板
                result = await db_session.execute(
                    select(PromptTemplate).where(
                        PromptTemplate.is_default.is_(True),
                        PromptTemplate.is_active.is_(True),
                        PromptTemplate.template_type == "system",
                    )
                )
                template = result.scalar_one_or_none()
                if template:
                    output_language = self._get_output_language()
                    custom_prompt = (
                        template.content_zh if output_language == "zh-CN" else template.content_en
                    )
                    logger.info(f"📋 使用默认提示词模板: {template.name}")

            # 获取规则集（仅允许系统规则集或发起用户本人创建的规则集）
            if rule_set_id:
                from app.models.audit_rule import AuditRuleSet

                rule_set_stmt = (
                    select(AuditRuleSet)
                    .options(selectinload(AuditRuleSet.rules))
                    .where(AuditRuleSet.id == rule_set_id)
                )
                if user_id is not None:
                    rule_set_stmt = rule_set_stmt.where(
                        AuditRuleSet.is_system.is_(True) | (AuditRuleSet.created_by == user_id)
                    )
                else:
                    rule_set_stmt = rule_set_stmt.where(AuditRuleSet.is_system.is_(True))
                result = await db_session.execute(rule_set_stmt)
                rule_set = result.scalar_one_or_none()
                if rule_set and rule_set.rules:
                    rules = [
                        {
                            "rule_code": r.rule_code,
                            "name": r.name,
                            "description": r.description,
                            "category": r.category,
                            "severity": r.severity,
                            "custom_prompt": r.custom_prompt,
                            "enabled": r.enabled,
                        }
                        for r in rule_set.rules
                        if r.enabled
                    ]

        # 如果有自定义提示词，使用自定义分析
        if rules and not custom_prompt:
            custom_prompt = self._build_system_prompt(self._get_output_language() == "zh-CN")
        if custom_prompt:
            return partial(
                self.analyze_code_with_custom_prompt, custom_prompt=custom_prompt, rules=rules
            )

        # 否则使用硬编码的默认分析（兜底）
        return self.analyze_code


# 全局服务实例
llm_service = LLMService()
