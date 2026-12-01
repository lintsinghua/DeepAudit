"""Task-local model routing and accounting. Reservations are atomic on the task's event loop."""

import asyncio
import re
from contextlib import aclosing
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field

from app.services.llm import LLMService
from app.services.llm.tokenizer import TokenEstimator
from app.services.llm.types import FatalLLMError, llm_error_status


class ModelRole(str, Enum):
    ORCHESTRATOR = "orchestrator"
    ARCHITECT = "architect"
    HUNTER = "hunter"
    CRITIC = "critic"
    VERIFIER = "verifier"


class BudgetExhaustedError(RuntimeError):
    pass


def is_recoverable_error(error: BaseException | str) -> bool:
    if isinstance(error, BaseExceptionGroup):
        return all(is_recoverable_error(e) for e in error.exceptions)
    if isinstance(error, (asyncio.CancelledError, BudgetExhaustedError, ValueError, FileNotFoundError, PermissionError)):
        return False
    return llm_error_status(error) not in (401, 402, 403) and not re.search(
        r"\b(401|402|403|unauthorized|forbidden|authentication)\b|permission denied|invalid api key|"
        r"api key (?:无效|未)|认证失败|无访问权限|配额已用尽|预算已耗尽|"
        r"token budget|项目 ZIP 文件不存在|无效的(?:仓库|分支)|仓库不存在|关联项目不存在",
        str(error), re.IGNORECASE,
    )


class TokenTotals(BaseModel):
    prompt_tokens: int = Field(0, ge=0)
    cached_tokens: int = Field(0, ge=0)
    completion_tokens: int = Field(0, ge=0)
    reasoning_tokens: int = Field(0, ge=0)
    total_tokens: int = Field(0, ge=0)
    cost_usd: float = Field(0.0, ge=0)

    def add(self, usage: "TokenTotals") -> None:
        self.prompt_tokens += usage.prompt_tokens
        self.cached_tokens += usage.cached_tokens
        self.completion_tokens += usage.completion_tokens
        self.reasoning_tokens += usage.reasoning_tokens
        self.total_tokens += max(usage.total_tokens, usage.prompt_tokens + usage.completion_tokens)
        self.cost_usd += usage.cost_usd


class _ModelCall(BaseModel):
    agent_id: str
    usage: TokenTotals
    settled: bool = False


class TokenBudget:
    """Reserve before dispatch. Cached and reasoning tokens are subsets of billed tokens."""

    def __init__(self, hard_token_cap: int | None = None):
        if hard_token_cap is not None and hard_token_cap < 0:
            raise ValueError("hard_token_cap must be nonnegative")
        self.hard_token_cap = hard_token_cap
        self._calls: dict[str, _ModelCall] = {}

    @property
    def usage(self) -> TokenTotals:
        return self.usage_for()

    def usage_for(self, agent_id: str | None = None) -> TokenTotals:
        total = TokenTotals()
        for call in self._calls.values():
            if call.settled and (agent_id is None or call.agent_id == agent_id):
                total.add(call.usage)
        return total

    def _remaining(self) -> int | None:
        if self.hard_token_cap is None:
            return None
        return self.hard_token_cap - sum(call.usage.total_tokens for call in self._calls.values())

    def check(self) -> None:
        remaining = self._remaining()
        if remaining is not None and remaining <= 0:
            raise BudgetExhaustedError("Task token budget exhausted")

    def reserve(self, agent_id: str, prompt: int, output_limit: int) -> tuple[str, int]:
        remaining = self._remaining()
        if remaining is not None:
            output_limit = min(output_limit, remaining - prompt)
        if output_limit < 1:
            raise BudgetExhaustedError("Task token budget cannot fit the prompt and a completion")
        call_id = uuid4().hex
        self._calls[call_id] = _ModelCall(agent_id=agent_id, usage=TokenTotals(
            prompt_tokens=prompt, completion_tokens=output_limit, total_tokens=prompt + output_limit,
        ))
        return call_id, output_limit

    def settle(self, call_id: str, usage: TokenTotals) -> None:
        usage.total_tokens = max(usage.total_tokens, usage.prompt_tokens + usage.completion_tokens)
        self._calls[call_id].usage = usage
        self._calls[call_id].settled = True

    def snapshot(self, agent_id: str | None = None) -> dict:
        return {"hard_token_cap": self.hard_token_cap,
                "calls": {key: call.model_dump() for key, call in self._calls.items()
                          if agent_id is None or call.agent_id == agent_id}}

    def restore(self, snapshot: dict, *, allow_cap_increase: bool = False) -> None:
        # An overlapping checkpoint may contain a sibling's in-flight reservation.
        # Keep that capacity reserved until a settled record for the same call arrives.
        cap = snapshot["hard_token_cap"]
        if cap is not None and not allow_cap_increase:
            self.hard_token_cap = cap if self.hard_token_cap is None else min(cap, self.hard_token_cap)
        for key, raw in snapshot["calls"].items():
            if key not in self._calls or not self._calls[key].settled:
                self._calls[key] = _ModelCall.model_validate(raw)


