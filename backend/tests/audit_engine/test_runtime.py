import asyncio
import json
from copy import deepcopy
from time import monotonic
from typing import Literal
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.services.audit_engine.runtime import (
    AgentConfig, AgentRunner, BaseAuditTool, BudgetExhaustedError, ContextManager, LLMGateway,
    ModelRole, RuntimeEvent, TaskEventBus, TokenBudget, ToolExecutionResult,
)
from app.services.llm.types import LLMConfig, LLMProvider


class Args(BaseModel):
    value: int = Field(ge=0)


class Tool(BaseAuditTool[Args]):
    args_model = Args
    description = "Test operation"

    def __init__(self, name, execute, *, read_only=True):
        self.name = name
        self.execute = execute
        self.read_only = read_only

    async def execute(self, args):
        raise AssertionError("Test must supply an operation")


def call(id, name="lookup", arguments=None):
    return {"id": id, "type": "function", "function": {
        "name": name, "arguments": arguments if arguments is not None else '{"value":1}',
    }}


def turn(*calls, text="", usage=None):
    return {"type": "done", "content": text, "tool_calls": list(calls),
            "usage": usage if usage is not None else {"prompt_tokens": 12, "completion_tokens": 3,
                                                       "cached_tokens": 6, "reasoning_tokens": 1, "cost_usd": 0.01},
            "finish_reason": "tool_calls" if calls else "stop"}


class ScriptedService:
    def __init__(self, *turns):
        self.config = LLMConfig(LLMProvider.OPENAI, "local-test", "gpt-4", max_tokens=128)
        self.turns = iter(turns)
        self.requests = []

    async def chat_completion_stream(self, messages, **options):
        self.requests.append((deepcopy(messages), options))
        reply = next(self.turns)
        if callable(reply):
            reply = reply(messages)
        for event in reply if isinstance(reply, list) else [reply]:
            yield event


def config(**options):
    return AgentConfig(**{"task_id": "t", "agent_id": "a", "role": "architect", "name": "Reviewer",
                          "system_prompt": "Review source.", **options})


def assert_paired(history):
    expected = []
    for message in history:
        if message["role"] == "tool":
            assert message["tool_call_id"] == expected.pop(0)
        else:
            assert not expected
            expected = [c["id"] for c in message.get("tool_calls", [])]
    assert not expected


@pytest.mark.parametrize(("limit", "remaining"), [(3, None), (4, 2), (7, 2), (8, 3)])
async def test_terminal_submission_notice_leaves_the_expected_turns(limit, remaining):
    assert config().max_iterations == 50 and config().timeout_seconds == 1800
    service = ScriptedService(*(turn(call(str(i), arguments=json.dumps({"value": i}))) for i in range(limit)))
    lookup = Tool("lookup", AsyncMock(return_value=ToolExecutionResult(content="source")))
    runner = AgentRunner(config(max_iterations=limit, require_terminal_tool=True),
                         LLMGateway(service), TaskEventBus("t"), [lookup])
    assert (await runner.run("Review source")).status == "max_iterations"
    notices = [(i, messages[-1]["content"]) for i, (messages, _) in enumerate(service.requests)
               if messages[-1]["content"].startswith("[SYSTEM NOTICE]")]
    if remaining is None:
        assert not notices
    else:
        (i, notice), = notices
        assert i == limit - remaining and f"Only {remaining} iterations remain" in notice


