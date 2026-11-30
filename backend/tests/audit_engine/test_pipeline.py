import asyncio
import json
import shutil
import sqlite3
import sys
from pathlib import Path, PurePosixPath
from unittest.mock import AsyncMock

import pytest
from docker.errors import DockerException

from app.services.audit_engine import AuditPipelineConfig, run_standalone_audit
from app.services.audit_engine.agents import orchestrator, prompts
from app.services.audit_engine.agents.budget import AuditGateway, AuditTokenBudget
from app.services.audit_engine.agents.slicer import RiskWeightedSlicer
from app.services.audit_engine.blackboard import AuditSlice
from app.services.audit_engine.intelligence import CodeIndex, LSPBridge
from app.services.audit_engine.intelligence.backends import TaintBackendResult
from app.services.audit_engine.runtime import TaskEventBus
from app.services.audit_engine.runtime.gateway import ModelRole
from app.services.audit_engine.sandbox import ExecResult
from app.services.audit_engine.sast.normalizer import make_signal
from app.services.audit_engine.sast.runner import BaselineScanReport
from app.services.llm import LLMConfig, LLMProvider, LLMService
from app.services.llm.tokenizer import TokenEstimator
from eval import runner
from eval.schema import RunConfig, Usage

FIXTURE = Path(__file__).resolve().parents[2] / "eval/fixtures/golden_v1/py_flask_sqli_chain"
DB = "db/query_builder.py"
SERVICE = "services/user_service.py"
DEFENSE = dict(
    id="bind-id",
    name="Bound user ID",
    category="orm",
    file_path=DB,
    line_start=13,
    scope="QueryBuilder.fetch_by_id",
    description="The ID is a bound SQL argument.",
    confidence=1,
)
SPEC = {"sources": [{"symbol": "list_by_department"}], "sinks": [{"symbol": "run_report_query"}]}


def tool(name, **args):
    return name, args


def submit(kind, **payload):
    if kind == "candidate_finding":
        return tool("submit_candidate_finding", **payload)
    if kind == "slice_complete":
        return tool("complete_slice", **payload)
    return tool("submit_artifact", artifact_type=kind, payload=payload)


def plan(slices=(), defenses=(), spec=None):
    return submit(
        "architecture_plan",
        slices=list(slices),
        defense_primitives=list(defenses),
        taint_spec=spec or {},
        entry_points=[],
        summary="Reviewed repository entrypoints.",
    )


class ScriptedLLM(LLMService):
    def __init__(self, respond):
        super().__init__()
        self._config = LLMConfig(LLMProvider.OPENAI, "unused", "gpt-4", max_tokens=128)
        self.respond = respond
        self.requests = []

    async def chat_completion_stream(self, messages, **options):
        system = messages[0]["content"]
        task = json.loads(messages[1]["content"])
        turn = sum(m["role"] == "assistant" for m in messages)
        self.requests.append((system, task, turn, options))
        actions = await self.respond(system, task, turn, messages)
        calls = [
            {
                "id": f"call-{turn}-{i}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for i, (name, args) in enumerate(actions)
        ]
        yield {
            "type": "done",
            "content": "",
            "finish_reason": "tool_calls",
            "tool_calls": calls,
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 4,
                "total_tokens": 16,
                "cached_tokens": 5,
                "cost_usd": 0.002,
            },
        }


class ScanSandbox:
    """Route the fixed Bandit baseline invocation to the installed offline scanner."""

    def __init__(self, spec):
        self.spec = spec
        self.closed = False
        self.work = {}
        self.commands = []

    async def start(self, project_root):
        self.root = Path(project_root)

    async def close(self):
        self.closed = True

    async def write_work_file(self, path, value):
        self.work[path] = value.encode()

    async def read_work_file(self, path):
        return self.work[path]

    async def exec(self, cmd, **options):
        self.commands.append(cmd)
        status, out = 0, ""
        if cmd[:2] == ["rg", "--files"]:
            out = (
                "\0".join(
                    p.relative_to(self.root).as_posix() for p in sorted(self.root.rglob("*.py"))
                )
                + "\0"
            )
        elif cmd[0] == "find":
            status = 1
        elif cmd[0] == "bandit":
            results = []
            target = self.root / DB
            if target.is_file():
                results.append(
                    {
                        "filename": f"/workspace/{DB}",
                        "line_number": 21,
                        "line_range": [21],
                        "test_id": "B608",
                        "issue_severity": "MEDIUM",
                        "issue_text": "Possible SQL injection vector through string-based query construction.",
                        "issue_cwe": {"id": 89},
                        "code": "sql = f\"SELECT id, name, department FROM users WHERE department = '{department}'\"",
                    }
                )
            out, status = json.dumps({"results": results}), (1 if results else 0)
        elif cmd[0] != "gitleaks":
            raise AssertionError(cmd)
        return ExecResult(
            exit_code=status, stdout=out, stderr="", duration_ms=1, timed_out=False, truncated=False
        )


@pytest.fixture
def resources(monkeypatch):
    indexes, bridges, sandboxes = [], [], []

    class Index(CodeIndex):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            indexes.append(self)
            self.closed = False

        def close(self):
            super().close()
            # sqlite3 checks thread ownership even on a closed handle.
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                self._db.execute("SELECT 1")
            self.closed = True

    class Bridge(LSPBridge):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            bridges.append(self)

    def sandbox(spec):
        box = ScanSandbox(spec)
        sandboxes.append(box)
        return box

    monkeypatch.setattr(orchestrator, "CodeIndex", Index)
    monkeypatch.setattr(orchestrator, "LSPBridge", Bridge)
    monkeypatch.setattr(orchestrator, "PersistentSandbox", sandbox)
    yield sandboxes
    assert len(indexes) >= 2 and bridges
    assert all(b.closed for b in sandboxes)
    assert all(b._closed for b in bridges)
    for index in indexes:
        assert index.closed and not index.db_path.exists()


def finding(safe=False):
    if safe:
        locations = [
            ("app.py", 10, "get_user_by_id"),
            (SERVICE, 9, "find_user_safe"),
            (DB, 13, "fetch_by_id"),
        ]
    else:
        locations = [
            ("app.py", 16, "department_report"),
            ("app.py", 18, "department_report"),
            (SERVICE, 14, "list_by_department"),
            (DB, 19, "run_report_query"),
            (DB, 22, "run_report_query"),
        ]
    chain = []
    for i, (path, line, symbol) in enumerate(locations, 1):
        chain.append(
            dict(
                step=i,
                role="source" if i == 1 else "sink" if i == len(locations) else "propagator",
                file_path=path,
                line_start=line,
                line_end=line,
                symbol=symbol,
                code_snippet=(FIXTURE / path).read_text().splitlines()[line - 1],
                explanation=f"Inspect argument handling in {symbol}.",
            )
        )
    _, line, symbol = locations[-1]
    return dict(
        finding_id="safe-id" if safe else "department",
        title="Check " + symbol,
        vulnerability_type="sql_injection",
        cwe_id="CWE-89",
        severity="high",
        symbol_name=symbol,
        file_path=DB,
        line_start=line,
        line_end=line,
        evidence_chain=chain,
    )


