import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.audit_engine.agents.assignments import assignment_tools
from app.services.audit_engine.blackboard import AuditBlackboard, AuditSlice, HardGateValidator
from app.services.audit_engine.intelligence import CodeIndex, CodeIntelligenceService, LSPBridge
from app.services.audit_engine.runtime import AgentRunner, BaseAuditTool, ContextManager, LLMGateway, TaskEventBus
from app.services.audit_engine.sandbox import SandboxProtocol
from app.services.audit_engine.sast import CustomRuleRunner
from app.services.audit_engine.sast.normalizer import make_signal
from app.services.audit_engine.tools import AuditToolContext, build_tools_for_role
from test_blackboard import candidate
from test_runtime import ScriptedService, call, config, turn

GOLDEN = Path(__file__).resolve().parents[2] / "eval/fixtures/golden_v1/py_flask_sqli_chain"


@pytest.fixture(scope="module")
def index():
    with CodeIndex(GOLDEN) as db:
        db.build()
        yield db


@pytest.fixture
def ctx(index, tmp_path):
    sandbox = AsyncMock(spec=SandboxProtocol)
    intelligence = CodeIntelligenceService(
        index, sandbox, lsp=LSPBridge(sandbox, primary_languages=[])
    )
    return AuditToolContext(
        task_id="t",
        agent_id="hunter-1",
        role="hunter",
        project_root=GOLDEN,
        intelligence=intelligence,
        blackboard=AuditBlackboard("t", tmp_path),
        hard_gate=HardGateValidator(GOLDEN),
        sandbox=sandbox,
    )


def tools(ctx, role="hunter"):
    return build_tools_for_role(role, replace(ctx, role=role, agent_id=f"{role}-1"))


def assigned_tools(ctx, slice_=None):
    return {tool.name: tool for tool in assignment_tools(ctx, slice_, [], False, ContextManager("review", "task"))}


async def submit(ctx, role, kind, payload):
    return await tools(ctx, role)["submit_artifact"].run(
        {"artifact_type": kind, "payload": payload}
    )


def data(result):
    assert not result.is_error, result.content
    return json.loads(result.content)


SOURCE = {"repo_map", "code_search", "read_code", "symbol_nav", "read_artifact", "submit_artifact"}
REVIEW = SOURCE | {"ast_search", "query_signals", "blackboard_ops"}


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("architect", REVIEW),
        ("hunter", REVIEW | {"run_custom_rule"}),
        ("critic", REVIEW),
        ("verifier", SOURCE | {"sandbox_exec", "sandbox_http"}),
    ],
    ids=["architect", "hunter", "critic", "verifier"],
)
@pytest.mark.parametrize("available", [False, True])
def test_role_declarations_and_parallelism(ctx, role, expected, available):
    backend = SimpleNamespace(available=available, query_flows=AsyncMock())
    registered = tools(replace(ctx, taint_backend=backend), role)
    if available and role in {"critic", "hunter"}:
        expected = expected | {"taint_query"}
    assert set(registered) == expected
    for name, tool in registered.items():
        assert isinstance(tool, BaseAuditTool)
        assert tool.read_only == (
            name
            not in {
                "run_custom_rule",
                "blackboard_ops",
                "submit_artifact",
                "sandbox_exec",
                "sandbox_http",
            }
        )
        declaration = tool.to_openai_schema()["function"]
        assert declaration["name"] == name and declaration["description"]
        assert declaration["parameters"]["type"] == "object"
        assert declaration["parameters"]["additionalProperties"] is False


def test_unknown_mismatched_and_unavailable_capabilities(ctx):
    with pytest.raises(ValueError, match="Unknown"):
        build_tools_for_role("other", ctx)
    with pytest.raises(ValueError, match="match"):
        build_tools_for_role("architect", ctx)
    assert "taint_query" not in tools(ctx)
    backend = SimpleNamespace(is_available=AsyncMock(), query_flows=AsyncMock())
    pending = replace(ctx, taint_backend=backend)
    assert "taint_query" not in tools(pending)
    ready = replace(pending, taint_backend_ready=True)
    assert "taint_query" in tools(ready)
    assert "taint_query" not in tools(replace(ready, sandbox=None))
    backend.is_available.assert_not_called()


