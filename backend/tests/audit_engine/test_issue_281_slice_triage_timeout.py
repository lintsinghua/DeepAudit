"""Unit and end-to-end tests for #281: oversized Architect slices, bulk triage, and stream timeout diagnostics."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest
from app.core.config import settings
from app.services.audit_engine import AuditPipelineConfig, run_standalone_audit
from app.services.audit_engine.agents import orchestrator, prompts
from app.services.audit_engine.agents.assignments import assignment_tools
from app.services.audit_engine.agents.slicer import (
    FILES_PER_SLICE,
    MAX_SIGNALS_PER_SLICE,
    RiskWeightedSlicer,
)
from app.services.audit_engine.blackboard import (
    AuditBlackboard,
    AuditSlice,
    HardGateValidator,
    SastSignal,
)
from app.services.audit_engine.intelligence import CodeIndex, CodeIntelligenceService
from app.services.audit_engine.runtime import (
    AgentConfig,
    AgentRunner,
    LLMGateway,
    ModelRole,
    TaskEventBus,
)
from app.services.audit_engine.runtime.context import ContextManager
from app.services.audit_engine.sandbox import ExecResult
from app.services.audit_engine.tools import AuditToolContext
from app.services.llm.adapters.litellm_adapter import LiteLLMAdapter
from app.services.llm.service import LLMService
from app.services.llm.types import LLMConfig, LLMMessage, LLMProvider, LLMRequest


def _make_signal(file_path: str, idx: int) -> SastSignal:
    return SastSignal(
        signal_id=f"sig-{file_path}-{idx:03d}",
        tool_name="semgrep",
        rule_id="test.rule",
        severity="high",
        file_path=file_path,
        line_start=idx + 1,
        line_end=idx + 1,
        message="Potential issue",
        cwe_id="CWE-89",
        cluster_key=f"CWE-89:{file_path}",
    )


def test_architect_proposal_splits_oversized_signal_bundle(tmp_path):
    """Issue #281: Architect proposing 10 files with 130 signals splits to respect MAX_SIGNALS_PER_SLICE."""
    repo = tmp_path / "repo"
    tools_dir = repo / "src" / "tools"
    tools_dir.mkdir(parents=True)
    files = []
    signals = []
    for file_idx in range(10):
        rel = f"src/tools/tool_{file_idx:02d}.py"
        (repo / rel).write_text(
            f"def handler_{file_idx}(req):\n    return req\n",
            encoding="utf-8",
        )
        files.append(rel)
        for sig_idx in range(13):
            signals.append(_make_signal(rel, sig_idx))

    index = CodeIndex(repo)
    try:
        index.build()
        proposal = AuditSlice(
            slice_id="slice-write-tools",
            slice_type="entrypoint_module",
            title="Token-privileged write tools",
            priority="P0",
            target_files=files,
            entry_points=[
                "sys_file_upload",
                "src/tools/tool_00.py:1 handler_0",
                "src/tools/tool_09.py:1 handler_9",
            ],
        )
        slices = RiskWeightedSlicer().plan(index, signals, proposed=[proposal])
    finally:
        index.close()

    assert len(slices) == 5
    assert len({s.slice_id for s in slices}) == len(slices)
    assert "slice-write-tools" in {s.slice_id for s in slices}
    assert all(len(s.target_files) <= FILES_PER_SLICE for s in slices)
    assert all(len(s.signal_ids) <= MAX_SIGNALS_PER_SLICE for s in slices)
    assert sorted(p for s in slices for p in s.target_files) == sorted(files)
    assert sorted(sid for s in slices for sid in s.signal_ids) == sorted(
        s.signal_id for s in signals
    )
    assert all("sys_file_upload" in s.entry_points for s in slices)
    assert {s.title for s in slices} == {
        f"Token-privileged write tools (part {i}/5)" for i in range(1, 6)
    }
    # Located entrypoint hints stay scoped to the chunk containing that file
    for item in slices:
        if "src/tools/tool_00.py" in item.target_files:
            assert "src/tools/tool_00.py:1 handler_0" in item.entry_points
        else:
            assert "src/tools/tool_00.py:1 handler_0" not in item.entry_points