def read_chain():
    return [tool("read_code", file_path=p, mode="lines") for p in ("app.py", SERVICE, DB)]


def review(finding_id, verdict):
    return submit(
        "critic_review",
        finding_id=finding_id,
        verdict=verdict,
        confidence=0.99,
        reasoning="The ID is bound."
        if verdict == "rejected_fp"
        else "The department is interpolated.",
    )


async def golden_script(system, task, turn, messages):
    if system == prompts.ARCHITECT_SYSTEM_PROMPT:
        if turn == 0:
            return [
                tool("repo_map"),
                tool("query_signals"),
                tool("read_code", file_path=DB, mode="outline"),
                tool("code_search", mode="fts", query="QueryBuilder"),
            ]
        if turn == 1:
            return [
                tool("blackboard_ops", action="record_defense", defense_primitive=DEFENSE),
                tool("blackboard_ops", action="record_taint_spec", taint_spec=SPEC),
            ]
        return [
            plan(
                [
                    dict(
                        slice_id="reports",
                        slice_type="entrypoint_module",
                        title="Report routes",
                        priority="P0",
                        target_files=["app.py", SERVICE, DB],
                    )
                ],
                [DEFENSE],
                SPEC,
            )
        ]
    if system in prompts.HUNTER_SYSTEM_PROMPTS.values():
        assert "Bound user ID" in task["blackboard_digest"]
        slice_id = task["slice"]["slice_id"]
        if turn == 0:
            return [
                tool("blackboard_ops", action="read_digest"),
                *read_chain(),
                tool(
                    "symbol_nav",
                    action="call_hierarchy",
                    symbol_name="run_report_query",
                    file_path=DB,
                    direction="incoming",
                ),
            ]
        if turn == 1:
            bogus = finding()
            bogus["evidence_chain"][2]["code_snippet"] = "return nonexistent_repository_method()"
            return [submit("candidate_finding", **bogus)]
        if turn == 2:
            error = json.loads(messages[-1]["content"])
            assert error["error"] == "hard_gate_failed" and "Step 3" in error["errors"][0]
            return [tool("read_code", file_path=SERVICE, start_line=11, end_line=14)]
        if turn == 3:
            return [
                submit("candidate_finding", **finding()),
                submit("candidate_finding", **finding(safe=True)),
                tool(
                    "blackboard_ops",
                    action="record_function_summary",
                    function_summary={
                        "symbol_key": "QueryBuilder.fetch_by_id",
                        "file_path": DB,
                        "signature": "fetch_by_id(user_id)",
                        "taint_propagation": "The driver binds the integer user ID.",
                        "sanitizes": ["SQL arguments"],
                    },
                ),
            ]
        return [
            submit(
                "slice_complete",
                slice_id=slice_id,
                summary="Checked both SQL callers.",
                triaged_signals=[
                    {
                        "signal_id": s["signal_id"],
                        "triage_status": "confirmed",
                        "linked_finding_id": "department",
                    }
                    for s in task["signals"]
                ],
            )
        ]
    if system == prompts.CRITIC_SYSTEM_PROMPT:
        assert "nonexistent_repository_method" not in json.dumps(messages)
        finding_id, = task["finding_ids"]
        assert finding_id in {"safe-id", "department"}
        if turn == 0:
            assert len(messages) == 2
            return [
                tool("blackboard_ops", action="read_digest"),
                *read_chain(),
                tool(
                    "symbol_nav",
                    action="call_hierarchy",
                    symbol_name="list_by_department",
                    file_path=SERVICE,
                    direction="outgoing",
                ),
            ]
        return [review(finding_id, "rejected_fp" if finding_id == "safe-id" else "accepted")]
    assert system == prompts.VERIFIER_SYSTEM_PROMPT and task["finding_ids"] == ["department"]
    if turn == 0:
        return read_chain()
    return [
        submit(
            "verification_record",
            finding_id="department",
            verification_tier="tier_c_static",
            verification_status="confirmed",
            remediation_guide="Bind department and retain the direction allowlist.",
            fix_diff="@@ -19 +19 @@\n-            f\"WHERE department = '{department}' ORDER BY name {direction}\""
            '\n+            f"WHERE department = ? ORDER BY name {direction}"'
            "\n@@ -22 +22 @@\n-        cur.execute(sql)\n+        cur.execute(sql, (department,))",
        )
    ]


async def test_golden_pipeline_and_eval_adapter(resources, monkeypatch):
    states, events = [], []

    async def sync(state):
        states.append(state)

    async def sink(event):
        events.append(event)

    service = ScriptedLLM(golden_script)
    config = AuditPipelineConfig(project_root=FIXTURE)
    result = await run_standalone_audit(
        config, service, on_state_sync=sync, event_bus=TaskEventBus(config.task_id, sink=sink)
    )
    assert result.status == "completed", (result.error, result.warnings)
    assert [s.phase for s in states] == [
        "baseline",
        "architect",
        "hunting",
        "critic",
        "critic",
        "verification",
        "reporting",
    ]
    assert result.repo_stats["indexed_files"] == 3 and len(result.slices) == 1
    assert states[0].signals and {s.tool_name for s in states[0].signals} == {"bandit"}
    assert all(s.triage_status == "pending" for s in states[0].signals)
    assert any(cmd[0] == "bandit" for cmd in resources[0].commands) and resources[0].closed
    assert states[1].blackboard_notes["defense_primitives"]["bind-id"] == DEFENSE
    assert "QueryBuilder.fetch_by_id" in result.blackboard_notes["function_summaries"]
    assert all(f.critic_verdict is None for f in states[2].findings)
    assert result.coverage.model_dump() == dict(
        slices_total=1,
        slices_completed=1,
        slices_skipped_budget=0,
        signals_total=len(result.signals),
        signals_triaged=len(result.signals),
        findings_confirmed=1,
        findings_rejected_fp=1,
    )
    by_id = {f.finding_id: f for f in result.findings}
    assert set(by_id) == {"department", "safe-id"} and all(
        f.hard_gate_passed for f in result.findings
    )
    assert (by_id["department"].critic_verdict, by_id["department"].verification_tier) == (
        "accepted",
        "tier_c_static",
    )
    assert (by_id["safe-id"].critic_verdict, by_id["safe-id"].verification_tier) == (
        "rejected_fp",
        "unverified",
    )
    assert events[-1].event_type == "task_complete" and result.security_score == 85
    assert sum(e.event_type == "tool_result" and e.payload["is_error"] for e in events) == 1
    root, *nodes = result.agent_nodes
    assert root.depth == 0 and root.parent_agent_id is None
    assert [n.role for n in nodes] == ["architect", "hunter", "critic", "critic", "verifier"]
    assert all(
        n.parent_agent_id == root.agent_id and n.depth == 1 and n.status == "completed"
        for n in nodes
    )
    assert all(
        n.iterations and n.tool_calls and n.checkpoint_state["agent_id"] == n.agent_id
        for n in nodes
    )
    assert result.slices[0].assigned_agent_id == nodes[1].agent_id and nodes[1].findings_count == 2
    calls = len(service.requests)
    assert sum(n.tokens_used for n in nodes) == result.usage.total_tokens == calls * 16

    async def measured(config, llm_service, *, on_state_sync):
        assert config.use_sandbox and config.enable_verifier and config.project_root == FIXTURE
        assert llm_service.config.provider == LLMProvider.OPENROUTER
        assert (
            llm_service.config.reasoning_effort == "high" and llm_service.config.max_tokens == 16384
        )
        await on_state_sync(result)
        return result

    monkeypatch.setenv("PIPELINE_EVAL_TEST_KEY", "local-only")
    monkeypatch.setattr("app.services.audit_engine.pipeline.run_standalone_audit", measured)
    usage = Usage()
    rows = await runner.run_v2_case(
        FIXTURE, RunConfig(api_key_env="PIPELINE_EVAL_TEST_KEY", reasoning_effort="high"), usage
    )
    assert {f.critic_verdict for f in rows} == {"accepted", "rejected_fp"}
    (verified,) = [f for f in rows if f.is_verified]
    assert verified.verification_tier == "tier_c_static" and verified.hard_gate_passed
    assert [s["file_path"] for s in verified.evidence_chain] == [
        s.file_path for s in by_id["department"].evidence_chain
    ]
    assert (
        usage.tokens_prompt,
        usage.tokens_completion,
        usage.tokens_cached,
        usage.tokens_total,
    ) == (12 * calls, 4 * calls, 5 * calls, 16 * calls)
    assert usage.cost_usd == pytest.approx(calls * 0.002)