async def test_parallel_reads_bound_wall_time_and_preserve_write_order():
    log, intervals = [], []
    active = peak = 0

    async def read(args):
        nonlocal active, peak
        start = monotonic()
        active += 1
        peak = max(active, peak)
        log.append(("start", args.value))
        try:
            await asyncio.sleep(0.10)
        finally:
            active -= 1
            intervals.append((start, monotonic()))
            log.append(("end", args.value))
        return ToolExecutionResult(content=str(args.value))

    async def write(args):
        assert active == 0
        log.append(("write", args.value))
        return ToolExecutionResult(content="recorded", note={"value": args.value})

    reads = [call(str(i), arguments=json.dumps({"value": i})) for i in range(4)]
    service = ScriptedService(
        [{"type": "reasoning", "content": "inspect"}, {"type": "token", "content": "looking"},
         turn(*reads, call("n", "note"), call("last", arguments='{"value":8}'))],
        turn(text="Reviewed"),
    )
    events = []
    async def sink(event):
        events.append(event)

    runner = AgentRunner(config(max_tool_concurrency=2), LLMGateway(service), TaskEventBus("t", sink=sink),
                         [Tool("lookup", read), Tool("note", write, read_only=False)])
    result = await runner.run("Review module")
    assert result.status == "completed" and result.final_text == "Reviewed" and result.tool_calls == 6
    assert peak == 2 and log.index(("write", 1)) == 8 and log[-2:] == [("start", 8), ("end", 8)]
    wall = intervals[3][1] - intervals[0][0]
    sequential = sum(end - start for start, end in intervals[:4])
    assert wall < sequential * 0.8
    assert_paired(service.requests[1][0])
    assert {"reasoning_delta", "thinking_delta", "tool_call", "tool_result", "note_recorded",
            "agent_start", "agent_complete"} <= {e.event_type for e in events}
    assert (result.tokens_prompt, result.tokens_cached, result.tokens_completion, result.cost_usd) == (24, 12, 6, 0.02)


async def test_runner_emits_final_thoughts_and_paired_tool_previews():
    async def lookup(args):
        await asyncio.sleep(0.01)
        return ToolExecutionResult(content=f"value={args.value}")

    service = ScriptedService([
        {"type": "reasoning", "content": "Read"},
        {"type": "token", "content": "Checking"},
        {**turn(call("read-1"), text="Checking the value."), "reasoning_content": "Read the value."},
    ], turn(text="Checked."))
    sink = AsyncMock()
    runner = AgentRunner(config(), LLMGateway(service), TaskEventBus("t", sink=sink), [Tool("lookup", lookup)])
    result = await runner.run("Read the value")
    assert result.status == "completed"
    events = [invocation.args[0] for invocation in sink.await_args_list]
    thoughts = [event for event in events if event.event_type == "thinking"]
    assert [(event.payload["channel"], event.message, event.payload["content"]) for event in thoughts] == [
        ("reasoning", "Read the value.", "Read the value."),
        ("thinking", "Checking the value.", "Checking the value."),
        ("thinking", "Checked.", "Checked."),
    ]
    started, = [event for event in events if event.event_type == "tool_call"]
    finished, = [event for event in events if event.event_type == "tool_result"]
    assert thoughts[1].sequence < started.sequence < finished.sequence < thoughts[2].sequence
    assert started.payload["call_id"] == finished.payload["call_id"] == "read-1"
    assert started.payload["tool_name"] == finished.payload["tool_name"] == "lookup"
    assert started.payload["arguments"] == {"value": 1}
    assert finished.payload["output"] == "value=1" and finished.payload["is_error"] is False
    assert isinstance(finished.payload["duration_ms"], int) and finished.payload["duration_ms"] > 0


@pytest.mark.parametrize("bad_args", ['{"value":-1}', '{"value":', '["not an object"]'])
async def test_invalid_arguments_can_be_corrected_on_the_next_turn(bad_args):
    execute = AsyncMock(return_value=ToolExecutionResult(content="ok"))
    def correct(messages):
        error = json.loads(messages[-1]["content"])
        assert error["error"] == "invalid_arguments" and error["issues"] and error["tool"] == "lookup"
        return turn(call("correct"))

    service = ScriptedService(turn(call("bad", arguments=bad_args)), correct, turn(text="done"))
    result = await AgentRunner(config(), LLMGateway(service), TaskEventBus("t"),
                               [Tool("lookup", execute)]).run("task")
    assert result.status == "completed" and result.iterations == 3
    execute.assert_awaited_once_with(Args(value=1))
    assert_paired(result.checkpoint["context"]["messages"])