class LLMGateway:
    def __init__(self, service: LLMService, budget: TokenBudget | None = None,
                 role_overrides: dict[ModelRole, LLMService] | None = None):
        self.service = service
        self.budget = budget if budget is not None else TokenBudget()
        self._overrides = dict(role_overrides or {})
        self.fatal_error: FatalLLMError | None = None

    def for_role(self, role: ModelRole) -> LLMService:
        return self._overrides.get(role, self.service)

    async def stream(self, role: ModelRole, agent_id: str, messages: list[dict], *,
                     tools: list[dict] | None = None, tool_choice: str | dict | None = None,
                     temperature: float | None = None, max_tokens: int | None = None):
        if self.fatal_error is not None:
            raise self.fatal_error
        service = self.for_role(role)
        config = service.config
        prompt = TokenEstimator.estimate_messages_tokens(messages, config.model, tools)
        requested_limit = config.output_token_limit(max_tokens)
        call_id, limit = self.budget.reserve(agent_id, prompt, requested_limit)
        settled = False
        # A cancelled or broken connection can still have been billed by the provider.
        unmetered_output = limit if self.budget.hard_token_cap is not None else 0
        usage = TokenTotals(prompt_tokens=prompt, completion_tokens=unmetered_output)
        try:
            extra = {"tool_choice": tool_choice} if tool_choice is not None else {}
            stream = service.chat_completion_stream(messages, tools=tools or None,
                                                    temperature=temperature, max_tokens=limit, **extra)
            async with aclosing(stream):
                async for chunk in stream:
                    if chunk["type"] in ("done", "error"):
                        raw = chunk.get("usage")
                        if raw and any(raw.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")):
                            usage = TokenTotals.model_validate({k: v for k, v in raw.items() if v is not None})
                        elif chunk["type"] == "done":
                            message = {"content": chunk.get("content", ""), "tool_calls": chunk.get("tool_calls"),
                                       "reasoning_content": chunk.get("reasoning_content")}
                            completion = TokenEstimator.estimate_messages_tokens([message], config.model)
                            usage = TokenTotals(prompt_tokens=prompt, completion_tokens=completion)
                        self.budget.settle(call_id, usage)
                        settled = True
                        if chunk["type"] == "error":
                            # Older adapters supplied a category without the HTTP status.
                            status = chunk.get("status_code")
                            if status is None or status == 429:
                                status = {"authentication": 401, "quota_exceeded": 402, "permission_denied": 403}.get(
                                    chunk.get("error_type"), status)
                            fatal = FatalLLMError.from_provider(
                                chunk.get("user_message") or chunk.get("error") or "", config,
                                status_code=status, api_response=chunk.get("api_response") or chunk.get("error"),
                            )
                            if fatal is not None:
                                # Stop new reservations even while this stream is closing.
                                self.fatal_error = self.fatal_error or fatal
                                raise self.fatal_error
                        if (self.budget.hard_token_cap is not None and
                                self.budget.usage.total_tokens > self.budget.hard_token_cap):
                            raise BudgetExhaustedError("Provider usage exceeded the task token budget")
                        if chunk["type"] == "done" and chunk.get("finish_reason") == "length" and limit < requested_limit:
                            raise BudgetExhaustedError("Task token budget cannot fit a full completion")
                        yield chunk
                        return
                    yield chunk
                raise RuntimeError("Model stream ended without a terminal event")
        except Exception as exc:
            fatal = self.fatal_error or FatalLLMError.from_provider(exc, config)
            if fatal is None:
                raise
            self.fatal_error = fatal
            raise fatal from None
        finally:
            if not settled:
                self.budget.settle(call_id, usage)