async def test_full_repository_with_optional_slice_cap_and_bounded_workers(tmp_path):
    for i in range(500):
        folder = tmp_path / f"module{i // 50}"
        folder.mkdir(exist_ok=True)
        (folder / f"route_{i}.py").write_text(
            f"def route_{i}_handler(request):\n    return request\n"
        )
    with CodeIndex(tmp_path) as index:
        index.build()
        slices = RiskWeightedSlicer().plan(index, [])
        assert len(slices) == 50 and all(s.status == "pending" for s in slices)
        for profile in ("quick", "standard", "deep"):
            assert RiskWeightedSlicer(profile).plan(index, []) == slices
        capped = RiskWeightedSlicer(max_slices=4).plan(index, [])
        assert [s.slice_id for s in capped] == [s.slice_id for s in slices]
        assert [s.status for s in capped] == ["pending"] * 4 + ["skipped_budget"] * 46
        files = [p for s in slices for p in s.target_files]
        assert len(set(files)) == len(files) == 500 and all(len(s.target_files) == 10 for s in slices)

    active, peak = 0, 0
    two_running = asyncio.Event()

    async def script(system, task, turn, messages):
        nonlocal active, peak
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            return [plan()]
        active += 1
        try:
            peak = max(peak, active)
            if active == 2:
                two_running.set()
            await asyncio.wait_for(two_running.wait(), timeout=3)
            return [
                submit(
                    "slice_complete", slice_id=task["slice"]["slice_id"], summary="Reviewed routes."
                )
            ]
        finally:
            active -= 1

    result = await run_standalone_audit(
        AuditPipelineConfig(
            project_root=tmp_path, use_sandbox=False, audit_profile="quick", max_concurrency=2
        ),
        ScriptedLLM(script),
    )
    assert peak == 2 and active == 0
    assert result.status == "completed" and result.coverage.slices_completed == 50
    assert result.coverage.slices_skipped_budget == 0


def test_coalescing_preserves_architect_chains_and_nearest_siblings(tmp_path):
    files = [f"{module}/{area}/{i}/route.py" for module in ("backend", "frontend")
             for area in ("auth", "billing") for i in range(8)]
    for path in files:
        source = tmp_path / path
        source.parent.mkdir(parents=True)
        source.write_text("def request_handler(request):\n    return request\n")
    chain = [files[0], files[-1]]
    proposal = AuditSlice(slice_id="boundary", title="Shared boundary", slice_type="entrypoint_module",
                          priority="P2", target_files=chain, entry_points=["Shared boundary"])
    duplicate = proposal.model_copy(update={"slice_id": "duplicate", "entry_points": ["Second hint"]})
    signals = [make_signal("semgrep", "boundary", path, 1, 1, "Review", "high") for path in files]
    with CodeIndex(tmp_path) as index:
        stats = index.build()
        slicer = RiskWeightedSlicer("quick")
        slices = slicer.plan(index, [*signals, signals[0]], [proposal, duplicate])
        assert slices == slicer.plan(index, reversed(signals), [duplicate, proposal])
        entries = {f"{s.file_path}:{s.line_start} {s.qualified_name}" for s in index.list_entrypoints(stats.total_symbols)}
    protected, = [s for s in slices if s.slice_id == "boundary"]
    assert protected.target_files == sorted(chain) and protected.priority == "P0"
    assert {"Shared boundary", "Second hint"}.issubset(protected.entry_points)
    assert protected.title == proposal.title
    others = [s for s in slices if s != protected]
    assert len(others) == 4 and all(len({p.split("/")[1] for p in s.target_files}) == 1 for s in others)
    assert {p for s in slices for p in s.entry_points} == entries | {"Shared boundary", "Second hint"}
    assert {sid for s in slices for sid in s.signal_ids} == {sig.signal_id for sig in signals}
    assert sorted(p for s in slices for p in s.target_files) == sorted(files)
    for s in slices:
        assert s.target_files == sorted(s.target_files) and s.entry_points == sorted(set(s.entry_points))
        assert s.signal_ids == sorted(set(s.signal_ids)) and s.status == "pending"


def test_coalescing_across_types_obeys_priority_and_signal_limits(tmp_path):
    paths = ["backend/src/api/a.py", "backend/src/crypto/b.py", "backend/src/tools/c.py",
             "backend/src/tools/d.py", "backend/src/admin/private.py", "frontend/view.py"]
    for path in paths:
        source = tmp_path / path
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("def request_handler(value):\n    return value\n" if path == paths[0] else "value = 1\n")
    signals = [make_signal("bandit", f"check-{i}", path, i + 1, i + 1, "Review", severity)
               for path, count, severity in zip(paths[1:], (1, 22, 12, 1, 1), ("medium", "low", "low", "high", "medium"))
               for i in range(count)]
    with CodeIndex(tmp_path) as index:
        index.build()
        slices = RiskWeightedSlicer().plan(index, signals)
    assert [s.priority for s in slices] == sorted(s.priority for s in slices)
    mixed, = [s for s in slices if paths[0] in s.target_files]
    assert mixed.target_files == paths[:2] and mixed.title == "Module review: backend/src"
    assert all(len(s.signal_ids) <= 30 for s in slices)
    assert sorted(p for s in slices for p in s.target_files) == sorted(paths)
    assert sorted(key for s in slices for key in s.signal_ids) == sorted(s.signal_id for s in signals)