async def test_tool_schema_preserves_user_title_field_and_nested_refs():
    class Nested(BaseModel):
        title: str

    class Input(BaseModel):
        detail: Nested

    tool = Tool("lookup", AsyncMock())
    tool.args_model = Input
    schema = tool.to_openai_schema()["function"]["parameters"]
    assert "title" not in schema and schema["properties"]["detail"]["$ref"] == "#/$defs/Nested"
    assert schema["$defs"]["Nested"]["properties"]["title"] == {"type": "string"}


@pytest.mark.parametrize("output", ["x" * 6001, "a\r\n" * 121], ids=["char-limit", "line-limit"])
async def test_large_output_spill_and_readback(output):
    store = {}
    async def spill(name, id, content):
        assert (name, id) == ("lookup", "first")
        store["stored"] = content
        return "stored"

    async def read(id, offset, limit):
        return store[id][offset:offset + limit]

    context = ContextManager("sys", "task", spill_artifact=spill, read_artifact=read)
    service = ScriptedService(turn(call("first")),
                              turn(call("page", "read_artifact", '{"artifact_id":"stored","offset":4,"limit":6}')),
                              turn(text="done"))
    result = await AgentRunner(config(), LLMGateway(service), TaskEventBus("t"),
                               [Tool("lookup", AsyncMock(return_value=ToolExecutionResult(content=output)))],
                               context=context).run()
    assert result.status == "completed" and store == {"stored": output}
    preview = service.requests[1][0][-1]["content"]
    assert output not in preview and str(len(output)) in preview and 'read_artifact(artifact_id="stored")' in preview
    assert "1 lines" in preview or "121 lines" in preview
    assert service.requests[2][0][-1]["content"] == output[4:10]
    assert not result.checkpoint["context"]["artifacts"]


async def test_compaction_preserves_prefix_recent_turn_pairs_evidence_and_handles():
    context = ContextManager("system", "initial", max_context_tokens=100, recent_turns=1)
    original = "one line of output\n" * 120 + "src/pkg/view.py:19 def evaluate\nartifact_id: proof42"
    context.messages.append({"role": "assistant", "content": None,
                             "tool_calls": [call("old"), call("note", "record_note")]})
    await context.append_tool_result("lookup", "old", original)
    finding = "finding and mitigation\n" * 60
    await context.append_tool_result("record_note", "note", finding)
    context.messages.append({"role": "assistant", "content": None, "tool_calls": [call("recent")]})
    await context.append_tool_result("lookup", "recent", "recent details\n" * 70)
    before = deepcopy(context.messages)
    await context.compact()
    assert context.messages[:3] == before[:3] and context.messages[4:] == before[4:]
    summary = context.messages[3]["content"]
    assert len(summary) < len(original) / 2 and "\n" not in summary
    assert all(ref in summary for ref in ("src/pkg/view.py:19", "evaluate", "proof42", "read_artifact"))
    assert await context.read_artifact("old", 0, len(original)) == original
    assert_paired(context.messages)


async def test_stall_breaker_ignores_ids_whitespace_and_read_order():
    calls = [call("a"), call("b", arguments='{"value": 2}')]
    service = ScriptedService(turn(*calls), turn(call("c", arguments='{ "value" : 2 }'), call("d")),
                              turn(call("new"), call("again", arguments='{"value":2}')))
    execute = AsyncMock(return_value=ToolExecutionResult(content="same"))
    result = await AgentRunner(config(stall_limit=3), LLMGateway(service), TaskEventBus("t"),
                               [Tool("lookup", execute)]).run("task")
    assert result.status == "failed" and "stalled" in result.error and result.iterations == 3
    assert execute.await_count == 4 and len(service.requests) == 3
    assert_paired(result.checkpoint["context"]["messages"])


