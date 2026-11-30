"""Task-scoped native function-calling loop for source review."""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable
from contextlib import aclosing
from itertools import takewhile
from time import monotonic
from typing import Literal

from pydantic import BaseModel, Field

from .context import ContextManager
from .events import EventType, RuntimeEvent, TaskEventBus
from .gateway import BudgetExhaustedError, LLMGateway, ModelRole, is_recoverable_error
from .tool_protocol import BaseAuditTool, ToolExecutionResult

RunStatus = Literal["completed", "failed", "cancelled", "budget_exhausted", "max_iterations"]


class AgentConfig(BaseModel):
    agent_id: str
    task_id: str
    role: ModelRole
    name: str
    system_prompt: str
    max_iterations: int = Field(50, ge=1)
    max_tool_concurrency: int = Field(6, ge=1)
    timeout_seconds: float = Field(1800, gt=0)
    stall_limit: int = Field(3, ge=1)
    require_terminal_tool: bool = False
    temperature: float | None = None
    max_tokens: int | None = Field(None, ge=1)


class AgentRunResult(BaseModel):
    agent_id: str
    role: ModelRole
    status: RunStatus
    final_text: str
    submitted_artifacts: list[dict]
    iterations: int
    tool_calls: int
    tokens_prompt: int
    tokens_completion: int
    tokens_cached: int
    cost_usd: float
    duration_ms: int
    error: str | None
    checkpoint: dict


class _RunState(BaseModel):
    iterations: int = 0
    tool_calls: int = 0
    submitted_artifacts: list[dict] = Field(default_factory=list)
    final_text: str = ""
    error: str | None = None
    retryable: bool = True
    pending: list[dict] = Field(default_factory=list)
    in_flight_write: str | None = None
    last_signature: str = ""
    repeats: int = 0
    text_nudges: int = 0
    wrap_up_sent: bool = False
    terminal: bool = False
    duration_ms: int = 0


def blackboard_arguments(call: dict) -> dict:
    function = call["function"]
    if function["name"] != "blackboard_ops":
        return {}
    args = function.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, RecursionError):
            return {}
    return args if isinstance(args, dict) else {}


def _preview_tool_args(raw: object) -> object:
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
            rendered = json.dumps(parsed, ensure_ascii=False)
            if len(rendered) <= 2000:
                return parsed
            return rendered[:2000] + " ... (truncated)"
        except ValueError:
            return text[:2000] + (" ... (truncated)" if len(text) > 2000 else "")
    rendered = json.dumps(raw, ensure_ascii=False, default=str)
    return raw if len(rendered) <= 2000 else rendered[:2000] + " ... (truncated)"


def _preview_tool_output(text: str | None, limit: int = 2000) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... ({len(text) - limit} chars truncated)"