@pytest.mark.parametrize(("cap", "pending"), [(None, 8), (4, 3), (0, 0)])
def test_variant_limits_with_and_without_an_explicit_cap(cap, pending):
    initial = [AuditSlice(slice_id="entry", title="Entry", slice_type="entrypoint_module",
                          priority="P1", target_files=["start.py"])]
    snapshot = {"custom_rules": [], "signals": {}}
    for i in range(10):
        key = str(i)
        snapshot["signals"][key] = {"file_path": f"src/{i}.py"}
        snapshot["custom_rules"].append({"author_agent_id": "hunter", "payload": {"rule_name": key, "signal_ids": [key]}})
    variants = RiskWeightedSlicer(max_slices=cap).variants(snapshot, initial)
    assert len(variants) == 10
    assert sum(s.status == "pending" for _, s in variants) == pending
    assert {key for _, s in variants for key in s.signal_ids} == set(snapshot["signals"])


@pytest.mark.parametrize(("targets", "excludes", "sources"), [
    (["a.py", "notes.txt"], [], {"a.py"}),
    (None, ["private/**"], {"a.py", "b.py"}),
    ([], ["private/**"], {"a.py", "b.py"}),
    (["a.py", "private/c.py", "notes.txt"], ["private/**"], {"a.py"}),
    (["private/c.py"], ["private/**"], set()),
])
async def test_scope_filters_all_signal_sources_and_assignments(tmp_path, resources, monkeypatch, targets, excludes, sources):
    paths = ["a.py", "b.py", "private/c.py"]
    (tmp_path / "private").mkdir()
    for path in paths:
        (tmp_path / path).write_text("def request_handler(value):\n    return value\n")
    (tmp_path / "notes.txt").write_text("Selected text without a parser or signal.")
    def signals(tool):
        return [make_signal(tool, tool, p, 1, 1, "Review", "medium") for p in paths]

    monkeypatch.setattr(orchestrator.BaselineSastRunner, "run", AsyncMock(return_value=BaselineScanReport(signals=signals("bandit"))))
    backend = AsyncMock()
    backend.build.return_value = TaintBackendResult(backend="joern", available=True, built=True)
    backend.run_taint_analysis.return_value = TaintBackendResult(backend="joern", signals=signals("joern"))
    monkeypatch.setattr(orchestrator, "create_taint_backend", lambda mode: backend)
    monkeypatch.setattr(orchestrator.CustomRuleRunner, "run_custom_rule", AsyncMock(return_value=signals("ast_grep")))

    async def script(system, task, turn, messages):
        assert task["target_vulnerabilities"] == ["weak_crypto"]
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            return [plan([dict(slice_id="inputs", title="Inputs", target_files=paths,
                               entry_points=[f"{p}:1 request_handler" for p in paths],
                               slice_type="entrypoint_module", priority="P1")])]
        if turn == 0 and task["slice"]["slice_id"] == "inputs":
            return [tool("run_custom_rule", engine="ast_grep", language="python",
                         rule_name="local-rule", rule_content="request_handler($X)")]
        return [submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Reviewed.")]

    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=tmp_path, target_files=targets, exclude_patterns=excludes,
                            target_vulnerabilities=["weak_crypto"], timeout_seconds=0), ScriptedLLM(script),
    )
    assert result.status == "completed", (result.error, result.warnings)
    assert resources[0].spec.exclude_patterns == excludes
    assert result.repo_stats["indexed_files"] == len(sources)
    expected = sources | ({"notes.txt"} if targets and "notes.txt" in targets else set())
    assert {p for s in result.slices for p in s.target_files} == expected
    assert {e for s in result.slices for e in s.entry_points} == {f"{p}:1 request_handler" for p in sources}
    assert {s.file_path for s in result.signals} == sources
    assert result.coverage.signals_total == 3 * len(sources)


