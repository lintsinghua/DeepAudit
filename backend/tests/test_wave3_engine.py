"""Regression coverage for source-bound checkpoints, worker fencing and off-loop I/O."""

import asyncio
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.models import agent_task as tables
from app.models.audit import AuditTask
from app.models.project import Project
from app.models.user import User
from app.services.audit_engine import AuditPipelineConfig, persistence, run_standalone_audit, workspace_loader
from app.services.audit_engine.agents.slicer import RiskWeightedSlicer, _coalesce
from app.services.audit_engine.blackboard import AuditBlackboard, AuditSlice, HardGateValidator
from app.services.audit_engine.intelligence import CodeIndex, CodeIntelligenceService
from app.services.audit_engine.pipeline import AuditCoverage, AuditPipelineResult, AuditUsage
from app.services.audit_engine.runtime import RuntimeEvent
from app.services.audit_engine.sandbox import PersistentSandbox
from app.services.audit_engine.sandbox import _exec_supervisor as supervisor
from app.services.audit_engine.sast.normalizer import deduplicate_signals, normalize_osv
from app.services.audit_engine.tools.registry import AuditToolContext
from app.services.audit_engine.tools.submissions import FindingInput, SubmitArtifactTool
from app.services.llm import LLMConfig, LLMError, LLMMessage, LLMProvider, LLMRequest
from app.services.llm.adapters import LiteLLMAdapter
from audit_engine.test_pipeline import ScriptedLLM, plan, submit