class AgentRunner:
    def __init__(self, config: AgentConfig, gateway: LLMGateway, event_bus: TaskEventBus,
                 tools: Iterable[BaseAuditTool] = (), *, context: ContextManager | None = None,
                 cancel_event: asyncio.Event | None = None, phase: str = "audit",
                 on_checkpoint: Callable[[dict], Awaitable[None]] | None = None):
        if event_bus.task_id != config.task_id:
            raise ValueError("The event bus must belong to this task")
        self.config = config
        self.gateway = gateway
        self.event_bus = event_bus
        self.context = context
        self.cancel_event = cancel_event if cancel_event is not None else asyncio.Event()
        self.phase = phase
        self._on_checkpoint = on_checkpoint
        self._tools = {}
        self._pending_tools: dict[tuple[str, str], BaseAuditTool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"Duplicate tool name: {tool.name}")
            self._tools[tool.name] = tool
        self._semaphore = asyncio.Semaphore(config.max_tool_concurrency)
        self._state = _RunState()
        self._status = "running"
        self._started: float | None = None

    @property
    def checkpoint(self) -> dict:
        state = self._state.model_dump(mode="json")
        if self._started is not None:
            state["duration_ms"] += int((monotonic() - self._started) * 1000)
        return {"version": 1, "task_id": self.config.task_id, "agent_id": self.config.agent_id,
                "role": self.config.role.value, "status": self._status, "state": state,
                "context": self.context.snapshot() if self.context is not None else None,
                "budget": self.gateway.budget.snapshot(agent_id=self.config.agent_id)}

    async def _save(self):
        if self._on_checkpoint is not None:
            await self._on_checkpoint(self.checkpoint)

    async def _emit(self, kind: EventType, message: str = "", **payload):
        await self.event_bus.publish(RuntimeEvent(
            task_id=self.config.task_id, agent_id=self.config.agent_id, agent_role=self.config.role.value,
            phase=self.phase, event_type=kind, message=message, payload=payload,
        ))

    async def resume_from_checkpoint(self, checkpoint: dict, *, cancel_event: asyncio.Event | None = None,
                                     allow_cap_increase: bool = False, wrap_up: bool = False,
                                     skip_interrupted_write: bool = False,
                                     pending_tools: Iterable[BaseAuditTool] = (),
                                     ) -> AgentRunResult:
        if self._started is not None:
            raise RuntimeError("Agent is already running")
        if (checkpoint["version"] != 1 or checkpoint["task_id"] != self.config.task_id
                or checkpoint["agent_id"] != self.config.agent_id or checkpoint["role"] != self.config.role.value):
            raise ValueError("Checkpoint version or agent identity mismatch")
        self._state = _RunState.model_validate(checkpoint["state"])
        if self.context is None:
            self.context = ContextManager(self.config.system_prompt, "")
        self.context.restore(checkpoint["context"])
        self.gateway.budget.restore(checkpoint["budget"], allow_cap_increase=allow_cap_increase)
        state = self._state
        stalled = state.repeats >= self.config.stall_limit or "stalled" in (state.error or "").lower()
        truncated = "length" in (state.error or "").lower()
        state.repeats = 0
        state.last_signature = ""
        if skip_interrupted_write and state.in_flight_write and state.pending:
            call = state.pending[0]
            if call["id"] == state.in_flight_write:
                await self.context.append_tool_result(call["function"]["name"], call["id"],
                    "Interrupted write with unknown outcome. Do not replay this call. Check the blackboard before continuing.",
                    preserve=True)
                state.pending.pop(0)
                state.in_flight_write = None
        # Retired tool declarations may finish calls already journaled by an older worker.
        # Only those call IDs can use them. New model turns see the current schemas.
        self._pending_tools = {
            (call["id"], tool.name): tool for tool in pending_tools for call in state.pending
            if call["function"]["name"] == tool.name
        }
        if stalled and not state.pending:
            self.context.messages.append({"role": "user", "content":
                "Your previous attempt stalled on repeated identical tool calls. Do NOT repeat the same "
                "tool call or arguments. Inspect the validation errors carefully, change your arguments "
                f"or tool, or finish your assignment by calling {self._terminal_tool}."})
        elif truncated and not state.pending:
            self.context.messages.append({"role": "user", "content":
                "Your previous response exceeded the single-turn output token limit and was truncated. "
                f"Keep your reasoning brief and emit ONE concise tool call now (e.g. call {self._terminal_tool})."})
        elif wrap_up and not state.pending:
            state.wrap_up_sent = True
            self.context.messages.append({"role": "user", "content":
                f"Call {self._terminal_tool} now using the evidence already gathered."})
        return await self.run(cancel_event=cancel_event)

    async def run(self, initial_task_msg: str = "", *, cancel_event: asyncio.Event | None = None) -> AgentRunResult:
        if self._started is not None:
            raise RuntimeError("Agent is already running")
        if self.context is None:
            self.context = ContextManager(self.config.system_prompt, initial_task_msg)
        if self._tools:
            self._tools.setdefault("read_artifact", self.context.artifact_reader)
        event = cancel_event if cancel_event is not None else self.cancel_event
        self._started = monotonic()
        self._status = "running"
        state = self._state
        state.error = None
        state.retryable = True
        deadline = asyncio.get_running_loop().time() + self.config.timeout_seconds - state.duration_ms / 1000
        try:
            try:
                status = await self._run_until_cancelled(event, deadline)
            except BudgetExhaustedError as exc:
                status, state.error = "budget_exhausted", str(exc)
            except Exception as exc:
                status, state.error = "failed", str(exc)
                state.retryable = is_recoverable_error(exc)
            self._status = status
            try:
                async with asyncio.timeout_at(deadline):
                    await self._save()
                    await self._emit("agent_error" if state.error else "agent_complete",
                                     state.error or status, status=status)
            except TimeoutError:
                status, state.error = "failed", state.error or "Agent time limit exceeded"
            except Exception as exc:
                status, state.error = "failed", state.error or str(exc)
        except asyncio.CancelledError:
            self._status = "cancelled"
            raise
        finally:
            state.duration_ms += int((monotonic() - self._started) * 1000)
            self._started = None

        self._status = status
        usage = self.gateway.budget.usage_for(self.config.agent_id)
        return AgentRunResult(
            agent_id=self.config.agent_id, role=self.config.role, status=status, final_text=state.final_text,
            submitted_artifacts=state.submitted_artifacts, iterations=state.iterations, tool_calls=state.tool_calls,
            tokens_prompt=usage.prompt_tokens, tokens_completion=usage.completion_tokens,
            tokens_cached=usage.cached_tokens, cost_usd=usage.cost_usd, duration_ms=state.duration_ms,
            error=state.error, checkpoint=self.checkpoint,
        )

    async def _run_until_cancelled(self, event: asyncio.Event, deadline: float) -> RunStatus:
        if event.is_set():
            return "cancelled"
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError("Agent time limit exceeded")
        work = asyncio.create_task(self._drive(event))
        cancellation = asyncio.create_task(event.wait())
        try:
            done, _ = await asyncio.wait((work, cancellation), return_when=asyncio.FIRST_COMPLETED,
                                         timeout=deadline - asyncio.get_running_loop().time())
            if work in done:
                return work.result()
            if event.is_set():
                return "cancelled"
            raise TimeoutError("Agent time limit exceeded")
        finally:
            work.cancel()
            cancellation.cancel()
            await asyncio.gather(work, cancellation, return_exceptions=True)

    @property
    def _terminal_tool(self) -> str:
        return "complete_slice" if "complete_slice" in self._tools else "submit_artifact"

    def _read_only(self, call: dict) -> bool:
        name = call["function"]["name"]
        if name == "blackboard_ops":
            return blackboard_arguments(call).get("action") in ("read_digest", "get_function_summary")
        tool = self._tools.get(name)
        return name not in {
            "submit_artifact", "submit_candidate_finding", "complete_slice", "sandbox_exec", "sandbox_http",
        } and (tool is None or tool.read_only)

    def _signature(self, calls: list[dict]) -> str:
        batch = []
        for call in calls:
            fn = call["function"]
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    pass
            batch.append(json.dumps([fn["name"], args], sort_keys=True, ensure_ascii=False))
        if all(self._read_only(call) for call in calls):
            batch.sort()
        return hashlib.sha256(json.dumps(batch).encode()).hexdigest()

    async def _drive(self, cancel: asyncio.Event) -> RunStatus:
        await self._save()
        await self._emit("agent_start", self.config.name)
        state = self._state
        schemas = [self._tools[name].to_openai_schema() for name in sorted(self._tools)]
        wrap_up_turns = 3 if self.config.max_iterations >= 8 else 2
        while True:
            if cancel.is_set():
                return "cancelled"
            if state.in_flight_write is not None:
                raise RuntimeError(f"Interrupted write {state.in_flight_write} has an unconfirmed outcome")
            if state.pending:
                if state.repeats >= self.config.stall_limit and state.repeats > 1:
                    await self._skip_pending("Repeated identical calls without progress")
                    await self._emit("warning", "Repeated identical tool calls")
                    raise RuntimeError("Agent stalled on repeated tool calls")
                await self._dispatch(cancel)
                continue
            if state.terminal:
                return "completed"
            if state.iterations >= self.config.max_iterations:
                return "max_iterations"
            if (
                self.config.require_terminal_tool
                and self.config.max_iterations >= 4
                and state.iterations == self.config.max_iterations - wrap_up_turns
                and not state.wrap_up_sent
            ):
                state.wrap_up_sent = True
                self.context.messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[SYSTEM NOTICE] Only {wrap_up_turns} iterations remain for this agent. "
                            f"Finish any outstanding submissions and call {self._terminal_tool} "
                            "with your required terminal result."
                        ),
                    }
                )

            self.gateway.budget.check()
            model = self.gateway.for_role(self.config.role).config.model
            await self.context.compact(model=model, tools=schemas)
            if cancel.is_set():
                return "cancelled"
            stream_kwargs = {}
            if state.text_nudges > 0 and schemas:
                stream_kwargs["tool_choice"] = "required"
            stream = self.gateway.stream(self.config.role, self.config.agent_id, self.context.messages,
                                         tools=schemas, temperature=self.config.temperature,
                                         max_tokens=self.config.max_tokens, **stream_kwargs)
            async with aclosing(stream):
                async for chunk in stream:
                    kind = chunk["type"]
                    if kind in ("reasoning", "token"):
                        event_type = "reasoning_delta" if kind == "reasoning" else "thinking_delta"
                        await self._emit(event_type, chunk["content"], content=chunk["content"])
                    elif kind == "error":
                        message = chunk.get("user_message") or chunk.get("error") or "Model request failed"
                        if chunk.get("error_type") in {"authentication", "quota_exceeded", "configuration"} or not is_recoverable_error(chunk.get("error") or message):
                            raise ValueError(message)
                        raise RuntimeError(message)
                    elif kind == "done":
                        self._accept_turn(chunk)
                        reasoning_text = (chunk.get("reasoning_content") or "").strip()
                        output_text = (chunk.get("content") or "").strip()
                        if reasoning_text:
                            await self._emit(
                                "thinking",
                                _preview_tool_output(reasoning_text, 6000),
                                channel="reasoning",
                                content=_preview_tool_output(reasoning_text, 6000),
                            )
                        if output_text:
                            await self._emit(
                                "thinking",
                                _preview_tool_output(output_text, 6000),
                                channel="thinking",
                                content=_preview_tool_output(output_text, 6000),
                            )
            await self._save()

    def _accept_turn(self, chunk: dict) -> None:
        state = self._state
        state.iterations += 1
        if chunk.get("finish_reason") in {"length", "content_filter"}:
            self.gateway.budget.check()
            raise RuntimeError(f"Incomplete model turn ({chunk['finish_reason']})")
        calls = chunk.get("tool_calls") or []
        text = chunk.get("content") or ""
        message = {"role": "assistant", "content": text}
        if chunk.get("reasoning_content"):
            message["reasoning_content"] = chunk["reasoning_content"]
        if calls:
            ids = [call.get("id") for call in calls]
            if not all(ids) or len(set(ids)) != len(ids):
                raise ValueError("Model returned missing or duplicate tool call IDs")
            signature = self._signature(calls)
            state.repeats = state.repeats + 1 if signature == state.last_signature else 1
            state.last_signature = signature
            state.text_nudges = 0
            message["tool_calls"] = calls
            state.pending = list(calls)
        else:
            if not text.strip():
                raise RuntimeError("Model returned an empty final answer")
            if (
                self.config.require_terminal_tool
                and state.text_nudges < self.config.stall_limit
                and state.iterations < self.config.max_iterations
            ):
                state.text_nudges += 1
                state.final_text = text
                self.context.messages.append(message)
                self.context.messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Continue using tools and complete your assignment by calling "
                            f"{self._terminal_tool} with the required structured payload."
                        ),
                    }
                )
                return
            state.terminal = True
        state.final_text = text
        self.context.messages.append(message)

    async def _execute(self, call: dict) -> tuple[ToolExecutionResult, int]:
        fn = call["function"]
        tool = self._tools.get(fn["name"]) or self._pending_tools.pop((call["id"], fn["name"]), None)
        started = monotonic()
        if tool is None:
            return (
                ToolExecutionResult.failure("unknown_tool", "Choose a declared tool.", tool=fn["name"]),
                0,
            )
        async with self._semaphore:
            result = await tool.run(fn.get("arguments", "{}"))
        return result, round((monotonic() - started) * 1000)

    async def _dispatch(self, cancel: asyncio.Event) -> None:
        state = self._state
        await self._emit("tool_batch_start", count=len(state.pending))
        while state.pending and not cancel.is_set():
            if state.terminal:
                await self._skip_pending("Terminal result already submitted")
                return
            reads = list(takewhile(self._read_only, state.pending))
            group = reads or state.pending[:1]
            for call in group:
                fn = call["function"]
                await self._emit(
                    "tool_call",
                    fn["name"],
                    call_id=call["id"],
                    tool_name=fn["name"],
                    arguments=_preview_tool_args(fn.get("arguments")),
                )
            if cancel.is_set():
                return
            if not reads:
                # Persist intent before a side effect. An ambiguous interrupted write must not be retried.
                state.in_flight_write = group[0]["id"]
                await self._save()
                if cancel.is_set():
                    state.in_flight_write = None
                    return
            results = await asyncio.gather(*(self._execute(call) for call in group))
            for call, (result, duration_ms) in zip(group, results):
                await self._record(call, result, duration_ms=duration_ms)

    async def _record(self, call: dict, result: ToolExecutionResult, *, duration_ms: int = 0) -> None:
        state = self._state
        name = call["function"]["name"]
        if state.in_flight_write and result.outcome_unknown:
            raise RuntimeError(f"Unconfirmed outcome for {name} ({call['id']}): {result.content}")
        artifact = result.artifact if not result.is_error else None
        note = result.note if not result.is_error else None
        content = result.content
        if artifact is not None or note is not None:
            content = json.dumps({"result": content, "artifact": artifact, "note": note}, ensure_ascii=False)
        if state.repeats >= 2 and len(state.pending) == 1 and not result.terminal:
            content = (
                f"{content}\n\n[SYSTEM WARNING: Identical tool call repeated ({state.repeats}/"
                f"{self.config.stall_limit}). Repeating the same arguments again will abort this agent. "
                f"Change your arguments, fix any validation error above, or call {self._terminal_tool}.]"
            )
        await self.context.append_tool_result(name, call["id"], content,
                                              preserve=not self._read_only(call) or artifact is not None or note is not None)
        state.tool_calls += 1
        state.pending.pop(0)
        state.in_flight_write = None
        if artifact is not None:
            state.submitted_artifacts.append(artifact)
        if result.terminal and not result.is_error:
            state.terminal = True
            state.final_text = result.content
        await self._save()
        await self._emit(
            "tool_result",
            name,
            call_id=call["id"],
            tool_name=name,
            is_error=result.is_error,
            duration_ms=duration_ms,
            output=_preview_tool_output(result.content, 2000),
        )
        if artifact is not None:
            extra = {
                k: artifact.get(k)
                for k in (
                    "artifact_type",
                    "finding_id",
                    "title",
                    "severity",
                    "cwe_id",
                    "file_path",
                    "line_start",
                    "verdict",
                    "verification_tier",
                    "verification_status",
                    "reasoning",
                )
                if artifact.get(k) is not None
            }
            await self._emit("artifact_submitted", name, artifact=artifact, **extra)
        if note is not None:
            await self._emit("note_recorded", name, note=note)

    async def _skip_pending(self, reason: str) -> None:
        while self._state.pending:
            call = self._state.pending[0]
            await self.context.append_tool_result(call["function"]["name"], call["id"], reason)
            self._state.pending.pop(0)