def test_pipeline_timeout_defaults_and_validation():
    config = AuditPipelineConfig(project_root=FIXTURE)
    assert config.audit_profile == "deep" and config.timeout_seconds is None and config.agent_timeout_seconds == 1800
    for seconds in (0, None, 0.5):
        assert AuditPipelineConfig(project_root=FIXTURE, timeout_seconds=seconds).timeout_seconds == (seconds or None)
    assert AuditPipelineConfig(project_root=FIXTURE, timeout_seconds="0").timeout_seconds is None
    for invalid in (-1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            AuditPipelineConfig(project_root=FIXTURE, timeout_seconds=invalid)


@pytest.mark.parametrize("mode", ["event", "task", "budget"])
async def test_interruption_closes_all_resources(mode, resources):
    entered, stop = asyncio.Event(), asyncio.Event()
    states = []

    async def sync(state):
        states.append(state)

    async def block(*args):
        entered.set()
        await asyncio.Future()

    service = ScriptedLLM(block)
    running = asyncio.create_task(
        run_standalone_audit(
            AuditPipelineConfig(project_root=FIXTURE, token_budget=1 if mode == "budget" else None),
            service,
            cancel_event=stop,
            on_state_sync=sync,
        )
    )
    if mode == "budget":
        result = await running
        assert result.status == "budget_exhausted" and not service.requests
        assert result.slices and all(s.status == "skipped_budget" for s in result.slices)
        assert result.usage.total_tokens == 0 and result.security_score is None
    else:
        await asyncio.wait_for(entered.wait(), 10)
        if mode == "task":
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        else:
            stop.set()
            assert (await running).status == "cancelled"
        assert states[-1].status == "cancelled" and states[-1].agent_nodes[-1].status == "cancelled"
    assert states[-1].phase == "reporting" and all(b.closed for b in resources)


async def test_custom_taint_and_bounded_variant_expansion(tmp_path, resources, monkeypatch):
    (tmp_path / "main.py").write_text("def external_handler(value):\n    return value\n")
    for i in range(35):
        (tmp_path / f"item_{i}.py").write_text("def normalize(value):\n    return value\n")
    seed = make_signal("joern", "custom_boundary", "main.py", 2, 2, "Review boundary", "medium")
    built = TaintBackendResult(backend="joern", available=True, built=True)
    custom = built.model_copy(deep=True)
    custom.add_path(
        [
            {
                "file_path": "main.py",
                "line": 1,
                "symbol": "external_handler",
                "code": "def external_handler(value):",
            },
            {
                "file_path": "main.py",
                "line": 2,
                "symbol": "external_handler",
                "code": "return value",
            },
        ],
        seed,
    )
    backend = AsyncMock()
    backend.build.return_value = built
    backend.run_taint_analysis.side_effect = [built, custom]
    monkeypatch.setattr(
        orchestrator, "create_taint_backend", lambda mode: backend if mode == "deep_joern" else None
    )
    # Image selection stays offline. Exercise the actual runner/tool/blackboard custom-rule handoff.
    from app.services.audit_engine.sandbox import SandboxImageSelection, SandboxProfile
    from app.services.audit_engine.sast import CustomRuleRunner

    monkeypatch.setattr(
        orchestrator.SandboxImageRouter,
        "route",
        lambda self, langs, mode: SandboxImageSelection(SandboxProfile.BASE),
    )
    matches = [
        make_signal("ast_grep", "boundary", f"item_{i}.py", 2, 2, "Review similar helper", "medium")
        for i in range(35)
    ]
    second_match = make_signal(
        "ast_grep", "second-boundary", "item_0.py", 2, 2, "Second observation", "low"
    )
    custom_scan = AsyncMock(side_effect=[matches, [second_match]])
    monkeypatch.setattr(CustomRuleRunner, "run_custom_rule", custom_scan)

    async def script(system, task, turn, messages):
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            return [plan(spec=SPEC)]
        if task["slice"]["slice_type"] != "variant_expansion" and turn == 0:
            assert task["slice"]["priority"] == "P0"
            assert "main.py:1 external_handler" in task["signals"][0]["message"]
            return [
                tool(
                    "run_custom_rule",
                    engine="ast_grep",
                    language="python",
                    rule_name=rule_name,
                    rule_content="normalize($VALUE)",
                )
                for rule_name in ("boundary", "second-boundary")
            ]
        if isinstance(task["signals"], dict) and turn == 0:
            return [
                tool("read_artifact", artifact_id=task["signals"]["artifact_id"], limit_lines=15)
            ]
        if isinstance(task["signals"], dict):
            assert "signal_id" in messages[-1]["content"]
        return [
            submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Checked matches.")
        ]

    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=tmp_path, engine_mode="deep_joern"), ScriptedLLM(script)
    )
    assert result.status == "completed", (result.error, result.warnings)
    backend.build.assert_awaited_once_with(resources[0], ["python"])
    assert backend.run_taint_analysis.await_count == 2
    spec = backend.run_taint_analysis.await_args.args[1]
    assert spec.sources[0].method_pattern == "list_by_department"
    assert spec.sinks[0].name == "run_report_query"
    assert custom_scan.await_count == 2
    variants = [s for s in result.slices if s.slice_type == "variant_expansion"]
    assert [s.status for s in variants] == ["completed"] * 4
    assert sorted(len(s.target_files) for s in variants) == [5, 10, 10, 10]
    assert len({p for s in variants for p in s.target_files}) == 35
    assert result.coverage.signals_total == 37
    (first_owner,) = [s for s in variants if "item_0.py" in s.target_files]
    assert {matches[0].signal_id, second_match.signal_id}.issubset(first_owner.signal_ids)
    for node in result.agent_nodes:
        if node.depth == 2:
            assert node.parent_agent_id == result.slices[0].assigned_agent_id
    assert sum(n.depth == 2 for n in result.agent_nodes) == len(variants)


async def test_cancellation_after_slice_write_preserves_completion(resources, monkeypatch):
    from app.services.audit_engine.tools.submissions import SubmitArtifactTool

    cancel = asyncio.Event()
    complete = SubmitArtifactTool._complete

    async def interrupted(tool, payload):
        await complete(tool, payload)
        cancel.set()
        await asyncio.Future()

    monkeypatch.setattr(SubmitArtifactTool, "_complete", interrupted)
    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=FIXTURE), ScriptedLLM(golden_script), cancel_event=cancel
    )
    assert result.status == "cancelled" and result.coverage.slices_completed == 1
    assert result.slices[0].findings_count == len(result.findings) == 2


async def test_partial_critic_review_preserves_unreviewed_finding(resources):
    async def script(system, task, turn, messages):
        if system == prompts.CRITIC_SYSTEM_PROMPT:
            if turn == 0:
                return [review("safe-id", "rejected_fp")]
            raise TimeoutError("Critic deadline expired")
        return await golden_script(system, task, turn, messages)

    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=FIXTURE), ScriptedLLM(script)
    )
    assert result.status == "partial" and result.security_score is None
    assert {f.finding_id: f.critic_verdict for f in result.findings} == {
        "safe-id": "rejected_fp",
        "department": None,
    }
    assert all(n.role != "verifier" for n in result.agent_nodes)
    assert result.coverage.findings_confirmed == 0


@pytest.mark.parametrize(("failures", "error", "attempts", "status"), [
    (1, "stream disconnected", 2, "completed"), (3, "stream disconnected", 2, "partial"),
    (1, "provider returned 403", 1, "partial"),
])
async def test_hunter_retries_once_from_the_failed_turn(failures, error, attempts, status):
    turns, records = [], []
    async def script(system, task, turn, messages):
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            return [plan()]
        turns.append(turn)
        if turn == 0:
            return [tool("read_code", file_path=DB)]
        if len(turns) - 1 <= failures:
            raise ConnectionError(error)
        return [submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Reviewed.")]

    async def save(record):
        records.append(record)
    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=FIXTURE, target_files=[DB], use_sandbox=False, max_auto_retries=3),
        ScriptedLLM(script), on_checkpoint=save,
    )
    assert turns == [0] + [1] * attempts
    assert result.status == status
    assert sum("自动断点重试" in w for w in result.warnings) == attempts - 1
    assert len([n for n in result.agent_nodes if n.role == "hunter"]) == 1
    assert any(r["checkpoint_type"] == "error" and r["agent_type"] == "hunter" for r in records)


async def test_iteration_retry_grants_four_turns_and_requests_submission():
    turns = []
    async def script(system, task, turn, messages):
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            return [plan()]
        turns.append(turn)
        if turn == 47:
            assert "Only 3 iterations remain" in messages[-1]["content"]
        if turn == 50:
            assert "evidence already gathered" in messages[-1]["content"]
        return [tool("read_code", file_path=DB, start_line=turn + 1, end_line=turn + 1)]
    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=FIXTURE, target_files=[DB], audit_profile="quick", use_sandbox=False),
        ScriptedLLM(script),
    )
    assert turns == list(range(54))
    assert result.status == "partial" and result.agent_nodes[-1].status == "max_iterations"