@pytest.mark.parametrize("role", ["architect", "hunter", "critic", "verifier"])
async def test_assigned_blackboard_schema_and_permissions(ctx, role):
    ops = assigned_tools(replace(ctx, role=role))["blackboard_ops"]
    actions = {"read_digest", "get_function_summary"}
    fields = {"action", "max_chars", "relevant_files", "symbol_key"}
    if role in {"architect", "hunter"}:
        actions.add("record_defense")
        fields.add("defense_primitive")
    if role == "architect":
        actions.add("record_taint_spec")
        fields.add("taint_spec")
    if role == "hunter":
        actions.update(["record_function_summary", "update_signal_triage"])
        fields.update(["function_summary", "signal_id", "triage_status", "linked_finding_id"])
    properties = ops.to_openai_schema()["function"]["parameters"]["properties"]
    assert set(properties) == fields
    assert set(properties["action"]["enum"]) == actions
    assert ops.read_only == (role in {"critic", "verifier"})
    denied = await ops.run({"action": "delete_signal"})
    assert denied.is_error and all(action in denied.content for action in actions)


async def test_hunter_flat_submissions_share_assignment_and_triage_checks(ctx):
    assigned, local, authored, other = (signal(path) for path in ("assigned.py", "app.py", "custom.py", "other.py"))
    for item in (assigned, local, authored, other):
        await ctx.blackboard.add_signal(item)
    for owner, item in [(ctx.agent_id, authored), ("sibling", other)]:
        await ctx.blackboard.add_custom_rule({"author_agent_id": owner, "payload": {"signal_ids": [item.signal_id]}})
    slice_ = AuditSlice(slice_id="slice1", slice_type="entrypoint_module", priority="P1", title="Report",
                        target_files=["app.py"], signal_ids=[assigned.signal_id], assigned_agent_id=ctx.agent_id)
    await ctx.blackboard.add_slice(slice_)
    registry = assigned_tools(ctx, slice_)
    assert "submit_artifact" not in registry
    finding, finish, ops = (registry[k] for k in ("submit_candidate_finding", "complete_slice", "blackboard_ops"))
    assert not finding.read_only and not finish.read_only
    for tool in (finding, finish):
        fields = tool.to_openai_schema()["function"]["parameters"]["properties"]
        assert "slice_id" in fields and "artifact_type" not in fields and "payload" not in fields
    defense = dict(id="binding", name="Parameter binding", category="orm", scope="report",
                   confidence=1, file_path="app.py", line_start=1, description="Binds the ID.")
    assert not (await ops.run({"action": "record_defense", "defense_primitive": defense})).is_error
    assert "binding" in (await ctx.blackboard.to_snapshot())["defense_primitives"]
    payload = candidate().model_dump()
    assert "wrong_slice" in (await finding.run({**payload, "slice_id": "sibling"})).content
    assert "incomplete_chain" in (await finding.run({**payload, "evidence_chain": payload["evidence_chain"][::-1]})).content
    result = await finding.run({**payload, "slice_id": None})
    assert not result.is_error and not result.terminal
    assert result.artifact["artifact_type"] == "candidate_finding" and result.artifact["slice_id"] == "slice1"
    triage = [{"signal_id": s.signal_id, "triage_status": "skipped"} for s in (assigned, local, authored, other)]
    for item in triage[:-1]:
        assert not (await ops.run({"action": "update_signal_triage", **item})).is_error
    assert "outside_assignment" in (await ops.run({"action": "update_signal_triage", **triage[-1]})).content
    complete = {"slice_id": "slice1", "summary": "Reviewed."}
    assert "wrong_signal" in (await finish.run({**complete, "triaged_signals": triage})).content
    result = await finish.run({**complete, "triaged_signals": triage[:-1]})
    assert result.terminal and result.artifact["artifact_type"] == "slice_complete"
    assert (await ctx.blackboard.to_snapshot())["signals"][other.signal_id]["triage_status"] == "pending"


async def test_blackboard_reads_skip_write_intents_and_unknown_arguments_are_conservative(ctx):
    ops = assigned_tools(ctx)["blackboard_ops"]
    calls = [call("digest", ops.name, '{"action":"read_digest"}'),
             call("summary", ops.name, {"action": "get_function_summary", "symbol_key": "missing"}),
             call("write", ops.name, '{"action":"update_signal_triage"}')]
    service = ScriptedService(turn(*calls), turn(text="Done"))
    checkpoint = AsyncMock()
    runner = AgentRunner(config(), LLMGateway(service), TaskEventBus("t"), [ops], on_checkpoint=checkpoint)
    assert [runner._read_only(c) for c in calls] == [True, True, False]
    for args in ('{"action":', "null", [], {"action": []}, {"action": "record_function_summary"},
                 {"action": "record_defense"}, {"action": "record_taint_spec"}):
        assert not runner._read_only(call("unsafe", ops.name, args))
    assert (await runner.run()).status == "completed"
    intents = [c.args[0]["state"]["in_flight_write"] for c in checkpoint.await_args_list]
    assert [intent for intent in intents if intent] == ["write"]