async def test_cancel_preflight_and_inflight_stream():
    event = asyncio.Event()
    event.set()
    service = ScriptedService()
    result = await AgentRunner(config(), LLMGateway(service), TaskEventBus("t")).run("task", cancel_event=event)
    assert result.status == "cancelled" and not service.requests

    event.clear()
    started, closed = asyncio.Event(), asyncio.Event()
    async def blocked(*args, **kwargs):
        started.set()
        try:
            await asyncio.Future()
            yield
        finally:
            closed.set()

    service.chat_completion_stream = blocked
    runner = AgentRunner(config(), LLMGateway(service), TaskEventBus("t"), cancel_event=event)
    task = asyncio.create_task(runner.run("task"))
    await asyncio.wait_for(started.wait(), 2)
    event.set()
    result = await asyncio.wait_for(task, 1)
    assert result.status == "cancelled" and closed.is_set() and result.iterations == 0


async def test_budget_reserves_before_dispatch_and_counts_subsets_once():
    budget = TokenBudget(hard_token_cap=300)
    service = ScriptedService(turn(call("c"), usage={"prompt_tokens": 260, "completion_tokens": 40,
                                                    "cached_tokens": 200, "reasoning_tokens": 25, "cost_usd": 0.1}))
    gateway = LLMGateway(ScriptedService(), budget, role_overrides={ModelRole.ARCHITECT: service})
    execute = AsyncMock(return_value=ToolExecutionResult(content="source"))
    result = await AgentRunner(config(max_tokens=400), gateway, TaskEventBus("t"), [Tool("lookup", execute)]).run("task")
    assert len(service.requests) == 1 and 0 < service.requests[0][1]["max_tokens"] < 300
    assert result.status == "budget_exhausted" and budget.usage.total_tokens == 300
    assert (budget.usage.cached_tokens, budget.usage.reasoning_tokens, budget.usage.cost_usd) == (200, 25, 0.1)
    second = await AgentRunner(config(agent_id="b"), gateway, TaskEventBus("t")).run("task")
    assert second.status == "budget_exhausted" and second.tokens_prompt == 0
    assert len(service.requests) == 1


async def test_sibling_cannot_spend_inflight_reservation():
    budget = TokenBudget(100)
    gateway = LLMGateway(ScriptedService(), budget)
    entered, finish = asyncio.Event(), asyncio.Event()
    async def blocked(*args, **kwargs):
        entered.set()
        await finish.wait()
        yield turn(text="ok")
    gateway.service.chat_completion_stream = blocked
    messages = [{"role": "user", "content": "hello"}]
    async def run(id):
        return [e async for e in gateway.stream(ModelRole.CRITIC, id, messages)]
    a = asyncio.create_task(run("first"))
    await asyncio.wait_for(entered.wait(), 2)
    with pytest.raises(BudgetExhaustedError):
        await run("second")
    recovered = TokenBudget()
    recovered.restore(budget.snapshot())
    with pytest.raises(BudgetExhaustedError):
        recovered.check()
    finish.set()
    await a
    assert budget.usage.total_tokens == 15
    recovered.restore(budget.snapshot())
    recovered.check()
    assert recovered.usage.total_tokens == 15
    assert (await run("second"))[-1]["content"] == "ok"
    assert budget.usage.total_tokens == 30