@pytest.mark.parametrize("cap", [None, 4])
async def test_resume_reopens_outstanding_slices_up_to_explicit_cap(cap):
    items = [("done", "completed", "P0"), ("retry", "failed", "P1"), ("interrupted", "running", "P1"),
             ("deferred", "skipped_budget", "P2"), ("next", "skipped_budget", "P0")]
    board = {"task_id": "resume-cap", "slices": {
        key: {"slice_id": key, "title": key, "status": status, "priority": priority,
              "slice_type": "entrypoint_module", "target_files": [DB]} for key, status, priority in items}}
    config = AuditPipelineConfig(task_id=board["task_id"], project_root=FIXTURE, audit_profile="quick",
        use_sandbox=False, resume_state={"version": 2, "blackboard": board,
                                        "architect_completed": True, "baseline_completed": True})
    async def script(system, task, turn, messages):
        return [submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Done.")]
    llm = ScriptedLLM(script)
    pipeline = orchestrator.AuditOrchestrator(config, llm)
    pipeline.slicer = RiskWeightedSlicer(max_slices=cap)
    result = await pipeline.run()
    expected = {"retry", "interrupted", "next"}
    if cap is None:
        expected.add("deferred")
    assert result.status == "completed" and result.coverage.slices_completed == 1 + len(expected)
    assert {task["slice"]["slice_id"] for _, task, _, _ in llm.requests} == expected
    assert result.coverage.slices_skipped_budget == len(items) - result.coverage.slices_completed


async def test_resume_interrupted_hunt_keeps_completed_slices_reviews_and_score(tmp_path, resources):
    shutil.copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    (tmp_path / "followup.py").write_text("def review(value):\n    return value\n")
    records = []
    async def save(record):
        records.append(record)
    config = AuditPipelineConfig(project_root=tmp_path, max_concurrency=1, max_auto_retries=0)
    async def first(system, task, turn, messages):
        if system == prompts.ARCHITECT_SYSTEM_PROMPT and turn == 2:
            actions = await golden_script(system, task, turn, messages)
            actions[0][1]["payload"]["slices"].append(dict(slice_id="followup", title="Follow up",
                slice_type="entrypoint_module", priority="P1", target_files=["followup.py"]))
            return actions
        if task.get("slice", {}).get("slice_id") == "followup":
            if turn == 0:
                return [tool("read_code", file_path="followup.py", mode="lines")]
            raise ConnectionError("interrupted after reading")
        return await golden_script(system, task, turn, messages)

    partial = await run_standalone_audit(config, ScriptedLLM(first), on_checkpoint=save)
    assert partial.status == "partial" and partial.coverage.slices_completed == 1
    assert partial.coverage.findings_confirmed == partial.coverage.findings_rejected_fp == 1
    assert {"baseline_complete", "architect_complete", "critic_batch", "verify_finding",
            "slice:followup", "slice:reports"} <= {r["checkpoint_name"] for r in records}
    state = records[-1]["state_data"]
    assert set(state["slice_checkpoints"]) == {"followup"}
    for record in records:
        ckpt = record["state_data"]
        if record["agent_id"] == "orchestrator":
            for node in ckpt["nodes"].values():
                if node["status"] == "completed" or node["slice_id"]:
                    assert "context" not in node["checkpoint_state"]
        elif record["checkpoint_type"] == "completed":
            assert not {"context", "state", "budget", "shared_artifacts"}.intersection(ckpt)
        else:
            assert all(call["agent_id"] == record["agent_id"] for call in ckpt["budget"]["calls"].values())
    stop = asyncio.Event()
    async def interrupt(system, task, turn, messages):
        assert task["slice"]["slice_id"] == "followup" and turn == 1
        stop.set()
        await asyncio.Future()
    interrupted = await run_standalone_audit(config.model_copy(update={"resume_state": state}),
        ScriptedLLM(interrupt), cancel_event=stop, on_checkpoint=save)
    assert interrupted.status == "cancelled" and records[-1]["checkpoint_type"] == "cancelled"
    assert records[-1]["state_data"]["slice_checkpoints"]["followup"]["state"]["tool_calls"] == 1

    async def finish(system, task, turn, messages):
        assert task["slice"]["slice_id"] == "followup" and turn == 1
        assert "return value" in messages[-1]["content"]
        return [submit("slice_complete", slice_id="followup", summary="Reviewed.")]
    llm = ScriptedLLM(finish)
    result = await run_standalone_audit(config.model_copy(update={"resume_state": records[-1]["state_data"]}),
                                        llm, on_checkpoint=save)
    assert len(llm.requests) == 1
    assert result.status == "completed" and result.security_score == 85
    assert result.coverage.slices_completed == 2 and result.coverage.findings_confirmed == 1
    assert result.usage.total_tokens == interrupted.usage.total_tokens + 16
    assert {n.agent_id for n in result.agent_nodes} == {n.agent_id for n in partial.agent_nodes}
    assert len(resources) == 3 and all(not box.commands for box in resources[1:])


async def test_resumed_successors_supersede_only_fully_covered_attempts(resources):
    nodes = {}
    for aid, role, status, slice_id, ids in [
        ("old-hunt", "hunter", "budget_exhausted", "reports", []),
        ("other-hunt", "hunter", "failed", "unrelated", []),
        ("old-critic", "critic", "max_iterations", None, ["department", "safe-id"]),
        ("unfinished-critic", "critic", "failed", None, ["department", "outstanding"]),
        ("old-verifier", "verifier", "cancelled", None, ["department"]),
        ("other-verifier", "verifier", "failed", None, ["safe-id"]),
    ]:
        nodes[aid] = dict(agent_id=aid, name=aid, role=role, status=status, slice_id=slice_id,
                          parent_agent_id="orchestrator", checkpoint_state={"finding_ids": ids})
    config = AuditPipelineConfig(project_root=FIXTURE, task_id="retry", max_concurrency=1,
                                 resume_state={"blackboard": {"task_id": "retry"}, "nodes": nodes})
    sync = AsyncMock()
    result = await run_standalone_audit(config, ScriptedLLM(golden_script), on_state_sync=sync)
    assert result.status == "completed"
    statuses = {n.agent_id: n.status for n in result.agent_nodes}
    assert all(statuses[aid] == "superseded" for aid in ("old-hunt", "old-critic", "old-verifier"))
    assert all(statuses[aid] == "failed" for aid in ("other-hunt", "unfinished-critic", "other-verifier"))
    critic_states = [call.args[0] for call in sync.await_args_list if call.args[0].phase == "critic"]
    assert [next(n for n in s.agent_nodes if n.agent_id == "old-critic").status for s in critic_states] == [
        "max_iterations", "superseded",
    ]


async def test_sandbox_start_failure_uses_index_only(resources, monkeypatch):
    monkeypatch.setattr(
        ScanSandbox, "start", AsyncMock(side_effect=DockerException("daemon offline"))
    )

    async def script(system, task, turn, messages):
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            if turn == 0:
                return [tool("code_search", query="QueryBuilder")]
            assert "QueryBuilder" in messages[-1]["content"]
            return [plan()]
        return [
            submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Reviewed source.")
        ]

    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=FIXTURE), ScriptedLLM(script)
    )
    assert result.status == "completed" and result.repo_stats["indexed_files"] == 3
    assert result.coverage.slices_completed and any("daemon offline" in w for w in result.warnings)
    assert resources[0].closed and not resources[0].commands