@pytest.mark.parametrize(("distance", "cwe", "verdict", "hint"), [
    (40, "cwe-89", None, "earlier"), (41, "CWE-89", None, None),
    (0, "", None, None), (0, "CWE-89", "rejected_fp", None), (0, "CWE-79", None, None),
])
async def test_submit_candidate_hints_at_nearby_distinct_findings(ctx, distance, cwe, verdict, hint):
    current = candidate()
    await ctx.blackboard.add_finding(current.model_copy(update={
        "finding_id": "earlier", "slice_id": "other", "file_path": "/workspace/" + current.file_path,
        "line_start": current.line_start + distance, "cwe_id": cwe, "symbol_name": "other_root", "critic_verdict": verdict,
    }))
    slice_ = AuditSlice(slice_id=current.slice_id, title="Review", priority="P1", slice_type="entrypoint_module")
    result = await assigned_tools(ctx, slice_)["submit_candidate_finding"].run(current.model_dump())
    assert not result.is_error and result.artifact["finding_id"] == current.finding_id
    assert result.artifact.get("possible_duplicate_of") == hint
    assert set((await ctx.blackboard.to_snapshot())["findings"]) == {"earlier", current.finding_id}


async def test_rejecting_a_duplicate_can_only_raise_retained_severity(ctx):
    retained = candidate().model_copy(update={"severity": "medium", "critic_verdict": "accepted"})
    await ctx.blackboard.add_finding(retained)
    duplicate = retained.model_copy(update={"finding_id": "second", "symbol_name": "other_root", "critic_verdict": None})
    await ctx.blackboard.add_finding(duplicate)
    review = {"finding_id": "second", "verdict": "rejected_fp", "confidence": 1, "reasoning": "Same root cause.",
              "duplicate_of_finding_id": retained.finding_id}
    for calibrated, expected in [("HIGH", "high"), ("low", "high"), ("critical", "critical"), ("critical", "critical")]:
        result = await submit(ctx, "critic", "critic_review", {**review, "calibrated_severity": calibrated})
        assert not result.is_error
        saved = await ctx.blackboard.get_finding(retained.finding_id)
        assert (saved.severity, saved.original_severity, saved.critic_verdict) == (expected, "medium", "accepted")
        assert (await ctx.blackboard.get_finding("second")).critic_verdict == "rejected_fp"
    await ctx.blackboard.add_finding(retained.model_copy(update={"critic_verdict": "rejected_fp"}))
    await submit(ctx, "critic", "critic_review", {**review, "calibrated_severity": "critical"})
    assert (await ctx.blackboard.get_finding(retained.finding_id)).severity == "medium"


async def test_map_numbered_source_outline_and_fallback_navigation(ctx):
    registry = tools(ctx)
    summary = data(await registry["repo_map"].run({"top_risk_limit": 2}))
    assert summary["languages"] == {"python": 3}
    assert "Flask" in summary["frameworks"]
    assert {d["directory"] for d in summary["top_directories"]} == {"db", "services"}
    assert 0 < len(summary["high_risk_files"]) <= 2
    assert any(s["name"] == "department_report" for s in summary["entrypoints"])
    read = registry["read_code"]
    assert read.args_model(file_path="app.py").max_lines == 220
    reversed_lines = await read.run({"file_path": "app.py", "start_line": 8, "end_line": 3})
    assert reversed_lines.is_error and "end_line (3) must be at or after start_line (8)" in reversed_lines.content
    result = await read.run(
        {"file_path": "app.py", "start_line": 15, "end_line": 19, "max_lines": 2}
    )
    assert result.content.splitlines() == [
        "   15| def department_report():",
        '   16|     dept = request.args.get("dept", "")',
    ]
    outline = data(await read.run({"file_path": "app.py", "mode": "outline"}))
    assert any(s["name"] == "department_report" for s in outline)
    body = await read.run(
        {"file_path": "app.py", "mode": "symbol", "symbol_name": "department_report"}
    )
    assert "   15| def department_report():" in body.content
    assert "   19| " in body.content
    assert (
        await read.run({"file_path": "app.py", "mode": "symbol", "symbol_name": "absent"})
    ).is_error
    nav = data(
        await registry["symbol_nav"].run(
            {
                "action": "goto_definition",
                "symbol_name": "run_report_query",
                "file_path": "db/query_builder.py",
            }
        )
    )
    assert nav["backend_used"] == "tree_sitter"
    assert nav["results"][0]["file_path"] == "db/query_builder.py"
    assert nav["results"][0]["name"] == "run_report_query"
    assert (await registry["symbol_nav"].run({"action": "goto_definition"})).is_error