async def test_checkpoint_resume_pending_write_and_terminal_submission():
    cancel = asyncio.Event()
    saved = []
    async def save(checkpoint):
        saved.append(json.loads(json.dumps(checkpoint)))
        if checkpoint["state"]["tool_calls"] == 1:
            cancel.set()

    note = Tool("note", AsyncMock(return_value=ToolExecutionResult(content="note saved", note="checked")), read_only=False)
    submit = Tool("submit_artifact", AsyncMock(return_value=ToolExecutionResult(
        content="report saved", artifact={"id": "report"}, terminal=True)), read_only=False)
    late = Tool("after", AsyncMock())
    service = ScriptedService(turn(call("n", "note"), call("a", "submit_artifact"), call("late", "after")))
    first = AgentRunner(config(), LLMGateway(service, TokenBudget(2000)), TaskEventBus("t"), [note, submit, late],
                        on_checkpoint=save)
    result = await first.run("task", cancel_event=cancel)
    assert result.status == "cancelled" and result.tool_calls == 1
    assert [c["id"] for c in saved[-1]["state"]["pending"]] == ["a", "late"]
    assert any(cp["state"]["in_flight_write"] == "n" for cp in saved)
    resume_service = ScriptedService()
    new = AgentRunner(config(), LLMGateway(resume_service), TaskEventBus("t"), [note, submit, late])
    done = await new.resume_from_checkpoint(saved[-1])
    assert done.status == "completed" and done.final_text == "report saved"
    assert done.submitted_artifacts == [{"id": "report"}] and done.tool_calls == 2
    assert done.tokens_prompt == 12 and new.gateway.budget.hard_token_cap == 2000
    assert_paired(done.checkpoint["context"]["messages"])
    again = await new.resume_from_checkpoint(json.loads(done.model_dump_json())["checkpoint"])
    assert again.tokens_prompt == 12 and again.submitted_artifacts == done.submitted_artifacts
    note.execute.assert_awaited_once()
    submit.execute.assert_awaited_once()
    late.execute.assert_not_awaited()
    assert not resume_service.requests


@pytest.mark.parametrize("new_cap", [20_000, None])
async def test_resume_uses_configured_cap_and_preserves_billed_turns(new_cap):
    original = TokenBudget(2_000)
    saved = []
    async def checkpoint(value):
        saved.append(value)
    runner = AgentRunner(config(), LLMGateway(ScriptedService(turn(text="done")), original),
                         TaskEventBus("t"), on_checkpoint=checkpoint)
    assert (await runner.run("review")).status == "completed"
    budget = TokenBudget(new_cap)
    budget.restore(saved[-1]["budget"], allow_cap_increase=True)
    assert budget.hard_token_cap == new_cap and budget.usage == original.usage
    resumed = AgentRunner(config(), LLMGateway(ScriptedService(), budget), TaskEventBus("t"))
    result = await resumed.resume_from_checkpoint(saved[-1], allow_cap_increase=True)
    assert result.status == "completed" and budget.usage == original.usage
    assert budget.hard_token_cap == new_cap and result.iterations == 1
    strict = TokenBudget(new_cap)
    strict.restore(saved[-1]["budget"])
    assert strict.hard_token_cap == 2_000


async def test_interrupted_write_is_never_replayed():
    event = asyncio.Event()
    async def interrupted(args):
        event.set()
        await asyncio.Future()
    tool = Tool("note", AsyncMock(side_effect=interrupted), read_only=False)
    gateway = LLMGateway(ScriptedService(turn(call("write", "note"))))
    run = AgentRunner(config(), gateway, TaskEventBus("t"), [tool])
    result = await run.run("task", cancel_event=event)
    assert result.status == "cancelled" and result.checkpoint["state"]["in_flight_write"] == "write"
    recovered = await run.resume_from_checkpoint(result.checkpoint)
    assert recovered.status == "failed" and "unconfirmed" in recovered.error
    tool.execute.assert_awaited_once()