def test_candidate_test_files_rank_stem_then_module_and_limit_results():
    tests = [PurePosixPath(path) for path in (
        "services/auth/session.test.js", "tests/test_session.py", "tests/test_session_expiry.py",
        "tests/auth/test_permissions.py", "tests/test_auth.py", "tests/unrelated/test_images.py",
        "services/auth/tests/test_lifetime.py",
    )]
    matches = orchestrator._candidate_test_files("services/auth/session.ts", tests)
    assert matches[:3] == ["services/auth/session.test.js", "tests/test_session.py", "tests/test_session_expiry.py"]
    assert len(matches) == 5 and "tests/unrelated/test_images.py" not in matches
    assert orchestrator._candidate_test_files("storage/parser.py", tests) == []
    rejected = ["services/auth/session.test" + suffix for suffix in (".tsx", ".ts", ".jsx", ".java")]
    rejected += ["components/debug/session.test.js", "components/debug/SessionTest.js",
                 "services/auth/session.py", "tests_fixtures/auth/session.js", "services/auth/session.test.fixture.js"]
    assert orchestrator._candidate_test_files("services/auth/session.ts", list(map(PurePosixPath, rejected))) == []
    for path in ("tests/session.cjs", "services/auth/session.spec.mjs"):
        assert orchestrator._candidate_test_files("services/auth/session.ts", [PurePosixPath(path)]) == [path]