def test_architect_proposal_within_limits_is_preserved_unchanged(tmp_path):
    """Small architect proposals keep their original slice_id and title without splitting."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (repo / "b.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    signals = [_make_signal("a.py", 1), _make_signal("b.py", 2)]

    index = CodeIndex(repo)
    try:
        index.build()
        proposal = AuditSlice(
            slice_id="slice-small",
            slice_type="entrypoint_module",
            title="Small review",
            priority="P1",
            target_files=["a.py", "b.py"],
            entry_points=["custom_entry"],
        )
        slices = RiskWeightedSlicer().plan(index, signals, proposed=[proposal])
    finally:
        index.close()

    assert len(slices) == 1
    assert slices[0].slice_id == "slice-small"
    assert slices[0].title == "Small review"
    assert slices[0].target_files == ["a.py", "b.py"]
    assert len(slices[0].signal_ids) == 2


async def test_complete_slice_default_triage_status_bulk_triages_pending_assigned_signals(tmp_path):
    """complete_slice(default_triage_status=...) triages remaining pending signals without overwriting exceptions."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def f():\n    pass\n", encoding="utf-8")
    index = CodeIndex(repo)
    try:
        index.build()
        board = AuditBlackboard("task-281", tmp_path / "board")
        assigned_signals = [_make_signal("app.py", i) for i in range(5)]
        already_triaged = assigned_signals[0].model_copy(update={"triage_status": "skipped"})
        assigned_signals[0] = already_triaged
        other_slice_signal = _make_signal("other.py", 99)

        for sig in (*assigned_signals, other_slice_signal):
            await board.add_signal(sig)

        slice_ = AuditSlice(
            slice_id="slice-bulk",
            slice_type="entrypoint_module",
            priority="P0",
            title="Bulk triage slice",
            target_files=["app.py"],
            signal_ids=[s.signal_id for s in assigned_signals],
            assigned_agent_id="hunter-1",
        )
        await board.add_slice(slice_)

        ctx = AuditToolContext(
            task_id="task-281",
            agent_id="hunter-1",
            role="hunter",
            project_root=repo,
            intelligence=CodeIntelligenceService(index, None),
            blackboard=board,
            hard_gate=HardGateValidator(repo),
        )
        tools = {
            t.name: t
            for t in assignment_tools(
                ctx, slice_, [], allow_sandbox=False, context=ContextManager("sys", "user")
            )
        }
        finish = tools["complete_slice"]

        # Disallow bulk "confirmed" or "pending"
        invalid = await finish.run(
            {
                "slice_id": "slice-bulk",
                "summary": "Invalid bulk status",
                "default_triage_status": "confirmed",
            }
        )
        assert invalid.is_error

        # Bulk-triage remaining pending assigned signals as false_positive, keeping explicit override
        explicit_id = assigned_signals[1].signal_id
        result = await finish.run(
            {
                "slice_id": "slice-bulk",
                "summary": "Reviewed all signals.",
                "triaged_signals": [{"signal_id": explicit_id, "triage_status": "confirmed"}],
                "default_triage_status": "false_positive",
            }
        )
        assert not result.is_error and result.terminal

        snapshot = await board.to_snapshot()
        assert snapshot["signals"][assigned_signals[0].signal_id]["triage_status"] == "skipped"
        assert snapshot["signals"][explicit_id]["triage_status"] == "confirmed"
        for sig in assigned_signals[2:]:
            assert snapshot["signals"][sig.signal_id]["triage_status"] == "false_positive"
        # Unrelated slice signal remains untouched
        assert snapshot["signals"][other_slice_signal.signal_id]["triage_status"] == "pending"
    finally:
        index.close()