async def test_stalled_hunter_resume_resets_repeats_and_names_the_terminal_tool():
    lookup = Tool("lookup", AsyncMock(return_value=ToolExecutionResult(content="read")))
    finish = Tool("complete_slice", AsyncMock(return_value=ToolExecutionResult(content="reviewed", terminal=True)))
    service = ScriptedService(*(turn(call(str(i))) for i in range(3)), turn(call("done", "complete_slice")))
    saved = []
    async def checkpoint(value):
        saved.append(value)
    runner = AgentRunner(config(role="hunter", require_terminal_tool=True), LLMGateway(service),
                         TaskEventBus("t"), [lookup, finish], on_checkpoint=checkpoint)
    stalled = await runner.run("review")
    assert stalled.status == "failed" and stalled.checkpoint["state"]["repeats"] == 3
    saved.clear()
    done = await runner.resume_from_checkpoint(stalled.checkpoint)
    assert saved[0]["state"]["repeats"] == 0 and saved[0]["state"]["last_signature"] == ""
    prompt = service.requests[-1][0][-1]
    assert prompt["role"] == "user" and "stalled" in prompt["content"] and "complete_slice" in prompt["content"]
    assert done.status == "completed" and finish.execute.await_count == 1


async def test_scoped_runner_ledger_merges_settled_call_ids_in_either_order():
    from app.services.audit_engine.agents.budget import AuditTokenBudget
    from app.services.audit_engine.runtime.gateway import TokenTotals

    budget = AuditTokenBudget(2000)
    a, _ = budget.reserve("a", 10, 20)
    b, _ = budget.reserve("b", 10, 20)
    root = budget.snapshot()
    budget.settle(a, TokenTotals(prompt_tokens=10, completion_tokens=3, cost_usd=0.05))
    budget.settle(b, TokenTotals(prompt_tokens=10, completion_tokens=2, cost_usd=0.02))
    runner = AgentRunner(config(), LLMGateway(ScriptedService(), budget), TaskEventBus("t"))
    scoped = runner.checkpoint["budget"]
    assert set(scoped["calls"]) == {a} and set(budget.snapshot()["calls"]) == {a, b}
    for ledgers in ((root, scoped), (scoped, root)):
        restored = AuditTokenBudget(2000)
        for ledger in (*ledgers, budget.snapshot("b"), scoped):
            restored.restore(ledger)
        assert restored.usage == budget.usage and restored.usage.total_tokens == 25
        assert restored.usage_for("a").cost_usd == 0.05


async def test_deadline_also_cancels_a_blocked_event_sink():
    closed = asyncio.Event()

    async def sink(event):
        if event.event_type == "agent_start":
            try:
                await asyncio.Future()
            finally:
                closed.set()

    service = ScriptedService()
    runner = AgentRunner(config(timeout_seconds=0.03), LLMGateway(service), TaskEventBus("t", sink=sink))
    result = await asyncio.wait_for(runner.run("task"), timeout=1)
    assert result.status == "failed" and "time limit" in result.error
    assert closed.is_set() and not service.requests


async def test_write_timeout_preserves_unconfirmed_intent():
    async def write(args):
        await asyncio.Future()

    tool = Tool("note", AsyncMock(side_effect=write), read_only=False)
    tool.timeout_seconds = 0.01
    gateway = LLMGateway(ScriptedService(turn(call("w", "note"))))
    runner = AgentRunner(config(), gateway, TaskEventBus("t"), [tool])
    result = await runner.run("task")
    assert result.status == "failed" and "time limit" in result.error
    assert result.checkpoint["state"]["in_flight_write"] == "w"
    resumed = await runner.resume_from_checkpoint(result.checkpoint)
    assert resumed.status == "failed" and "unconfirmed" in resumed.error
    tool.execute.assert_awaited_once()


async def test_resume_after_iteration_limit():
    service = ScriptedService(turn(call("x")), turn(text="final"))
    tool = Tool("lookup", AsyncMock(return_value=ToolExecutionResult(content="reply")))
    original = AgentRunner(config(max_iterations=1), LLMGateway(service), TaskEventBus("t"), [tool])
    first = await original.run("task")
    assert first.status == "max_iterations" and first.iterations == 1
    new = AgentRunner(config(max_iterations=2), LLMGateway(service), TaskEventBus("t"), [tool])
    done = await new.resume_from_checkpoint(json.loads(json.dumps(first.checkpoint)))
    assert done.status == "completed" and done.iterations == 2 and done.tokens_prompt == 24
    tool.execute.assert_awaited_once()
    assert_paired(service.requests[1][0])