async def test_search_mode_specific_options(ctx):
    registry = tools(ctx)
    fts = data(
        await registry["code_search"].run(
            {
                "mode": "fts",
                "query": "department",
                "language": "python",
                "max_results": 2,
            }
        )
    )
    assert 0 < len(fts) <= 2 and all(s["file_path"].endswith(".py") for s in fts)
    rg = ctx.intelligence.search.rg_search = AsyncMock(return_value=[])
    assert (
        data(
            await registry["code_search"].run(
                {"query": "dept.*", "path": "services", "is_regex": True, "glob": "*.py"}
            )
        )
        == []
    )
    rg.assert_awaited_once_with(
        "dept.*", path="services", is_regex=True, glob="*.py", max_results=50
    )
    assert (
        await registry["code_search"].run({"mode": "fts", "query": "dept", "is_regex": True})
    ).is_error
    ast = ctx.intelligence.search.ast_search = AsyncMock(return_value=[])
    assert data(await registry["ast_search"].run({"pattern": "$F($X)", "language": "python"})) == []
    ast.assert_awaited_once_with("$F($X)", "python", ".", 50)


@pytest.mark.parametrize(
    ("change", "diagnostic"),
    [
        ({"code_snippet": "return self.qb.imaginary(cleaned, direction)"}, "snippet"),
        ({"file_path": "missing.py"}, "missing.py"),
        ({"line_start": 90, "line_end": 90}, "line range"),
    ],
)
async def test_hunter_gets_exact_failed_evidence_step_without_a_write(ctx, change, diagnostic):
    finding = candidate().model_dump()
    finding["evidence_chain"][1].update(change)
    finding["hard_gate_passed"] = True
    result = await submit(ctx, "hunter", "candidate_finding", finding)
    assert result.is_error and not result.terminal and not result.outcome_unknown
    error = json.loads(result.content)
    assert error["error"] == "hard_gate_failed"
    assert any("Step 2" in e and diagnostic in e for e in error["errors"])
    assert "read_code" in error["message"]
    assert await ctx.blackboard.get_finding("f1") is None


async def test_gate_and_submission_types_enforce_role_boundaries(ctx):
    finding = candidate().model_dump()
    assert (await submit(ctx, "critic", "candidate_finding", finding)).is_error
    assert (await submit(ctx, "hunter", "slice_complete", finding)).is_error
    assert (
        await submit(ctx, "hunter", "candidate_finding", {**finding, "evidence_chain": []})
    ).is_error
    assert (await ctx.blackboard.to_snapshot())["findings"] == {}
    finding.update(critic_verdict="accepted", verification_status="confirmed")
    saved = await submit(ctx, "hunter", "candidate_finding", finding)
    assert not saved.is_error and not saved.terminal
    assert saved.artifact["finding_id"] == "f1" and saved.artifact["hard_gate_passed"]
    stored = await ctx.blackboard.get_finding("f1")
    assert stored.hard_gate_passed and not stored.hard_gate_errors
    assert stored.author_agent_id == "hunter-1" and stored.critic_verdict is None
    assert stored.verification_status is None
    assert [s.file_path for s in stored.evidence_chain] == [
        "app.py",
        "services/user_service.py",
        "db/query_builder.py",
    ]
    assert stored.evidence_chain[-1].code_snippet == "        cur.execute(sql)"
    duplicate = await submit(ctx, "hunter", "candidate_finding", {**finding, "finding_id": "f2"})
    assert duplicate.artifact["finding_id"] == "f1"
    assert await ctx.blackboard.get_finding("f2") is None