async def test_e2e_pipeline_splits_130_signal_architect_slice_and_bulk_triages(
    tmp_path, monkeypatch
):
    """End-to-end 6-phase audit reproducing #281: 130 signals in one Architect slice split and bulk-triaged cleanly."""
    repo = tmp_path / "repo"
    tools_dir = repo / "src" / "tools"
    tools_dir.mkdir(parents=True)
    files = []
    signal_lines = [
        10 * k for k in range(1, 14)
    ]  # 13 distinct non-overlapping line buckets per file
    for file_idx in range(10):
        rel = f"src/tools/tool_{file_idx:02d}.py"
        body = [f"def handler_{file_idx}(req):"]
        for line_no in range(2, 136):
            if line_no in signal_lines:
                body.append(f"    v_{line_no} = req.get('k_{line_no}')")
            else:
                body.append("    pass")
        body.append("    return req")
        (repo / rel).write_text("\n".join(body) + "\n", encoding="utf-8")
        files.append(rel)

    class ManySignalSandbox:
        def __init__(self, spec):
            self.spec = spec
            self.work: dict[str, bytes] = {}
            self.root = repo

        async def start(self, project_root):
            self.root = Path(project_root)

        async def close(self):
            return None

        async def write_work_file(self, path, value):
            self.work[path] = value.encode()

        async def read_work_file(self, path):
            return self.work[path]

        async def exec(self, cmd, **options):
            if cmd[:2] == ["rg", "--files"]:
                out = "\0".join(sorted(files)) + "\0"
                return ExecResult(
                    exit_code=0,
                    stdout=out,
                    stderr="",
                    duration_ms=1,
                    timed_out=False,
                    truncated=False,
                )
            if cmd[0] == "find":
                return ExecResult(
                    exit_code=1,
                    stdout="",
                    stderr="",
                    duration_ms=1,
                    timed_out=False,
                    truncated=False,
                )
            if cmd[0] == "bandit":
                results = [
                    {
                        "filename": f"/workspace/{rel}",
                        "line_number": line_no,
                        "line_range": [line_no],
                        "test_id": "B105",
                        "issue_severity": "MEDIUM",
                        "issue_text": f"Signal {line_no} in {rel}",
                        "issue_cwe": {"id": 89},
                        "code": f"v_{line_no} = req.get('k_{line_no}')",
                    }
                    for rel in files
                    for line_no in signal_lines
                ]
                return ExecResult(
                    exit_code=1,
                    stdout=json.dumps({"results": results}),
                    stderr="",
                    duration_ms=1,
                    timed_out=False,
                    truncated=False,
                )
            return ExecResult(
                exit_code=0,
                stdout="[]",
                stderr="",
                duration_ms=1,
                timed_out=False,
                truncated=False,
            )

    hunter_slice_ids: list[str] = []

    class BulkTriageLLM(LLMService):
        def __init__(self):
            super().__init__()
            self._config = LLMConfig(LLMProvider.OPENAI, "unused", "gpt-4", max_tokens=256)

        async def chat_completion_stream(self, messages, **options):
            system = messages[0]["content"]
            task = json.loads(messages[1]["content"])
            if system == prompts.ARCHITECT_SYSTEM_PROMPT:
                calls = [
                    {
                        "id": "call-arch-0",
                        "type": "function",
                        "function": {
                            "name": "submit_artifact",
                            "arguments": json.dumps(
                                {
                                    "artifact_type": "architecture_plan",
                                    "payload": {
                                        "defense_primitives": [],
                                        "taint_spec": {},
                                        "entry_points": ["sys_file_upload"],
                                        "slices": [
                                            {
                                                "slice_id": "slice-write-tools",
                                                "slice_type": "entrypoint_module",
                                                "title": "Token-privileged write tools",
                                                "priority": "P0",
                                                "target_files": files,
                                                "entry_points": ["sys_file_upload"],
                                            }
                                        ],
                                        "summary": "Grouped write tools.",
                                    },
                                }
                            ),
                        },
                    }
                ]
            else:
                assert system in prompts.HUNTER_SYSTEM_PROMPTS.values()
                hunter_slice_ids.append(task["slice"]["slice_id"])
                calls = [
                    {
                        "id": f"call-hunt-{task['slice']['slice_id']}",
                        "type": "function",
                        "function": {
                            "name": "complete_slice",
                            "arguments": json.dumps(
                                {
                                    "slice_id": task["slice"]["slice_id"],
                                    "summary": "All signals reviewed as false positives.",
                                    "default_triage_status": "false_positive",
                                }
                            ),
                        },
                    }
                ]
            yield {
                "type": "done",
                "content": "",
                "finish_reason": "tool_calls",
                "tool_calls": calls,
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "cached_tokens": 0,
                    "cost_usd": 0.001,
                },
            }

    monkeypatch.setattr(orchestrator, "PersistentSandbox", ManySignalSandbox)

    config = AuditPipelineConfig(project_root=repo, max_concurrency=4)
    result = await run_standalone_audit(config, BulkTriageLLM())

    assert result.status == "completed", (result.error, result.warnings)
    assert len(result.slices) == 5
    assert set(hunter_slice_ids) == {s.slice_id for s in result.slices}
    assert all(len(s.signal_ids) <= MAX_SIGNALS_PER_SLICE for s in result.slices)
    assert sum(len(s.signal_ids) for s in result.slices) == 130
    assert result.coverage.slices_total == 5
    assert result.coverage.slices_completed == 5
    assert result.coverage.signals_total == 130
    assert result.coverage.signals_triaged == 130
    assert len(result.signals) == 130
    assert all(sig.triage_status == "false_positive" for sig in result.signals)