async def test_task_bus_order_bounded_subscriptions_and_isolation():
    delivered = []
    async def sink(e):
        await asyncio.sleep(0)
        delivered.append(e.sequence)
    bus = TaskEventBus("t", max_queue_size=2, sink=sink)
    other = TaskEventBus("other")
    queue, isolated = bus.subscribe(), other.subscribe()
    event = RuntimeEvent(task_id="t", agent_id="a", agent_role="critic", phase="review", event_type="progress")
    await asyncio.gather(*(bus.publish(event) for _ in range(4)))
    assert delivered == [1, 2, 3, 4]
    assert [queue.get_nowait().sequence for _ in range(2)] == [3, 4]
    with pytest.raises(ValueError, match="different task"):
        await other.publish(event)
    assert isolated.empty()
    bus.unsubscribe(queue)
    await bus.publish(event)
    assert queue.empty()


async def test_sandbox_verification_tool_calls_are_serialized():
    class Check(BaseModel):
        model_config = ConfigDict(extra="forbid")
        check_id: Literal["format", "types"]

    check = Tool("sandbox_exec", AsyncMock(return_value=ToolExecutionResult(content="checked")), read_only=False)
    check.args_model = Check
    service = ScriptedService(turn(call("ok", "sandbox_exec", '{"check_id":"types"}'),
                                   call("bad", "sandbox_exec", '{"check_id":"other"}')), turn(text="done"))
    run = AgentRunner(config(), LLMGateway(service), TaskEventBus("t"), [check])
    result = await run.run("task")
    assert result.status == "completed" and result.tool_calls == 2
    assert json.loads(service.requests[-1][0][-1]["content"])["error"] == "invalid_arguments"
    check.execute.assert_awaited_once_with(Check(check_id="types"))


async def test_require_terminal_tool_nudges_intermediate_text_turns():
    submit = Tool(
        "submit_artifact",
        AsyncMock(return_value=ToolExecutionResult(content="submitted", artifact={"ok": True}, terminal=True)),
        read_only=False,
    )
    service = ScriptedService(
        turn(text="Let me verify one more line before submitting."),
        turn(call("sub", "submit_artifact", '{"value":1}')),
    )
    run = AgentRunner(
        config(require_terminal_tool=True), LLMGateway(service), TaskEventBus("t"), [submit]
    )
    result = await run.run("task")
    assert result.status == "completed"
    assert result.iterations == 2
    assert result.submitted_artifacts == [{"ok": True}]
    submit.execute.assert_awaited_once()


async def test_tool_repairs_malformed_json_and_warns_on_second_repeat():
    exec_fn = AsyncMock(return_value=ToolExecutionResult(content="ok"))
    tool = Tool("lookup", exec_fn)
    # Trailing comma malformed JSON should auto-repair cleanly instead of failing
    repaired = await tool.run('{"value": 7,}')
    assert not repaired.is_error and repaired.content == "ok"
    exec_fn.assert_awaited_once_with(Args(value=7))

    # On repeat #2, AgentRunner injects a corrective warning so the model can change course
    exec_fn.reset_mock()
    service = ScriptedService(
        turn(call("a", "lookup", '{"value": 1}')),
        turn(call("b", "lookup", '{"value": 1}')),
        turn(text="changed course"),
    )
    res = await AgentRunner(config(stall_limit=3), LLMGateway(service), TaskEventBus("t"), [tool]).run("task")
    assert res.status == "completed"
    second_tool_msg = service.requests[2][0][-1]["content"]
    assert "SYSTEM WARNING: Identical tool call repeated (2/3)" in second_tool_msg