async def test_critic_and_verifier_patch_a_shared_finding_and_survive_candidate_retry(ctx):
    finding = candidate().model_dump()
    review = {
        "finding_id": "f1",
        "verdict": "downgraded",
        "confidence": 0.8,
        "calibrated_severity": "medium",
        "reasoning": "Access is limited to signed-in users.",
        "counter_evidence": [{"file_path": "app.py", "line_start": 15}],
        "attack_preconditions": ["An authenticated user."],
    }
    record = {
        "finding_id": "f1",
        "verification_tier": "tier_c_static",
        "verification_status": "confirmed",
        "reproduction_steps": ["Inspect the cited parameter binding."],
        "remediation_guide": "Bind the department parameter.",
        "fix_diff": "Review the parameter binding.",
    }
    missing = await submit(ctx, "critic", "critic_review", review)
    assert missing.is_error and not missing.outcome_unknown
    assert not (await submit(ctx, "hunter", "candidate_finding", finding)).is_error
    assert (await submit(ctx, "hunter", "critic_review", review)).is_error
    reviewed, verified = await asyncio.gather(
        submit(ctx, "critic", "critic_review", review),
        submit(ctx, "verifier", "verification_record", record),
    )
    assert not reviewed.is_error and not verified.is_error
    assert not (await submit(ctx, "hunter", "candidate_finding", finding)).is_error
    stored = await ctx.blackboard.get_finding("f1")
    assert (stored.severity, stored.original_severity) == ("medium", "high")
    assert (stored.critic_verdict, stored.critic_confidence) == ("downgraded", 0.8)
    assert stored.critic_reasoning == review["reasoning"]
    assert stored.counter_evidence == review["counter_evidence"]
    assert stored.attack_preconditions == review["attack_preconditions"]
    assert stored.verification_tier == "tier_c_static" and stored.verification_status == "confirmed"
    assert stored.reproduction_steps == record["reproduction_steps"]
    assert (
        stored.remediation_guide == record["remediation_guide"]
        and stored.fix_diff == record["fix_diff"]
    )


async def test_verification_record_stores_supplied_evidence_and_replaces_obsolete_tier(ctx):
    assert not (await submit(ctx, "hunter", "candidate_finding", candidate().model_dump())).is_error
    record = {
        "finding_id": "f1",
        "verification_tier": "tier_b_script",
        "verification_status": "inconclusive",
        "poc_script": "print('fixture')",
        "poc_output": "fixture",
        "reproduction_steps": ["Read the output."],
    }
    result = await submit(ctx, "verifier", "verification_record", record)
    assert not result.is_error and result.artifact["poc_output"] == "fixture"
    stored = await ctx.blackboard.get_finding("f1")
    assert stored.poc_script == record["poc_script"] and stored.poc_output == record["poc_output"]
    result = await submit(
        ctx,
        "verifier",
        "verification_record",
        {
            "finding_id": "f1",
            "verification_tier": "tier_c_static",
            "verification_status": "reviewed",
        },
    )
    assert not result.is_error
    stored = await ctx.blackboard.get_finding("f1")
    assert (
        stored.poc_script is None and stored.poc_output is None and stored.reproduction_steps == []
    )
    ctx.sandbox.exec.assert_not_awaited()


def signal(path="app.py", start=16, rule="department", cwe="CWE-89"):
    return make_signal("ast_grep", rule, path, start, start, "Review the binding", "warning", cwe)


async def test_blackboard_digest_summaries_signal_filters_and_pagination(ctx):
    registry = tools(ctx, "critic")
    ops = registry["blackboard_ops"]
    defense = {
        "id": "d1",
        "name": "Sort choice",
        "category": "validation",
        "scope": "report",
        "confidence": 1,
        "file_path": "services/user_service.py",
        "line_start": 13,
        "description": "Limits sort direction to two values.",
    }
    summary = {
        "symbol_key": "UserService.list_by_department",
        "file_path": "services/user_service.py",
        "signature": "list_by_department(department, sort_dir)",
        "taint_propagation": "Forwards department.",
    }
    assert not (await ops.run({"action": "record_defense", "defense_primitive": defense})).is_error
    assert not (
        await ops.run({"action": "record_taint_spec", "taint_spec": {"notes": "Report scope"}})
    ).is_error
    assert not (
        await ops.run({"action": "record_function_summary", "function_summary": summary})
    ).is_error
    digest = await ops.run({"action": "read_digest"})
    assert all(s in digest.content for s in ("Sort choice", "Report scope", summary["symbol_key"]))
    recovered = data(
        await ops.run({"action": "get_function_summary", "symbol_key": summary["symbol_key"]})
    )
    assert (
        recovered["taint_propagation"] == "Forwards department."
        and recovered["author_agent_id"] == "critic-1"
    )
    assert data(await ops.run({"action": "get_function_summary", "symbol_key": "unknown"})) is None
    assert (await ops.run({"action": "record_defense"})).is_error

    first, second, other = signal(), signal(start=6), signal("db/query_builder.py")
    for item in (first, other, second):
        await ctx.blackboard.add_signal(item)
    query = registry["query_signals"]
    page = data(
        await query.run(
            {
                "file_path": "/workspace/app.py",
                "cwe_id": "CWE-89",
                "tool_name": "ast_grep",
                "severity": "medium",
                "triage_status": "pending",
                "offset": 1,
                "limit": 1,
            }
        )
    )
    assert page["total"] == 2 and [s["signal_id"] for s in page["signals"]] == [first.signal_id]
    assert data(await query.run({"offset": 3}))["signals"] == []
    assert not (
        await ops.run(
            {
                "action": "update_signal_triage",
                "signal_id": first.signal_id,
                "triage_status": "duplicate",
                "linked_finding_id": "f1",
            }
        )
    ).is_error
    confirmed = data(await query.run({"triage_status": "duplicate"}))
    assert confirmed["total"] == 1 and confirmed["signals"][0]["linked_finding_id"] == "f1"
    invalid = await ops.run(
        {"action": "update_signal_triage", "signal_id": "absent", "triage_status": "skipped"}
    )
    assert invalid.is_error and not invalid.outcome_unknown