async def test_legacy_pending_hunter_submission_resumes_once_with_the_same_agent(tmp_path):
    (tmp_path / "main.py").write_text("def handler():\n    pass\n")
    records = []
    async def save(record):
        records.append(record)
    async def script(system, task, turn, messages):
        if system == prompts.ARCHITECT_SYSTEM_PROMPT:
            return [plan()]
        return [submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Reviewed.")]
    config = AuditPipelineConfig(project_root=tmp_path, target_files=["main.py"], use_sandbox=False)
    original = await run_standalone_audit(config, ScriptedLLM(script), on_checkpoint=save)
    assert original.status == "completed"
    state = next(r["state_data"] for r in records if r["checkpoint_name"] == "architect_complete")
    pending = next(r["state_data"] for r in records if r["agent_type"] == "hunter" and r["checkpoint_type"] == "turn")
    ckpt = json.loads(json.dumps(pending))
    call = ckpt["state"]["pending"][0]
    call["function"] = {"name": "submit_artifact", "arguments": json.dumps({
        "artifact_type": "slice_complete", "payload": json.loads(call["function"]["arguments"]),
    })}
    ckpt["context"]["messages"][0]["content"] = "Use the legacy submit_artifact tool."
    ckpt["context"]["messages"][-1]["tool_calls"] = [call]
    state["slice_checkpoints"][ckpt["slice_id"]] = ckpt
    state["nodes"][ckpt["agent_id"]] = dict(agent_id=ckpt["agent_id"], parent_agent_id="orchestrator", depth=1,
                                            name="Hunter", role="hunter", slice_id=ckpt["slice_id"], checkpoint_state=ckpt)
    restored = ScriptedLLM(script)
    resumed = await run_standalone_audit(config.model_copy(update={"resume_state": state}), restored)
    assert resumed.status == "completed" and not restored.requests
    hunter, = (n for n in resumed.agent_nodes if n.role == "hunter")
    assert hunter.agent_id == ckpt["agent_id"] and hunter.tool_calls == 1
    assert resumed.usage == original.usage and resumed.slices[0].status == "completed"


async def test_existing_regression_test_evidence_is_observed(tmp_path, resources, monkeypatch):
    shutil.copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    test_path = "tests/test_query_builder.py"
    (tmp_path / "tests").mkdir()
    (tmp_path / test_path).write_text(
        "from db.query_builder import QueryBuilder\n\n"
        "def test_empty_department():\n    assert QueryBuilder().run_report_query('sales', 'ASC') == []\n"
    )
    original_exec = ScanSandbox.exec

    async def execute(self, cmd, **options):
        if cmd[0] != "python3":
            return await original_exec(self, cmd, **options)
        assert cmd == [
            "python3",
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            "--",
            f"/workspace/{test_path}",
        ]
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            *cmd[1:-1],
            test_path,
            cwd=self.root,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        return ExecResult(
            exit_code=proc.returncode,
            stdout=stdout.decode(),
            stderr=stderr.decode(),
            duration_ms=1,
            timed_out=False,
            truncated=False,
        )

    monkeypatch.setattr(ScanSandbox, "exec", execute)

    async def script(system, task, turn, messages):
        if system != prompts.VERIFIER_SYSTEM_PROMPT:
            return await golden_script(system, task, turn, messages)
        assert task["sandbox_tests_available"] and task["candidate_test_files"] == [test_path]
        record = dict(
            finding_id="department",
            verification_tier="tier_b_script",
            verification_status="inconclusive",
            remediation_guide="Bind the department value.",
        )
        if turn == 0:
            return [submit("verification_record", **record)]
        if turn == 1:
            assert json.loads(messages[-1]["content"])["error"] == "unsupported_tier"
            return [
                tool("read_code", file_path=test_path),
                tool("sandbox_exec", test_path=test_path),
            ]
        assert "1 passed" in messages[-1]["content"]
        return [submit("verification_record", **record)]

    result = await run_standalone_audit(
        AuditPipelineConfig(project_root=tmp_path), ScriptedLLM(script)
    )
    assert result.status == "completed", (result.error, result.warnings)
    (observed,) = [f for f in result.findings if f.verification_tier == "tier_b_script"]
    assert test_path in observed.poc_output and "1 passed" in observed.poc_output
    assert (
        observed.verification_status == "inconclusive" and result.coverage.findings_confirmed == 0
    )


async def test_old_verifier_checkpoint_uses_current_test_inventory(resources):
    config = AuditPipelineConfig(project_root=FIXTURE, verification_level="static", max_auto_retries=0)
    records = []
    async def save(record):
        records.append(record)
    async def interrupt(system, task, turn, messages):
        if system == prompts.VERIFIER_SYSTEM_PROMPT:
            raise ConnectionError("interrupted verifier")
        return await golden_script(system, task, turn, messages)
    partial = await run_standalone_audit(config, ScriptedLLM(interrupt), on_checkpoint=save)
    assert partial.status == "partial"
    state = records[-1]["state_data"]
    verifier = next(n for n in state["nodes"].values() if n["role"] == "verifier")
    saved = verifier["checkpoint_state"]["context"]["messages"]
    saved[0]["content"] = "Previous verifier instructions."
    assignment = json.loads(saved[1]["content"])
    del assignment["candidate_test_files"]
    assignment["sandbox_tests_available"] = True
    saved[1]["content"] = json.dumps(assignment)

    async def resume(system, task, turn, messages):
        assert system == prompts.VERIFIER_SYSTEM_PROMPT
        assert task["candidate_test_files"] == [] and not task["sandbox_tests_available"]
        return await golden_script(system, task, turn, messages)
    result = await run_standalone_audit(config.model_copy(update={"resume_state": state}), ScriptedLLM(resume))
    assert result.status == "completed" and result.coverage.findings_confirmed == 1


async def test_transient_sibling_reservation_waits_without_double_billing():
    entered, release = asyncio.Event(), asyncio.Event()
    messages = [{"role": "user", "content": "Review source."}]

    class Service(ScriptedLLM):
        async def chat_completion_stream(self, messages, **options):
            self.requests.append(options)
            entered.set()
            await release.wait()
            yield {
                "type": "done",
                "content": "Done",
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            }

    service = Service(None)
    prompt = TokenEstimator.estimate_messages_tokens(messages, service.config.model, None)
    budget = AuditTokenBudget(prompt + 128)
    gateway = AuditGateway(service, budget)

    async def run(agent):
        return [chunk async for chunk in gateway.stream(ModelRole.HUNTER, agent, messages)]

    first = asyncio.create_task(run("a"))
    await entered.wait()
    second = asyncio.create_task(run("b"))
    await asyncio.sleep(0)
    assert not second.done() and len(service.requests) == 1
    release.set()
    await asyncio.gather(first, second)
    assert len(service.requests) == 2 and budget.usage.total_tokens == 8
    assert not budget.cost_known and not budget.has_observed_cost and budget.in_flight == 0


async def test_same_file_critics_serialize_with_fresh_verdicts_and_preserve_partial_cost(tmp_path):
    (tmp_path / "app.py").write_text(
        "def handler(user_input):\n    return eval(user_input)\n", encoding="utf-8"
    )
    active_same_file = 0
    max_overlap = 0
    seen_related: dict[str, list[dict]] = {}
    turn_counter = {"n": 0}

    class CriticScript(ScriptedLLM):
        async def chat_completion_stream(self, messages, **options):
            nonlocal active_same_file, max_overlap
            task = json.loads(messages[1]["content"])
            system = messages[0]["content"]
            turn_counter["n"] += 1
            # Omit cost_usd on the very last call to simulate 1 unpriced retry among priced calls.
            usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
            if turn_counter["n"] <= 3:
                usage["cost_usd"] = 0.01

            if system == prompts.ARCHITECT_SYSTEM_PROMPT:
                calls = [
                    submit(
                        "architecture_plan",
                        defense_primitives=[],
                        taint_spec={},
                        entry_points=["app.py:1 handler"],
                        slices=[
                            {
                                "slice_id": "s1",
                                "slice_type": "entrypoint_module",
                                "title": "App",
                                "priority": "P0",
                                "target_files": ["app.py"],
                            }
                        ],
                        summary="Mapped app.",
                    )
                ]
            elif system.startswith(prompts._HUNTER[:40]):
                if len(messages) == 2:
                    calls = [
                        tool(
                            "submit_candidate_finding",
                            finding_id="f-a",
                            slice_id="s1",
                            title="Eval injection A",
                            vulnerability_type="code_injection",
                            cwe_id="CWE-94",
                            severity="high",
                            file_path="app.py",
                            line_start=2,
                            line_end=2,
                            symbol_name="handler",
                            summary="Direct eval.",
                            evidence_chain=[
                                {
                                    "step": 1,
                                    "file_path": "app.py",
                                    "line_start": 1,
                                    "line_end": 1,
                                    "symbol": "handler",
                                    "role": "source",
                                    "code_snippet": "def handler(user_input):",
                                    "explanation": "External input.",
                                },
                                {
                                    "step": 2,
                                    "file_path": "app.py",
                                    "line_start": 2,
                                    "line_end": 2,
                                    "symbol": "handler",
                                    "role": "sink",
                                    "code_snippet": "return eval(user_input)",
                                    "explanation": "Passed to eval.",
                                },
                            ],
                        ),
                        tool(
                            "submit_candidate_finding",
                            finding_id="f-b",
                            slice_id="s1",
                            title="Command-like eval B",
                            vulnerability_type="command_injection",
                            cwe_id="CWE-78",
                            severity="high",
                            file_path="app.py",
                            line_start=2,
                            line_end=2,
                            symbol_name="handler",
                            summary="Duplicate eval sink reported under second CWE.",
                            evidence_chain=[
                                {
                                    "step": 1,
                                    "file_path": "app.py",
                                    "line_start": 1,
                                    "line_end": 1,
                                    "symbol": "handler",
                                    "role": "source",
                                    "code_snippet": "def handler(user_input):",
                                    "explanation": "External input.",
                                },
                                {
                                    "step": 2,
                                    "file_path": "app.py",
                                    "line_start": 2,
                                    "line_end": 2,
                                    "symbol": "handler",
                                    "role": "sink",
                                    "code_snippet": "return eval(user_input)",
                                    "explanation": "Passed to eval.",
                                },
                            ],
                        ),
                    ]
                else:
                    calls = [tool("complete_slice", slice_id="s1", summary="Done.")]
            else:
                fid = task["finding_ids"][0]
                active_same_file += 1
                max_overlap = max(max_overlap, active_same_file)
                seen_related[fid] = task["related_candidates"]
                await asyncio.sleep(0.02)
                active_same_file -= 1
                already_accepted = any(r["critic_verdict"] == "accepted" for r in task["related_candidates"])
                calls = [
                    submit(
                        "critic_review",
                        finding_id=fid,
                        verdict="rejected_fp" if already_accepted else "accepted",
                        confidence=0.95,
                        reasoning="Duplicate of accepted sibling." if already_accepted else "Confirmed.",
                        duplicate_of_finding_id="f-a" if already_accepted else None,
                    )
                ]
            raw_calls = calls
            formatted_calls = [
                {
                    "id": f"call-{turn_counter['n']}-{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for i, (name, args) in enumerate(raw_calls)
            ]
            yield {
                "type": "done",
                "content": "",
                "finish_reason": "tool_calls",
                "tool_calls": formatted_calls,
                "usage": usage,
            }

    config = AuditPipelineConfig(
        project_root=tmp_path, use_sandbox=False, enable_verifier=False, max_concurrency=4
    )
    result = await run_standalone_audit(config, CriticScript(None))
    assert result.status == "completed"
    # Same-file critics must run serially (no concurrent overlap) so f-b sees f-a's accepted verdict.
    assert max_overlap == 1
    assert seen_related["f-a"][0]["critic_verdict"] is None
    assert seen_related["f-b"][0]["critic_verdict"] == "accepted"
    verdicts = {f.finding_id: f.critic_verdict for f in result.findings}
    assert verdicts == {"f-a": "accepted", "f-b": "rejected_fp"}
    # Partial cost reporting (3 priced calls + 1 unpriced call) must retain observed cost ($0.03), not None.
    assert result.usage.cost_usd == pytest.approx(0.03)