@pytest.mark.parametrize(
    ("stage", "expected_stage", "expected_limit"),
    [
        ("first", "first_token", "0.02s"),
        ("reasoning_gap", "stream", "0.03s"),
    ],
)
async def test_e2e_stream_timeout_diagnostics_propagate_through_agent_runner(
    monkeypatch, caplog, stage, expected_stage, expected_limit
):
    """End-to-end: LiteLLMAdapter -> LLMService -> LLMGateway -> AgentRunner reports exact timeout stage."""
    import litellm

    monkeypatch.setattr(settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", True)
    cfg = replace(
        LLMConfig(
            LLMProvider.OPENAI_COMPATIBLE,
            "local-key",
            "Qwen4-35B-A3B",
            "http://127.0.0.1:8080/v1",
        ),
        llm_first_token_timeout=0.02,
        llm_stream_timeout=0.03,
    )
    adapter = LiteLLMAdapter(cfg)
    closed = []

    async def stream():
        try:
            if stage == "reasoning_gap":
                yield {
                    "choices": [
                        {"delta": {"reasoning_content": "Alright, now let's write complete_slice."}}
                    ]
                }
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    async def complete(**kwargs):
        return stream()

    monkeypatch.setattr(litellm, "acompletion", complete)
    monkeypatch.setattr(adapter, "_request_client", lambda: None)

    service = LLMService()
    service._config = cfg
    service.adapter_factory = lambda _cfg: adapter

    bus = TaskEventBus("task-timeout-281")
    runner = AgentRunner(
        AgentConfig(
            agent_id="hunter-4",
            task_id="task-timeout-281",
            role=ModelRole.HUNTER,
            name="Hunter 4",
            system_prompt="Hunt.",
        ),
        LLMGateway(service),
        bus,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.llm.adapters.litellm_adapter"):
        direct_events = [
            event
            async for event in adapter.stream_complete(LLMRequest([LLMMessage("user", "audit")]))
        ]
        run_result = await runner.run("Audit slice.")

    err = direct_events[-1]
    assert err["type"] == "error"
    assert err["error_type"] == "timeout"
    assert err["timeout_stage"] == expected_stage
    assert expected_limit in err["error"]
    assert "等待模型输出超时" in err["user_message"]
    assert expected_limit in err["user_message"]
    assert run_result.status == "failed"
    assert run_result.error and "等待模型输出超时" in run_result.error
    assert expected_limit in run_result.error
    assert run_result.checkpoint["state"]["retryable"] is True
    assert len(closed) == 2
    assert any(expected_stage in rec.message for rec in caplog.records)