async def test_architect_plan_and_hunter_completion_validate_before_writing(ctx):
    item = signal()
    await ctx.blackboard.add_signal(item)
    plan = {
        "summary": "Inspect the report module.",
        "entry_points": ["GET /report"],
        "defense_primitives": [],
        "taint_spec": {"notes": "Track report inputs."},
        "slices": [
            {
                "slice_id": "slice1",
                "slice_type": "entrypoint_module",
                "priority": "P0",
                "title": "Report",
                "target_files": ["app.py"],
                "signal_ids": [item.signal_id],
            }
        ],
    }
    planned = await submit(ctx, "architect", "architecture_plan", plan)
    assert planned.terminal and planned.artifact["summary"] == plan["summary"]
    assert not (await submit(ctx, "hunter", "candidate_finding", candidate().model_dump())).is_error
    triage = {"signal_id": item.signal_id, "triage_status": "confirmed", "linked_finding_id": "f1"}
    completion = {
        "slice_id": "slice1",
        "summary": "Reviewed report inputs.",
        "triaged_signals": [triage],
    }
    failed = await submit(
        ctx,
        "hunter",
        "slice_complete",
        {
            **completion,
            "triaged_signals": [triage, {**triage, "signal_id": "unknown"}],
        },
    )
    assert failed.is_error and not failed.outcome_unknown
    before = await ctx.blackboard.to_snapshot()
    assert before["signals"][item.signal_id]["triage_status"] == "pending"
    assert before["slices"]["slice1"]["status"] == "pending"
    done = await submit(ctx, "hunter", "slice_complete", completion)
    assert done.terminal and done.artifact["findings_count"] == 1
    assert not (await submit(ctx, "architect", "architecture_plan", plan)).is_error
    after = await ctx.blackboard.to_snapshot()
    assert after["entry_points"] == ["GET /report"]
    assert after["taint_spec"]["notes"] == plan["taint_spec"]["notes"]
    assert after["slices"]["slice1"]["status"] == "completed"
    assert after["slices"]["slice1"]["assigned_agent_id"] == "hunter-1"
    assert after["signals"][item.signal_id]["linked_finding_id"] == "f1"


async def test_spilled_result_has_a_task_scoped_one_based_reader(ctx):
    registry = tools(ctx)
    lines = [f"line {i}\r\n" for i in range(1, 242)]
    recorded = await registry["blackboard_ops"].run(
        {
            "action": "record_taint_spec",
            "taint_spec": {"notes": "長" * 12500},
        }
    )
    assert not recorded.is_error
    handle = data(
        await registry["blackboard_ops"].run({"action": "read_digest", "max_chars": 60000})
    )
    reader = registry["read_artifact"]
    page = await reader.run({"artifact_id": handle["artifact_id"], "limit_lines": 1})
    assert page.content == "Defenses\n"
    saved = await ctx.blackboard.artifacts.store_output("".join(lines))
    assert (await reader.run({"artifact_id": saved.artifact_id})).content == "".join(lines[:200])
    assert (await reader.run({"artifact_id": saved.artifact_id, "limit_lines": 240})).content == "".join(lines[:240])
    assert (
        await reader.run({"artifact_id": saved.artifact_id, "offset_lines": 140})
    ).content == "".join(lines[139:])
    assert (await reader.run({"artifact_id": saved.artifact_id, "offset_lines": 242})).content == ""
    assert (await reader.run({"artifact_id": "../other"})).is_error
    assert (await reader.run({"artifact_id": saved.artifact_id, "offset_lines": 0})).is_error