@pytest.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'audit.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id="user", email="user@example.test", hashed_password="x"))
        db.add(Project(id="repo", name="Repo", source_type="zip", owner_id="user"))
        db.add(tables.AgentTask(id="task", project_id="repo", created_by="user", engine_version="v2"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


def snapshot(notes=None, status="running"):
    return AuditPipelineResult(task_id="task", phase="hunting", status=status, repo_stats={}, slices=[], signals=[],
                              findings=[], blackboard_notes=notes or {}, agent_nodes=[], usage=AuditUsage(),
                              coverage=AuditCoverage(), warnings=[])


def slice_for(key):
    return AuditSlice(slice_id=key, slice_type="entrypoint_module", priority="P1", title=key,
                      target_files=[f"{key}.py"])


async def test_fatal_llm_error_stops_queued_slices_without_retry(sessions, tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    slices = [slice_for(f"file_{i}") for i in range(8)]
    for item in slices:
        (root / item.target_files[0]).write_text("def example():\n    return 1\n")

    started = []
    sibling_started, sibling_cancelled = asyncio.Event(), asyncio.Event()

    async def script(system, task, turn, history):
        if "slice" not in task:
            return [plan(s.model_dump() for s in slices)]
        started.append(task["slice"]["slice_id"])
        if len(started) == 1:
            await sibling_started.wait()
            raise LLMError("Request rejected", status_code=401, api_response="API key expired.")
        sibling_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            sibling_cancelled.set()
            raise

    service = ScriptedLLM(script)
    monkeypatch.setattr(persistence, "LLMService", lambda user_config: service)
    monkeypatch.setattr(PersistentSandbox, "start", AsyncMock(side_effect=OSError("source index only")))
    async with sessions() as db:
        task = await db.get(tables.AgentTask, "task")
        task.max_concurrency = 2
        await db.commit()

    loader = AsyncMock(return_value=(root, "a" * 64))
    async with asyncio.timeout(10):
        await persistence.run_v2_task_worker("task", sessions, workspace_loader=loader)
    loader.assert_awaited_once()
    assert len(started) == 2 and sibling_cancelled.is_set()
    async with sessions() as db:
        task = await db.get(tables.AgentTask, "task")
        assert task.status == tables.AgentTaskStatus.FAILED
        assert task.audit_plan["auto_retry_count"] == 0
        assert "401" in task.error_message and "API key expired." in task.error_message
        assert Counter(await db.scalars(select(tables.AuditSlice.status))) == {"failed": 1, "pending": 7}
        events = (await db.scalars(select(tables.AgentEvent).order_by(tables.AgentEvent.sequence))).all()
        assert events[-1].event_type == "error" and events[-1].payload["status"] == "failed"
        assert events[-1].message == task.error_message
        assert all(e.event_type != "task_complete" and "自动断点重试" not in e.message for e in events)


async def test_notes_only_write_changed_rows_and_keep_duplicate_rules(sessions):
    notes = {"function_summaries": {"first": {"version": 1}, "second": {"version": 1}},
             "custom_rules": [{"author_agent_id": key, "payload": {"rule_name": "same"}} for key in ("a", "b")]}
    await persistence.sync_pipeline_state(sessions, "task", snapshot(notes))

    async def stored():
        async with sessions() as db:
            return {(r.note_key, r.author_agent_id): (r.id, r.payload) for r in await db.scalars(
                select(tables.AuditBlackboardNote).where(tables.AuditBlackboardNote.task_id == "task"))}

    before = await stored()
    writes = []
    def record(conn, cursor, sql, params, context, many):
        if "audit_blackboard_notes" in sql and sql.split()[0] in {"INSERT", "DELETE", "UPDATE"}:
            writes.append(sql.split()[0])

    engine = sessions.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        notes["function_summaries"].update(first={"version": 2}, third={"version": 1})
        checkpoint = {"agent_id": "hunter", "agent_name": "Hunter", "agent_type": "hunter",
                      "status": "running", "checkpoint_type": "write_result", "state_data": {},
                      "metadata": {"blackboard_delta": {"function_summaries": {"first": {"version": 2}, "third": {}}}}}
        await persistence.persist_checkpoint(sessions, "task", checkpoint, snapshot=snapshot(notes))
        assert Counter(writes) == {"UPDATE": 1, "INSERT": 1}
        writes.clear()
        await persistence.sync_pipeline_state(sessions, "task", snapshot(notes))
        assert writes == []
    finally:
        event.remove(engine, "before_cursor_execute", record)
    after = await stored()
    assert len(after) == 5 and after["first", None][1] == {"version": 2}
    assert all(after[key][0] == row[0] for key, row in before.items())


async def test_planner_thread_and_incremental_slice_checkpoint_replay(sessions, tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    slices = [slice_for(f"file_{i}") for i in range(19)]
    for item in slices:
        (root / item.target_files[0]).write_text("def example():\n    return 1\n")

    loop_thread = threading.get_ident()
    original = RiskWeightedSlicer.plan
    def checked_plan(self, index, *args, **kwargs):
        assert threading.get_ident() != loop_thread
        assert index._db.in_transaction
        return original(self, index, *args, **kwargs)

    monkeypatch.setattr(RiskWeightedSlicer, "plan", checked_plan)

    async def script(system, task, turn, history):
        if "slice" not in task:
            return [plan(s.model_dump() for s in slices)]
        return [submit("slice_complete", slice_id=task["slice"]["slice_id"], summary="Reviewed.")]

    config = AuditPipelineConfig(task_id="task", project_root=root, use_sandbox=False, max_concurrency=1)
    result = await run_standalone_audit(config, ScriptedLLM(script),
                                        on_checkpoint=lambda record: persistence.persist_checkpoint(sessions, "task", record))
    assert result.status == "completed" and result.coverage.slices_completed == len(slices)
    async with sessions() as db:
        rows = (await db.scalars(select(tables.AgentCheckpoint).where(tables.AgentCheckpoint.agent_id == "orchestrator")
                                 .order_by(tables.AgentCheckpoint.created_at))).all()
    full = [row for row in rows if row.checkpoint_type == "slice"]
    incremental = [row for row in rows if row.checkpoint_type == "slice_state"]
    assert 1 < len(full) < len(incremental) and len(incremental) + len(full) == len(slices)
    assert all("blackboard" not in json.loads(row.state_data) for row in incremental)
    middle = incremental[len(incremental) // 2]
    restored = await persistence.load_resume_state(sessions, "task", middle.id)
    saved = middle.checkpoint_metadata["blackboard_delta"]["slices"]
    key, = saved
    assert restored["blackboard"]["slices"][key] == saved[key]
    completed = {k for k, item in restored["blackboard"]["slices"].items() if item["status"] == "completed"}
    assert 1 < len(completed) < len(slices) and not completed.intersection(restored["slice_checkpoints"])
    resumed = ScriptedLLM(script)
    result = await run_standalone_audit(config.model_copy(update={"resume_state": restored}), resumed)
    assert result.coverage.slices_completed == len(slices)
    assert {r[1]["slice"]["slice_id"] for r in resumed.requests} == {s.slice_id for s in slices} - completed


async def test_parallel_fts_queries_use_independent_readers(tmp_path, monkeypatch):
    (tmp_path / "doc.py").write_text("def lookup_word():\n    return 1\n")
    with CodeIndex(tmp_path) as index:
        index.build()
        service = CodeIntelligenceService(index, None)
        query = CodeIndex.fts_search
        barrier = threading.Barrier(3, timeout=5)
        threads = set()
        loop_thread = threading.get_ident()
        def parallel(reader, *args, **kwargs):
            assert reader._db is not index._db
            threads.add(threading.get_ident())
            barrier.wait()
            return query(reader, *args, **kwargs)
        monkeypatch.setattr(CodeIndex, "fts_search", parallel)
        answers = await asyncio.gather(*(service.code_search("lookup", mode="fts") for _ in range(3)))
        assert len(threads) == 3 and loop_thread not in threads
        assert all([s.name for s in hits] == ["lookup_word"] for hits in answers)


def test_coalescing_signal_capacity_keeps_stable_first_fit():
    slices = []
    for i in range(1200):
        item = slice_for(f"src/file_{i:04d}")
        item.signal_ids = [f"{i}/{j}" for j in range(25 if i < 600 else 4)]
        slices.append(item)
    groups = _coalesce(slices)
    assert [g.target_files for g in groups] == [[slices[i].target_files[0], slices[i + 600].target_files[0]]
                                                 for i in range(600)]
    assert all(len(g.signal_ids) == 29 for g in groups)


def test_coalescing_does_not_scan_every_incompatible_group():
    inspections = 0
    class Signals(list):
        def __len__(self):
            nonlocal inspections
            inspections += 1
            return super().__len__()

    slices = []
    for i in range(800):
        item = slice_for(f"src/file_{i:04d}")
        item.signal_ids = Signals(f"{i}/{j}" for j in range(29 if i < 400 else 4))
        slices.append(item)
    groups = _coalesce(slices)
    assert inspections < 30 * len(slices)
    assert sum(len(group.target_files) for group in groups) == 800


def test_resumed_variant_keeps_identity_progress_and_ownership():
    slicer = RiskWeightedSlicer()
    base = slice_for("entry")
    base.assigned_agent_id = "hunter"
    board = {"custom_rules": [{"author_agent_id": "hunter", "payload": {"rule_name": "check", "signal_ids": ["a", "b"]}}],
             "signals": {key: {"file_path": key + ".py"} for key in ("a", "b")}}
    (_, variant), = slicer.variants(board, [base])
    variant.status, variant.assigned_agent_id, variant.duration_ms, variant.findings_count = "completed", "child", 52, 1
    board["slices"] = {variant.slice_id: variant.model_dump()}
    assert slicer.variants(board, [base, variant]) == [("hunter", variant)]
    board["signals"]["a"]["triage_status"] = "skipped"
    assert not slicer.variants(board, [base, variant])


async def test_changed_zip_restarts_baseline_and_retains_historical_checkpoints(sessions, monkeypatch):
    from app.services import zip_storage

    def archive(line):
        data = BytesIO()
        with ZipFile(data, "w") as out:
            out.writestr("source/file.py", line)
        return data.getvalue()

    zipped = archive("value = 1")
    @asynccontextmanager
    async def attachment(project_id, owner_id):
        assert (project_id, owner_id) == ("repo", "user")
        yield BytesIO(zipped)

    monkeypatch.setattr(zip_storage, "open_project_zip", attachment)
    seen = []
    budget = {"hard_token_cap": None, "calls": {"paid": {"agent_id": "hunter-1", "settled": True,
                                                        "usage": {"total_tokens": 20, "prompt_tokens": 20}}}}
    async def run(config, service, *, on_state_sync, on_checkpoint, **kwargs):
        seen.append(config.resume_state)
        item = slice_for("file")
        item.status = "completed"
        state = snapshot(status="completed")
        state.usage = AuditUsage(total_tokens=20, prompt_tokens=20)
        state.slices, state.coverage = [item], AuditCoverage(slices_total=1, slices_completed=1)
        await on_state_sync(state)
        board = {"task_id": "task", "slices": {"file": item.model_dump()}, "signals": {}, "findings": {}}
        await on_checkpoint({"agent_id": "orchestrator", "agent_name": "Root", "agent_type": "orchestrator",
                             "status": "completed", "checkpoint_type": "final",
                             "state_data": {"version": 2, "nodes": {}, "blackboard": board, "budget": budget,
                                            "baseline_completed": True, "architect_completed": True}})

    monkeypatch.setattr(persistence, "run_standalone_audit", run)
    await persistence.run_v2_task_worker("task", sessions)
    async with sessions() as db:
        old = await db.scalar(select(tables.AgentCheckpoint.id))
        assert (await db.get(tables.AgentTask, "task")).audit_plan["source_fingerprint"] == hashlib.sha256(zipped).hexdigest()
    await persistence.run_v2_task_worker("task", sessions, resume=True)
    assert seen[0] is None and seen[1]["blackboard"]["slices"]["file"]["status"] == "completed"
    async with sessions() as db:
        db.add(tables.AgentFinding(task_id="task", vulnerability_type="observation", title="Old line", severity="info"))
        await db.commit()
    zipped = archive("\nvalue = 2")
    await persistence.run_v2_task_worker("task", sessions, resume=True, checkpoint_id=old)
    assert not seen[2]["baseline_completed"] and not seen[2]["architect_completed"]
    assert not seen[2]["blackboard"]["slices"] and not seen[2]["blackboard"]["findings"]
    assert seen[2]["budget"]["calls"]["paid"]["usage"]["total_tokens"] == 20
    await persistence.run_v2_task_worker("task", sessions, resume=True, checkpoint_id=old)
    assert seen[3]["baseline_completed"] and seen[3]["source_revision"] == seen[2]["source_revision"]
    assert seen[3]["source_fingerprint"] == hashlib.sha256(zipped).hexdigest()
    async with sessions() as db:
        assert await db.get(tables.AgentCheckpoint, old)
        assert not await db.scalar(select(tables.AgentFinding.id))
        assert (await db.get(tables.AgentTask, "task")).audit_plan["source_fingerprint"] == hashlib.sha256(zipped).hexdigest()
        warning, = (await db.scalars(select(tables.AgentEvent.message).where(tables.AgentEvent.event_type == "warning"))).all()
        assert "fingerprint changed" in warning


async def test_hosted_repository_fingerprint_reads_checked_out_git_head(monkeypatch):
    project = Project(source_type="repository", repository_type="github",
                      repository_url="https://github.com/example/project", default_branch="release")
    monkeypatch.setattr(workspace_loader, "validate_git_url", lambda *_: True)
    monkeypatch.setattr(workspace_loader, "git_http_client", Mock(side_effect=AssertionError("Expected Git checkout")))
    staging_id = str(uuid4())

    def clone(args, **kwargs):
        assert args[args.index("--branch") + 1] == "release"
        path = Path(args[-1])
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        (path / ".git" / "HEAD").write_text(head + "\n")
        return subprocess.CompletedProcess(args, 0)

    try:
        for head in ("1" * 40, "a" * 40):
            root, fingerprint = await workspace_loader.load_project_workspace(
                project, "task", workspace_id=staging_id, with_fingerprint=True, git_clone_fn=clone)
            assert Path(root).name == staging_id and fingerprint == head
    finally:
        workspace_loader.cleanup_workspace(staging_id)


async def test_unpinned_legacy_notes_are_rebuilt_on_resume(sessions):
    notes = {"taint_spec": {"sources": [], "sinks": [], "sanitizers": [], "notes": "old source"}}
    await persistence.sync_pipeline_state(sessions, "task", snapshot(notes=notes, status="failed"))
    state = await persistence.load_resume_state(sessions, "task")
    assert state["blackboard"]["taint_spec"] == notes["taint_spec"]
    await persistence._claim_run(sessions, "task", "owner", resume=True, scheduled=False)
    clean, warning = await persistence._pin_source(sessions, "task", "owner", "a" * 40, state)
    assert "no source fingerprint" in warning and "taint_spec" not in clean["blackboard"]
    assert not clean["baseline_completed"] and not clean["architect_completed"]


async def test_hard_gate_stores_actual_interval_and_rejects_unrelated_symbol(tmp_path):
    path = tmp_path / "source.py"
    path.write_text("def elsewhere():\n    return 7\n\ndef owner():\n    # inspect\n    return 9\n")
    gate = HardGateValidator(tmp_path)
    board = AuditBlackboard("task", tmp_path)
    ctx = AuditToolContext(task_id="task", agent_id="hunter", role="hunter", project_root=tmp_path,
                           intelligence=None, blackboard=board, hard_gate=gate)
    tool = SubmitArtifactTool(ctx)
    candidate = FindingInput(finding_id="item", title="Check return value", vulnerability_type="logic", severity="low",
                             file_path=path.name, line_start=6, line_end=6, evidence_chain=[{
                                 "step": 1, "role": "sink", "file_path": path.name, "line_start": 4, "line_end": 4,
                                 "symbol": "owner", "code_snippet": "    return 9", "explanation": "Observed return."}])
    assert not (await tool._candidate(candidate)).is_error
    step, = (await board.get_finding("item")).evidence_chain
    assert (step.line_start, step.line_end, step.code_snippet) == (6, 6, "    return 9")
    candidate.evidence_chain[0].symbol = "elsewhere"
    assert "symbol" in (await tool._candidate(candidate)).content
    candidate.evidence_chain[0].symbol = "owner"
    candidate.line_start = candidate.line_end = 4
    assert "Primary location is not covered" in (await tool._candidate(candidate)).content


def test_osv_lockfile_identity_includes_all_dependency_coordinates():
    packages = []
    for eco, name, version, advisory in [
        ("npm", "one", "1", "ADV-A"), ("PyPI", "one", "1", "ADV-A"), ("npm", "two", "1", "ADV-A"),
        ("npm", "one", "2", "ADV-A"), ("npm", "one", "1", "ADV-B"), ("npm", "one", "1", "ADV-A"),
    ]:
        packages.append({"package": {"ecosystem": eco, "name": name, "version": version},
                         "vulnerabilities": [{"id": advisory, "database_specific": {"cwe_ids": ["CWE-20"]}}]})
    signals = normalize_osv({"results": [{"source": {"path": "deps.lock"}, "packages": packages}]})
    assert len({s.signal_id for s in signals}) == len({s.cluster_key for s in signals}) == 5
    assert len(deduplicate_signals(signals)) == 5
    assert deduplicate_signals(signals) == deduplicate_signals(reversed(signals))


@pytest.mark.parametrize(("child_status", "cancel", "timeout", "expected"), [
    (0, False, 5, 0), (9, False, 5, 9), (None, True, 5, 124), (None, False, 0, 124),
])
def test_supervisor_always_kills_and_reaps_group(monkeypatch, child_status, cancel, timeout, expected):
    monkeypatch.setattr(supervisor.ctypes, "CDLL", lambda *a, **kw: SimpleNamespace(prctl=lambda *args: 0))
    child = SimpleNamespace(pid=421, poll=lambda: child_status)
    monkeypatch.setattr(supervisor.subprocess, "Popen", lambda *a, **kw: child)
    poller = Mock()
    poller.poll.side_effect = [[], [(0, 1)] if cancel else []]
    monkeypatch.setattr(supervisor.select, "poll", lambda: poller)
    monkeypatch.delattr(supervisor.os, "pidfd_open", raising=False)
    killpg, kill = Mock(), Mock()
    wait = Mock(side_effect=[(0, 0), (422, 0), ChildProcessError()])
    monkeypatch.setattr(supervisor.os, "killpg", killpg)
    monkeypatch.setattr(supervisor.os, "kill", kill)
    monkeypatch.setattr(supervisor.os, "waitpid", wait)
    monkeypatch.setattr(Path, "read_text", lambda self: "422")
    assert supervisor.run(timeout, ["command"]) == expected
    killpg.assert_called_once_with(421, signal.SIGKILL)
    kill.assert_called_once_with(422, signal.SIGKILL)
    assert all(call.args == (-1, os.WNOHANG) for call in wait.call_args_list)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux subreaper and procfs")
@pytest.mark.parametrize("exit_status", [0, 7])
def test_supervisor_reaps_background_descendant_after_leader_exits(tmp_path, exit_status):
    marker = tmp_path / "child"
    command = ("import subprocess,sys; from pathlib import Path; "
               "p=subprocess.Popen(['sleep','20']); Path(sys.argv[1]).write_text(str(p.pid)); sys.exit(int(sys.argv[2]))")
    with subprocess.Popen([sys.executable, supervisor.__file__, "3", sys.executable, "-c", command,
                           str(marker), str(exit_status)], stdin=subprocess.PIPE) as proc:
        try:
            assert proc.wait(timeout=5) == exit_status
            assert not Path("/proc", marker.read_text()).exists()
        finally:
            if marker.exists():
                try:
                    os.kill(int(marker.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass


async def test_atomic_claim_cross_worker_cancel_and_stale_writeback(sessions, tmp_path, monkeypatch):
    entered, proceed = asyncio.Event(), asyncio.Event()
    loader = AsyncMock(return_value=(tmp_path, "a" * 64))
    async def run(config, service, *, event_bus, **kwargs):
        entered.set()
        await proceed.wait()
        await event_bus.publish(RuntimeEvent(task_id="task", agent_id="orchestrator", agent_role="orchestrator",
                                            phase="architect", event_type="progress", message="architect"))
        pytest.fail("A remotely cancelled run entered the next phase")

    monkeypatch.setattr(persistence, "run_standalone_audit", run)
    workers = [asyncio.create_task(persistence.run_v2_task_worker("task", sessions, workspace_loader=loader))
               for _ in range(2)]
    try:
        await asyncio.wait_for(entered.wait(), 5)
        done, pending = await asyncio.wait(workers, timeout=5, return_when=asyncio.FIRST_COMPLETED)
        assert len(done) == len(pending) == 1
        done.pop().result()
        loader.assert_awaited_once()
        assert loader.await_args.args[1] == "task"
        async with sessions() as db:
            task = await db.get(tables.AgentTask, "task")
            owner = task.audit_plan["run_id"]
            task.status = "cancelled"
            await db.commit()
        with pytest.raises(asyncio.CancelledError):
            await persistence.sync_pipeline_state(sessions, "task", snapshot(status="completed"), run_id=owner)
        proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await pending.pop()
        async with sessions() as db:
            assert (await db.get(tables.AgentTask, "task")).status == "cancelled"
        claim = await persistence._claim_run(sessions, "task", "new-owner", resume=True, scheduled=False)
        assert claim and claim[0].audit_plan["run_id"] != owner
        with pytest.raises(asyncio.CancelledError):
            await persistence.sync_pipeline_state(sessions, "task", snapshot(status="failed"), run_id=owner)
        async with sessions() as db:
            assert (await db.get(tables.AgentTask, "task")).status == "running"
    finally:
        proceed.set()
        await asyncio.gather(*workers, return_exceptions=True)


async def test_new_local_resume_survives_cleanup_of_cancelled_owner(sessions, tmp_path, monkeypatch):
    from fastapi import BackgroundTasks
    from app.api.v1.endpoints import agent_tasks

    old_started, new_started = asyncio.Event(), asyncio.Event()
    finish_old, finish_new = asyncio.Event(), asyncio.Event()

    async def pipeline(config, *_args, **_kwargs):
        if config.resume_state is None:
            old_started.set()
            await finish_old.wait()
        else:
            new_started.set()
            await finish_new.wait()
        await persistence.sync_pipeline_state(sessions, "task", snapshot(status="completed"), run_id=config.run_id)

    monkeypatch.setattr(agent_tasks, "async_session_factory", sessions)
    monkeypatch.setattr(agent_tasks, "_get_project_root", AsyncMock(return_value=(tmp_path, "a" * 40)))
    monkeypatch.setattr(persistence, "run_standalone_audit", pipeline)
    old = asyncio.create_task(agent_tasks._execute_agent_task("task"))
    workers = [old]
    try:
        async with asyncio.timeout(5):
            await old_started.wait()
            previous = persistence._running_asyncio_tasks["task"]
            async with sessions() as db:
                task = await db.get(tables.AgentTask, "task")
                task.status = "cancelled"
                await db.commit()
                queued = BackgroundTasks()
                await agent_tasks.resume_agent_task("task", queued, db=db, current_user=await db.get(User, "user"))
            workers.append(asyncio.create_task(queued()))
            await new_started.wait()
            current = persistence._running_asyncio_tasks["task"]
            assert current is not previous
            finish_old.set()
            await old
            assert persistence._running_asyncio_tasks["task"] is current
            assert not persistence.is_task_cancelled("task")
    finally:
        finish_old.set()
        finish_new.set()
        await asyncio.gather(*workers)
    async with sessions() as db:
        assert (await db.get(tables.AgentTask, "task")).status == "completed"


async def test_startup_preserves_active_and_fresh_scans(sessions):
    from app.main import recover_interrupted_v2_tasks
    from app.services.scanner import task_control

    now = datetime.now(timezone.utc)
    old = now - timedelta(hours=1)
    async with sessions() as db:
        for key, status, created in [("old", "running", old), ("live", "running", old),
                                     ("stuck", "pending", old), ("fresh", "pending", now),
                                     ("starting", "running", now), ("finished", "completed", old)]:
            db.add(AuditTask(id=key, project_id="repo", created_by="user", task_type="zip_upload", status=status,
                             created_at=created, started_at=created if status == "running" else None,
                             scan_config='{"scope":"source"}'))
        db.add(tables.AgentTask(id="stuck-v2", project_id="repo", created_by="user", status="pending", created_at=old))
        await db.commit()
        task_control.start_task("live")
        try:
            await recover_interrupted_v2_tasks(db)
        finally:
            task_control.cleanup_task("live")
    async with sessions() as db:
        rows = {r.id: r for r in await db.scalars(select(AuditTask))}
        assert {key for key, row in rows.items() if row.status == "failed"} == {"old", "stuck"}
        assert all(rows[k].completed_at and json.loads(rows[k].scan_config)["scope"] == "source" and
                   "failure" in json.loads(rows[k].scan_config) for k in ("old", "stuck"))
        assert (await db.get(tables.AgentTask, "stuck-v2")).status == "failed"
        assert (await db.get(tables.AgentTask, "task")).status == "pending"


@pytest.mark.parametrize("delay", ["none", "dns", "split"])
async def test_stream_dns_resolves_once_inside_first_token_deadline(monkeypatch, delay):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm
    from app.services.llm.types import settings

    monkeypatch.setattr(settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", True)
    monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", "")
    host = "relay.example.com"
    cfg = LLMConfig(LLMProvider.OPENAI_COMPATIBLE, "key", "test", base_url=f"https://{host}/v1",
                    llm_first_token_timeout=5 if delay == "none" else 0.15)
    adapter = LiteLLMAdapter(cfg)
    release = threading.Event()
    calls, sent = [], []
    def resolve(name, port, **kwargs):
        calls.append(name)
        if delay == "dns":
            release.wait(2)
        elif delay == "split":
            time.sleep(0.05)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    async def send(_, request):
        sent.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        if delay == "split":
            await asyncio.sleep(0.05)
        return httpx.Response(200)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    client = adapter.client
    monkeypatch.setattr(adapter, "_request_client", lambda: client)
    async def complete(*, client, **kwargs):
        await client.get(cfg.base_url)
        async def chunks():
            if delay == "split":
                await asyncio.sleep(0.10)
            yield {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
        return chunks()
    monkeypatch.setattr(litellm, "acompletion", complete)
    try:
        start = time.monotonic()
        frames = [f async for f in adapter.stream_complete(LLMRequest([LLMMessage("user", "hello")]))]
        if delay != "none":
            assert frames[-1]["error_type"] == "timeout" and time.monotonic() - start < 1
            assert bool(sent) == (delay == "split")
        else:
            assert frames[-1]["content"] == "ok" and sent == [("8.8.8.8", host, host)]
        assert calls == [host]
    finally:
        release.set()
        await adapter.close()