async def test_taint_query_calls_the_active_backend_with_current_sandbox(ctx):
    query = AsyncMock(return_value=[{"source": "department", "sink": "query"}])
    backend = SimpleNamespace(available=True, query_flows=query)
    tool = tools(replace(ctx, taint_backend=backend), "critic")["taint_query"]
    hits = data(
        await tool.run(
            {
                "source_pattern": "department",
                "sink_pattern": "query",
                "sanitizer_pattern": "bind",
                "max_flows": 2,
            }
        )
    )
    assert hits == [{"source": "department", "sink": "query"}]
    query.assert_awaited_once_with(ctx.sandbox, "department", "query", "bind", 2)


async def test_custom_rule_scoped_ingestion_retries_and_note_delivery(ctx):
    runner = AsyncMock(spec=CustomRuleRunner)
    earlier = signal("services/user_service.py", start=12, rule="old")
    earlier.triage_status = "confirmed"
    earlier.linked_finding_id = "f1"
    await ctx.blackboard.add_signal(earlier)
    same_cluster = signal("services/user_service.py", start=13, rule="new", cwe=None)
    new = signal("services/summary.py", rule="new", cwe=None)
    runner.run_custom_rule.return_value = [
        signal(),
        same_cluster,
        new,
        new,
        signal("services_extra/other.py"),
    ]
    registry = tools(replace(ctx, custom_rule_runner=runner))
    args = {
        "engine": "ast_grep",
        "rule_name": "report",
        "rule_content": "report($X)",
        "language": "python",
        "path": "/workspace/services",
        "cwe_id": "CWE-89",
    }
    dry = await registry["run_custom_rule"].run({**args, "record_to_blackboard": False})
    assert data(dry)["matched_count"] == 2 and dry.note is None
    assert len((await ctx.blackboard.to_snapshot())["signals"]) == 1
    kwargs = runner.run_custom_rule.await_args.kwargs
    assert kwargs["pattern"] == args["rule_content"] and kwargs["rule_id"] == "report"
    service = ScriptedService(
        turn(call("rule", "run_custom_rule", json.dumps(args))), turn(text="Reviewed.")
    )
    sink = AsyncMock()
    agent = AgentRunner(
        config(role="hunter", agent_id=ctx.agent_id),
        LLMGateway(service),
        TaskEventBus(ctx.task_id, sink=sink),
        registry.values(),
    )
    run = await agent.run("Review static rule results.")
    assert run.status == "completed"
    notes = [
        c.args[0].payload["note"]
        for c in sink.await_args_list
        if c.args[0].event_type == "note_recorded"
    ]
    assert len(notes) == 1 and notes[0]["note_type"] == "custom_rule"
    assert notes[0]["note_key"] == args["rule_name"] and notes[0]["author_agent_id"] == ctx.agent_id
    note = notes[0]["payload"]
    assert note["rule_content"] == "report($X)" and note["recorded_count"] == 1
    assert note["rule_id"] == "new" and set(note["signal_ids"]) == {
        earlier.signal_id,
        new.signal_id,
    }
    replay = data(await registry["run_custom_rule"].run(args))
    assert replay["recorded_count"] == 0 and replay["matched_count"] == 2
    stored = (await ctx.blackboard.to_snapshot())["signals"]
    assert len(stored) == 2 and stored[new.signal_id]["cwe_id"] == "CWE-89"
    assert stored[earlier.signal_id]["triage_status"] == "confirmed"
    assert stored[earlier.signal_id]["linked_finding_id"] == "f1"


@pytest.mark.parametrize(
    ("engine", "source"),
    [
        ("ast_grep", "id: sample\nlanguage: Python\nrule:\n  pattern: log($A)"),
        ("semgrep", "rules:\n- id: sample\n  pattern: log($A)\n  languages: [python]"),
    ],
)
async def test_custom_yaml_delegation_and_zero_hit_note(ctx, engine, source):
    runner = AsyncMock(spec=CustomRuleRunner)
    runner.run_custom_rule.return_value = []
    args = {"engine": engine, "rule_content": source, "rule_name": "sample"}
    tool = tools(replace(ctx, custom_rule_runner=runner))["run_custom_rule"]
    result = await tool.run(args)
    assert data(result)["matched_count"] == 0 and result.note["payload"]["rule_content"] == source
    assert runner.run_custom_rule.await_args.kwargs["rule_yaml"] == source
    assert runner.run_custom_rule.await_args.args == (engine,)
    assert (await tools(ctx)["run_custom_rule"].run(args)).is_error
    error = await tool.run({**args, "path": "../outside"})
    assert error.is_error and not error.outcome_unknown
    runner.run_custom_rule.assert_awaited_once()
    snapshot = await ctx.blackboard.to_snapshot()
    assert len(snapshot["custom_rules"]) == 1
    assert snapshot["custom_rules"][0]["note_key"] == "sample"


async def test_sandbox_exec_and_loopback_http_tools(ctx):
    from app.services.audit_engine.sandbox.models import ExecResult

    sandbox = SimpleNamespace(
        write_work_file=AsyncMock(),
        exec=AsyncMock(
            side_effect=[
                ExecResult(
                    exit_code=0,
                    stdout="verified-sqli\n",
                    stderr="",
                    duration_ms=12,
                    timed_out=False,
                    truncated=False,
                ),
                ExecResult(
                    exit_code=0,
                    stdout='{"status": 200, "headers": {"Content-Type": "application/json"}, "body": "{\\"ok\\": true}"}\n',
                    stderr="",
                    duration_ms=8,
                    timed_out=False,
                    truncated=False,
                ),
            ]
        ),
    )
    verifier_tools = tools(replace(ctx, sandbox=sandbox), role="verifier")

    # Script mode writes into /work and runs with PYTHONPATH=/workspace
    exec_res = data(
        await verifier_tools["sandbox_exec"].run(
            {
                "script_language": "python",
                "script_content": "from db.query_builder import QueryBuilder\nprint('verified-sqli')\n",
                "script_name": "check_sqli",
            }
        )
    )
    assert exec_res["exit_code"] == 0 and "verified-sqli" in exec_res["stdout"]
    sandbox.write_work_file.assert_awaited_once()
    assert sandbox.write_work_file.await_args.args[0] == "check_sqli.py"

    # Reject path traversal outside /work and invalid workdir
    assert (
        await verifier_tools["sandbox_exec"].run(
            {
                "script_language": "python",
                "script_content": "print(1)",
                "script_name": "../escape.py",
            }
        )
    ).is_error
    assert (
        await verifier_tools["sandbox_exec"].run({"command": ["ls"], "workdir": "/etc"})
    ).is_error

    # Loopback HTTP succeeds
    http_res = data(
        await verifier_tools["sandbox_http"].run(
            {"method": "GET", "path": "/api/orders/ord-200", "port": 8080}
        )
    )
    assert http_res["status"] == 200 and '"ok": true' in http_res["body"]

    # Reject non-loopback full URLs, protocol-relative paths, and header/path CRLF injection
    for bad_path in ("http://169.254.169.254/latest", "//evil.com/x", "/ok\r\nX: y", "no-leading-slash"):
        assert (
            await verifier_tools["sandbox_http"].run({"method": "GET", "path": bad_path, "port": 8080})
        ).is_error


async def test_critic_cannot_reject_as_duplicate_of_already_rejected_or_missing_finding(ctx):
    f1 = candidate("f1").model_dump()
    f2 = {**candidate("f2").model_dump(), "cwe_id": "CWE-564", "vulnerability_type": "hql_injection"}
    assert not (await submit(ctx, "hunter", "candidate_finding", f1)).is_error
    assert not (await submit(ctx, "hunter", "candidate_finding", f2)).is_error
    # Reject f1 first
    assert not (
        await submit(
            ctx,
            "critic",
            "critic_review",
            {"finding_id": "f1", "verdict": "rejected_fp", "confidence": 0.9, "reasoning": "FP."},
        )
    ).is_error
    # Rejecting f2 as a duplicate of already-rejected f1 (or missing f999) must fail with invalid_duplicate_reference.
    for target_id in ("f1", "f2", "f999"):
        res = await submit(
            ctx,
            "critic",
            "critic_review",
            {
                "finding_id": "f2",
                "verdict": "rejected_fp",
                "confidence": 0.9,
                "reasoning": "Duplicate.",
                "duplicate_of_finding_id": target_id,
            },
        )
        assert res.is_error and "invalid_duplicate_reference" in res.content
