"""End-to-end REST, SSE, persistence, report, and legacy v1 compatibility tests for Agent v2 API."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app.api import deps
from app.api.v1.endpoints import agent_tasks
from app.db.base import Base
from app.db.session import get_db
from app.models.agent_task import (
    AgentCheckpoint,
    AgentEvent,
    AgentFinding,
    AgentTask,
    AgentTaskStatus,
    AgentTreeNode,
    CriticVerdict,
    VerificationTier,
)
from app.models.project import Project
from app.models.user import User
from app.services.audit_engine.blackboard import (
    AuditSlice,
    CandidateFinding,
    EvidenceStep,
    SastSignal,
)
from app.services.audit_engine.persistence import (
    _task_buses,
    load_resume_state,
    persist_checkpoint,
    persist_runtime_event,
    runtime_event_to_sse_dict,
    sync_pipeline_state,
)
from app.services.audit_engine.pipeline import (
    AgentTreeNodeRecord,
    AuditCoverage,
    AuditPipelineResult,
    AuditUsage,
)
from app.services.audit_engine.runtime import RuntimeEvent, TaskEventBus
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.fixture
async def api_env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    owner = User(
        id=str(uuid4()),
        email="owner@example.com",
        hashed_password="x",
        full_name="Owner",
        role="admin",
        is_active=True,
    )
    other = User(
        id=str(uuid4()),
        email="other@example.com",
        hashed_password="x",
        full_name="Other",
        role="member",
        is_active=True,
    )
    project = Project(
        id=str(uuid4()),
        name="Demo Security Repo",
        description="Test repo",
        source_type="zip",
        owner_id=owner.id,
    )
    async with session_factory() as db:
        db.add_all([owner, other, project])
        await db.commit()

    current_user_holder = {"user": owner}

    app = FastAPI()
    app.include_router(agent_tasks.router, prefix="/api/v1/agent-tasks")

    async def override_db():
        async with session_factory() as db:
            yield db

    async def override_user():
        return current_user_holder["user"]

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[deps.get_current_user] = override_user

    # Prevent background tasks from firing real Docker/LLM during pure API CRUD tests
    started_ids: list[str] = []

    async def fake_execute(task_id: str) -> None:
        started_ids.append(task_id)

    supervise = agent_tasks._execute_agent_task
    monkeypatch.setattr(agent_tasks, "_execute_agent_task", fake_execute)
    monkeypatch.setattr(agent_tasks, "async_session_factory", session_factory)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield {
            "client": client,
            "session_factory": session_factory,
            "owner": owner,
            "other": other,
            "project": project,
            "set_user": lambda u: current_user_holder.__setitem__("user", u),
            "started_ids": started_ids,
            "supervise": supervise,
        }

    await engine.dispose()


async def test_v2_task_crud_start_cancel_delete_and_authz(api_env):
    client = api_env["client"]
    project = api_env["project"]

    resp = await client.post(
        "/api/v1/agent-tasks/",
        json={
            "project_id": project.id,
            "name": "Full Repo v2 Audit",
            "engine_mode": "deep_joern",
            "audit_profile": "deep",
            "max_concurrency": 6,
            "token_budget": 150000,
            "timeout_seconds": 1200,
        },
    )
    assert resp.status_code == 200, resp.text
    task = resp.json()
    task_id = task["id"]
    assert task["engine_version"] == "v2"
    assert task["engine_mode"] == "deep_joern"
    assert task["audit_profile"] == "deep"
    assert task["max_concurrency"] == 6
    assert (task["token_budget"], task["timeout_seconds"]) == (150000, 1200)
    assert task_id in api_env["started_ids"]

    listed = await client.get("/api/v1/agent-tasks/", params={"project_id": project.id})
    assert listed.status_code == 200
    assert [t["id"] for t in listed.json()] == [task_id]

    detail = await client.get(f"/api/v1/agent-tasks/{task_id}")
    assert detail.status_code == 200 and detail.json()["id"] == task_id

    # Explicit start works for pending v2 task
    start_resp = await client.post(f"/api/v1/agent-tasks/{task_id}/start")
    assert start_resp.status_code == 200

    # Non-owner gets 403
    api_env["set_user"](api_env["other"])
    assert (await client.get(f"/api/v1/agent-tasks/{task_id}")).status_code == 403
    assert (await client.post(f"/api/v1/agent-tasks/{task_id}/cancel")).status_code == 403
    api_env["set_user"](api_env["owner"])

    cancel_resp = await client.post(f"/api/v1/agent-tasks/{task_id}/cancel")
    assert cancel_resp.status_code == 200
    assert (await client.get(f"/api/v1/agent-tasks/{task_id}")).json()["status"] == "cancelled"

    del_resp = await client.delete(f"/api/v1/agent-tasks/{task_id}")
    assert del_resp.status_code == 200
    assert (await client.get(f"/api/v1/agent-tasks/{task_id}")).status_code == 404


async def test_sync_pipeline_state_workbench_endpoints_and_reports(api_env):
    client = api_env["client"]
    session_factory = api_env["session_factory"]
    project = api_env["project"]

    create = await client.post(
        "/api/v1/agent-tasks/",
        json={"project_id": project.id, "name": "Pipeline Sync Test"},
    )
    task_id = create.json()["id"]

    snapshot = AuditPipelineResult(
        task_id=task_id,
        phase="reporting",
        status="completed",
        repo_stats={"total_files": 12, "languages": {"python": 12}},
        blackboard_notes={
            "defenses": {
                "def-1": {
                    "id": "def-1",
                    "name": "Parameterized ID Lookup",
                    "category": "orm",
                    "file_path": "db/query_builder.py",
                    "line_start": 13,
                    "scope": "fetch_by_id",
                    "description": "Uses ? placeholder",
                    "confidence": 1.0,
                }
            },
            "taint_spec": {"sources": [{"symbol": "list_users"}], "sinks": [{"symbol": "run_sql"}]},
            "function_summaries": {
                "db/query_builder.py:run_sql": {
                    "symbol_key": "db/query_builder.py:run_sql",
                    "file_path": "db/query_builder.py",
                    "signature": "run_sql(dept)",
                    "taint_propagation": "interpolates dept into SQL",
                    "author_agent_id": "hunter-2",
                }
            },
            "custom_rules": [
                {
                    "author_agent_id": "hunter-2",
                    "payload": {"rule_name": "raw_sql_fstring", "signal_ids": ["sig-1"]},
                }
            ],
        },
        slices=[
            AuditSlice(
                slice_id="slice-p0",
                slice_type="sast_cluster",
                title="CWE-89 in db",
                priority="P0",
                target_files=["app.py", "db/query_builder.py"],
                entry_points=["app.py:22 list_users"],
                signal_ids=["sig-1"],
                status="completed",
                assigned_agent_id="hunter-2",
                findings_count=1,
                duration_ms=850,
            )
        ],
        signals=[
            SastSignal(
                signal_id="sig-1",
                tool_name="bandit",
                rule_id="B608",
                cwe_id="CWE-89",
                severity="high",
                file_path="db/query_builder.py",
                line_start=21,
                line_end=21,
                message="Possible SQL injection",
                snippet="sql = f'...'",
                cluster_key="db:CWE-89",
                triage_status="confirmed",
                linked_finding_id="cand-1",
            )
        ],
        findings=[
            CandidateFinding(
                finding_id="cand-1",
                slice_id="slice-p0",
                signal_id="sig-1",
                author_agent_id="hunter-2",
                title="Cross-file SQL Injection in department report",
                vulnerability_type="sql_injection",
                cwe_id="CWE-89",
                severity="critical",
                original_severity="critical",
                file_path="db/query_builder.py",
                line_start=21,
                line_end=23,
                symbol_name="run_report_query",
                summary="Untrusted department flows across 3 files into f-string SQL.",
                evidence_chain=[
                    EvidenceStep(
                        step=1,
                        role="source",
                        file_path="app.py",
                        line_start=22,
                        line_end=22,
                        symbol="list_users",
                        code_snippet="dept = request.args.get('department')",
                        explanation="HTTP query parameter enters handler.",
                    ),
                    EvidenceStep(
                        step=2,
                        role="sink",
                        file_path="db/query_builder.py",
                        line_start=21,
                        line_end=21,
                        symbol="run_report_query",
                        code_snippet="cursor.execute(f\"SELECT * FROM users WHERE dept='{dept}'\")",
                        explanation="Unparameterized SQL execution.",
                    ),
                ],
                attack_preconditions=["Unauthenticated GET /users"],
                remediation_guide="Use parameterized SQL placeholders.",
                fix_diff='- cursor.execute(f"...")\n+ cursor.execute("SELECT * FROM users WHERE dept=?", (dept,))',
                hard_gate_passed=True,
                critic_verdict=CriticVerdict.ACCEPTED,
                critic_confidence=0.96,
                critic_reasoning="No sanitizer exists along the 3-hop path.",
                verification_tier=VerificationTier.TIER_C_STATIC,
                verification_status="confirmed",
            ),
            CandidateFinding(
                finding_id="cand-fp",
                slice_id="slice-p0",
                author_agent_id="hunter-2",
                title="False positive on parameterized lookup",
                vulnerability_type="sql_injection",
                cwe_id="CWE-89",
                severity="high",
                file_path="db/query_builder.py",
                line_start=13,
                line_end=13,
                hard_gate_passed=True,
                critic_verdict=CriticVerdict.REJECTED_FP,
                critic_confidence=0.99,
                critic_reasoning="Parameter is bound via ? placeholder.",
                verification_tier=VerificationTier.UNVERIFIED,
            ),
        ],
        agent_nodes=[
            AgentTreeNodeRecord(
                agent_id="orchestrator",
                role="orchestrator",
                name="Audit orchestrator",
                depth=0,
                status="completed",
                findings_count=1,
                duration_ms=2500,
            ),
            AgentTreeNodeRecord(
                agent_id="hunter-2",
                parent_agent_id="orchestrator",
                role="hunter",
                name="CWE-89 in db",
                slice_id="slice-p0",
                depth=1,
                status="completed",
                iterations=4,
                tool_calls=9,
                tokens_used=2400,
                findings_count=1,
                duration_ms=850,
            ),
        ],
        coverage=AuditCoverage(
            slices_total=1,
            slices_completed=1,
            signals_total=1,
            signals_triaged=1,
            findings_confirmed=1,
            findings_rejected_fp=1,
        ),
        usage=AuditUsage(
            prompt_tokens=2000,
            completion_tokens=400,
            cached_tokens=500,
            total_tokens=2400,
            cost_usd=0.012,
        ),
        security_score=75.0,
        warnings=[],
    )

    await sync_pipeline_state(session_factory, task_id, snapshot)
    legacy_state = await load_resume_state(session_factory, task_id)
    assert legacy_state["architect_completed"] and legacy_state["baseline_completed"]
    board = legacy_state["blackboard"]
    assert set(board["slices"]) == {s.slice_id for s in snapshot.slices}
    assert set(board["signals"]) == {s.signal_id for s in snapshot.signals}
    for f in snapshot.findings:
        restored = board["findings"][f.finding_id]
        assert (restored["slice_id"], restored["signal_id"], restored["critic_verdict"]) == (
            f.slice_id,
            f.signal_id,
            f.critic_verdict,
        )
    assert board["defense_primitives"] and board["function_summaries"]

    # Task aggregates
    task = (await client.get(f"/api/v1/agent-tasks/{task_id}")).json()
    assert task["status"] == "completed"
    assert task["active_duration_ms"] == 2500
    # Older v2 records only have the cumulative root duration.
    async with session_factory() as db:
        stored = await db.get(AgentTask, task_id)
        stored.audit_plan = None
        await db.commit()
    assert (await client.get(f"/api/v1/agent-tasks/{task_id}")).json()["active_duration_ms"] == 2500
    assert (await client.get("/api/v1/agent-tasks/")).json()[0]["active_duration_ms"] == 2500
    assert task["findings_count"] == 1
    assert task["findings_rejected_fp"] == 1
    assert task["verified_count"] == 1
    assert task["critical_count"] == 1
    assert task["slices_completed"] == 1 and task["slices_total"] == 1
    assert task["tokens_used"] == 2400 and task["tokens_cached"] == 500

    # Findings filtering (default excludes rejected_fp; include_rejected returns both)
    active_findings = (await client.get(f"/api/v1/agent-tasks/{task_id}/findings")).json()
    assert len(active_findings) == 1
    finding_id = active_findings[0]["id"]
    assert active_findings[0]["candidate_id"] == "cand-1"
    assert active_findings[0]["cwe_id"] == "CWE-89"
    assert len(active_findings[0]["evidence_chain"]) == 2
    assert active_findings[0]["verification_tier"] == "tier_c_static"

    all_findings = (
        await client.get(
            f"/api/v1/agent-tasks/{task_id}/findings", params={"include_rejected": True}
        )
    ).json()
    assert len(all_findings) == 2

    # Single finding + PATCH status
    single = (await client.get(f"/api/v1/agent-tasks/{task_id}/findings/{finding_id}")).json()
    assert single["id"] == finding_id
    patched = await client.patch(
        f"/api/v1/agent-tasks/{task_id}/findings/{finding_id}", json={"status": "confirmed"}
    )
    assert patched.status_code == 200 and patched.json()["status"] == "confirmed"

    # Slices, Signals, Blackboard, Tree (both /tree and /agent-tree)
    slices = (await client.get(f"/api/v1/agent-tasks/{task_id}/slices")).json()
    assert len(slices) == 1 and slices[0]["slice_key"] == "slice-p0"

    signals = (
        await client.get(f"/api/v1/agent-tasks/{task_id}/signals", params={"tool_name": "bandit"})
    ).json()
    assert len(signals) == 1 and signals[0]["linked_finding_id"] == finding_id

    notes = (await client.get(f"/api/v1/agent-tasks/{task_id}/blackboard")).json()
    assert {n["note_type"] for n in notes} == {
        "defense",
        "taint_spec",
        "function_summary",
        "custom_rule",
    }
    defenses = (
        await client.get(
            f"/api/v1/agent-tasks/{task_id}/blackboard", params={"note_type": "defense"}
        )
    ).json()
    assert len(defenses) == 1

    for path in (
        f"/api/v1/agent-tasks/{task_id}/tree",
        f"/api/v1/agent-tasks/{task_id}/agent-tree",
    ):
        tree = (await client.get(path)).json()
        assert tree["total_agents"] == 2 and tree["root_agent_id"] == "orchestrator"
        assert len(tree["nodes"]) == 1 and len(tree["nodes"][0]["children"]) == 1

    # Summary & Reports (Markdown, JSON, PDF, and /export alias)
    summary = (await client.get(f"/api/v1/agent-tasks/{task_id}/summary")).json()
    assert summary["statistics"]["findings_count"] == 1
    assert summary["severity_distribution"]["critical"] == 1

    md = await client.get(f"/api/v1/agent-tasks/{task_id}/report", params={"format": "markdown"})
    assert md.status_code == 200 and "跨文件证据链" in md.text and "False positive" not in md.text
    assert "standard / 全仓深扫" in md.text
    english = await client.get(f"/api/v1/agent-tasks/{task_id}/report", params={"locale": "en-US"})
    assert english.text.startswith("# DeepAudit Security Audit Report")
    assert "standard / Full Repository Scan" in english.text
    assert "Cross-File Evidence Chain" in english.text
    assert "跨文件证据链" not in english.text and "False positive" not in english.text

    js = await client.get(f"/api/v1/agent-tasks/{task_id}/export", params={"format": "json"})
    assert js.status_code == 200 and js.json()["summary"]["findings_rejected_fp"] == 1
    assert js.json()["report_metadata"]["audit_profile"] == "deep"
    assert len(js.json()["findings"]) == 1

    sarif = await client.get(f"/api/v1/agent-tasks/{task_id}/export", params={"format": "sarif"})
    assert sarif.status_code == 200
    assert sarif.headers["content-type"].startswith("application/sarif+json")
    assert sarif.headers["content-disposition"].endswith('.sarif"')
    assert len(sarif.json()["runs"][0]["results"]) == 1

    # PDF export endpoint wiring (real WeasyPrint PDF rendering is verified inside the Linux Docker image)
    import sys
    from types import ModuleType

    fake_rg = ModuleType("app.services.report_generator")

    class _FakeReportGenerator:
        @classmethod
        def generate_agent_report(cls, task_dict, findings_list, project="项目", *, locale):
            assert locale == "en"
            assert task_dict["id"] == task_id
            assert len(findings_list) == 1
            assert findings_list[0]["cwe_id"] == "CWE-89"
            return b"%PDF-1.7\n%mock\n"

    fake_rg.ReportGenerator = _FakeReportGenerator
    prior_rg = sys.modules.get("app.services.report_generator")
    sys.modules["app.services.report_generator"] = fake_rg
    try:
        pdf = await client.get(
            f"/api/v1/agent-tasks/{task_id}/report", params={"format": "pdf", "locale": "en"}
        )
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    finally:
        if prior_rg is not None:
            sys.modules["app.services.report_generator"] = prior_rg
        else:
            sys.modules.pop("app.services.report_generator", None)


@pytest.mark.parametrize(
    ("artifact", "event_type", "message_parts"),
    [
        (
            {
                "artifact_type": "candidate_finding",
                "title": "Check input range",
                "severity": "high",
            },
            "finding_new",
            ["Check input range"],
        ),
        (
            {
                "artifact_type": "slice_complete",
                "slice_id": "reports",
                "summary": "Reviewed reports.",
            },
            "slice_complete",
            ["Reviewed reports."],
        ),
        (
            {
                "artifact_type": "critic_review",
                "verdict": "rejected_fp",
                "reasoning": "Range already checked",
            },
            "finding_rejected_fp",
            ["REJECTED_FP", "candidate-7"],
        ),
        (
            {"artifact_type": "critic_review", "verdict": "downgraded"},
            "finding_update",
            ["DOWNGRADED", "candidate-7"],
        ),
        (
            {
                "artifact_type": "verification_record",
                "verification_tier": "tier_c_static",
                "verification_status": "confirmed",
            },
            "finding_verified",
            ["CONFIRMED", "tier_c_static", "candidate-7"],
        ),
    ],
)
def test_nested_artifact_finding_frames(artifact, event_type, message_parts):
    name = {
        "candidate_finding": "submit_candidate_finding",
        "slice_complete": "complete_slice",
    }.get(artifact["artifact_type"], "submit_artifact")
    if artifact["artifact_type"] != "slice_complete":
        artifact = {**artifact, "finding_id": "candidate-7"}
    frame = runtime_event_to_sse_dict(
        RuntimeEvent(
            task_id="task",
            agent_id="agent",
            agent_role="critic",
            phase="critic",
            event_type="artifact_submitted",
            message=name,
            payload={"artifact": artifact},
        )
    )
    assert frame["type"] == frame["event_type"] == event_type
    assert frame["finding_id"] == artifact.get("finding_id")
    assert frame["payload"]["artifact"] == artifact
    assert all(part in frame["message"] for part in message_parts)


async def test_events_list_pages_in_both_directions_and_counts_only_the_authorized_task(api_env):
    client = api_env["client"]
    project = {"project_id": api_env["project"].id}
    task_id = (await client.post("/api/v1/agent-tasks/", json=project)).json()["id"]
    other_task_id = (await client.post("/api/v1/agent-tasks/", json=project)).json()["id"]
    async with api_env["session_factory"]() as db:
        for row_id, sequence in [("e9", 9), ("e5b", 5), ("e2", 2), ("e5a", 5), ("e8", 8)]:
            db.add(AgentEvent(id=row_id, task_id=task_id, event_type="info", sequence=sequence))
        db.add(AgentEvent(task_id=other_task_id, event_type="info", sequence=7))
        await db.commit()

    url = f"/api/v1/agent-tasks/{task_id}/events/list"
    for params, expected_ids in [
        ({"before_sequence": 10, "limit": 2}, ["e8", "e9"]),
        ({"before_sequence": 8, "limit": 2}, ["e5a", "e5b"]),
        ({"before_sequence": 8, "limit": 1}, ["e5b"]),
        ({"before_sequence": 5, "limit": 2}, ["e2"]),
        ({"before_sequence": 2}, []),
        ({"limit": 1}, ["e2"]),
        ({"after_sequence": 5, "limit": 1}, ["e8"]),
        ({"after_sequence": 5, "before_sequence": 2}, ["e8", "e9"]),
    ]:
        response = await client.get(url, params=params)
        assert response.status_code == 200
        assert [row["id"] for row in response.json()] == expected_ids
        assert response.headers["X-Total-Count"] == "5"

    assert (await client.get(url, params={"before_sequence": 0})).status_code == 422
    api_env["set_user"](api_env["other"])
    forbidden = await client.get(url, params={"before_sequence": 10})
    assert forbidden.status_code == 403
    assert "X-Total-Count" not in forbidden.headers


async def test_sse_replay_and_live_stream_and_events_list(api_env):
    client = api_env["client"]
    session_factory = api_env["session_factory"]
    project = api_env["project"]

    create = await client.post("/api/v1/agent-tasks/", json={"project_id": project.id})
    task_id = create.json()["id"]

    bus = TaskEventBus(task_id, sink=lambda ev: persist_runtime_event(session_factory, ev))
    _task_buses[task_id] = bus
    try:
        # 1. Historical durable event persisted before SSE connects
        await bus.publish(
            RuntimeEvent(
                task_id=task_id,
                agent_id="orchestrator",
                agent_role="orchestrator",
                phase="baseline",
                event_type="progress",
                message="baseline",
            )
        )
        # High-frequency delta should NOT be written to agent_events
        await bus.publish(
            RuntimeEvent(
                task_id=task_id,
                agent_id="hunter-1",
                agent_role="hunter",
                phase="hunting",
                event_type="reasoning_delta",
                message="thinking...",
            )
        )

        # Verify paginated replay
        ev_list = (await client.get(f"/api/v1/agent-tasks/{task_id}/events/list")).json()
        assert len(ev_list) == 1 and ev_list[0]["event_type"] == "phase_start"

        for channel in ("reasoning", "thinking"):
            await bus.publish(
                RuntimeEvent(
                    task_id=task_id,
                    agent_id="hunter-1",
                    agent_role="hunter",
                    phase="hunting",
                    event_type="thinking",
                    message=f"Final {channel}",
                    payload={"channel": channel, "content": f"Final {channel}"},
                )
            )
        replay = (
            await client.get(
                f"/api/v1/agent-tasks/{task_id}/events/list", params={"after_sequence": 1}
            )
        ).json()
        assert [(e["event_type"], e["payload"]["channel"], e["message"]) for e in replay] == [
            ("thinking", "reasoning", "Final reasoning"),
            ("thinking", "thinking", "Final thinking"),
        ]

        # 2. Stream live events and finish with terminal task_complete
        async def publish_later():
            await asyncio.sleep(0.05)
            await bus.publish(
                RuntimeEvent(
                    task_id=task_id,
                    agent_id="hunter-1",
                    agent_role="hunter",
                    phase="hunting",
                    event_type="artifact_submitted",
                    message="submitted candidate",
                    payload={"artifact_type": "candidate_finding", "finding_id": "f-1"},
                )
            )
            await bus.publish(
                RuntimeEvent(
                    task_id=task_id,
                    agent_id="orchestrator",
                    agent_role="orchestrator",
                    phase="reporting",
                    event_type="progress",
                    message="reporting",
                )
            )
            # Publish terminal task_complete (model_construct allows literal override)
            term = RuntimeEvent.model_construct(
                task_id=task_id,
                agent_id="orchestrator",
                agent_role="orchestrator",
                phase="reporting",
                event_type="task_complete",
                message="done",
                payload={"status": "completed"},
                sequence=0,
                timestamp=datetime.now(UTC),
            )
            await bus.publish(term)

        pub = asyncio.create_task(publish_later())
        chunks = []
        async with client.stream("GET", f"/api/v1/agent-tasks/{task_id}/events") as resp:
            assert resp.status_code == 200
            async for line in resp.aiter_lines():
                if line.startswith("event: "):
                    chunks.append(line.removeprefix("event: "))
        await pub
        assert "phase_start" in chunks
        assert "finding_new" in chunks
        assert "task_complete" in chunks
    finally:
        _task_buses.pop(task_id, None)


async def test_legacy_v1_readonly_compatibility(api_env):
    client = api_env["client"]
    session_factory = api_env["session_factory"]
    owner = api_env["owner"]
    project = api_env["project"]

    v1_task_id = str(uuid4())
    v1_finding_id = str(uuid4())
    v1_ckpt_id = str(uuid4())
    async with session_factory() as db:
        db.add(
            AgentTask(
                id=v1_task_id,
                project_id=project.id,
                name="Legacy v1 Audit",
                engine_version="v1",
                status=AgentTaskStatus.COMPLETED,
                current_phase="reporting",
                findings_count=1,
                verified_count=1,
                security_score=82.0,
                created_by=owner.id,
            )
        )
        db.add(
            AgentFinding(
                id=v1_finding_id,
                task_id=v1_task_id,
                vulnerability_type="xss",
                severity="medium",
                title="Legacy Reflected XSS",
                file_path="views.py",
                line_start=42,
                is_verified=True,
                verification_tier=VerificationTier.LEGACY_VERIFIED,
            )
        )
        db.add(
            AgentEvent(
                id=str(uuid4()),
                task_id=v1_task_id,
                event_type="task_complete",
                phase="reporting",
                message="v1 complete",
                sequence=1,
            )
        )
        db.add(
            AgentTreeNode(
                id=str(uuid4()),
                task_id=v1_task_id,
                agent_id="legacy-orch",
                agent_name="OrchestratorAgent",
                agent_type="orchestrator",
                depth=0,
                status="completed",
            )
        )
        db.add(
            AgentCheckpoint(
                id=v1_ckpt_id,
                task_id=v1_task_id,
                agent_id="legacy-orch",
                agent_name="OrchestratorAgent",
                agent_type="orchestrator",
                state_data=json.dumps({"step": 5}),
                iteration=5,
                status="completed",
            )
        )
        await db.commit()

    # Read endpoints all succeed cleanly on legacy v1 rows
    task = (await client.get(f"/api/v1/agent-tasks/{v1_task_id}")).json()
    assert task["engine_version"] == "v1"
    assert task["active_duration_ms"] is task["run_started_at"] is None

    findings = (await client.get(f"/api/v1/agent-tasks/{v1_task_id}/findings")).json()
    assert len(findings) == 1 and findings[0]["verification_tier"] == "legacy_verified"

    assert (await client.get(f"/api/v1/agent-tasks/{v1_task_id}/slices")).json() == []
    assert len((await client.get(f"/api/v1/agent-tasks/{v1_task_id}/events/list")).json()) == 1
    assert (await client.get(f"/api/v1/agent-tasks/{v1_task_id}/agent-tree")).json()[
        "total_agents"
    ] == 1

    ckpts = (await client.get(f"/api/v1/agent-tasks/{v1_task_id}/checkpoints")).json()
    assert len(ckpts) == 1
    ckpt_detail = (
        await client.get(f"/api/v1/agent-tasks/{v1_task_id}/checkpoints/{v1_ckpt_id}")
    ).json()
    assert ckpt_detail["state_data"] == {"step": 5}

    assert (
        await client.get(f"/api/v1/agent-tasks/{v1_task_id}/report", params={"format": "markdown"})
    ).status_code == 200
    assert (await client.get(f"/api/v1/agent-tasks/{v1_task_id}/summary")).status_code == 200

    # Refuses restarting legacy v1 tasks
    restart = await client.post(f"/api/v1/agent-tasks/{v1_task_id}/start")
    assert restart.status_code == 400
    assert "v1" in restart.json()["detail"]
    assert (await client.post(f"/api/v1/agent-tasks/{v1_task_id}/resume")).status_code == 400


@pytest.mark.parametrize(
    ("options", "profile"),
    [
        ({}, "deep"),
        ({"audit_profile": None, "token_budget": None, "timeout_seconds": None}, "deep"),
        ({"audit_profile": "quick", "token_budget": 0, "timeout_seconds": 0}, "quick"),
        ({"audit_profile": "standard"}, "standard"),
        ({"audit_profile": "deep"}, "deep"),
    ],
)
async def test_create_unlimited_defaults_and_legacy_profiles(api_env, options, profile):
    client, factory = api_env["client"], api_env["session_factory"]
    resp = await client.post(
        "/api/v1/agent-tasks/", json={"project_id": api_env["project"].id, **options}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["audit_profile"] == profile and data["max_concurrency"] == 6
    assert data["token_budget"] is data["timeout_seconds"] is None
    async with factory() as db:
        row = await db.get(AgentTask, data["id"])
        assert row.token_budget is row.timeout_seconds is None


@pytest.mark.parametrize("seconds", [-1, 0, 1, 86400, 86401])
def test_create_and_resume_validate_the_same_timeout_range(seconds):
    models = [
        (agent_tasks.AgentTaskCreate, {"project_id": "task"}),
        (agent_tasks.AgentTaskResumeRequest, {}),
    ]
    for model, args in models:
        if 0 <= seconds <= 86400:
            assert model(**args, timeout_seconds=seconds).timeout_seconds == seconds
        else:
            with pytest.raises(ValueError):
                model(**args, timeout_seconds=seconds)


@pytest.mark.parametrize("stored_timeout", [None, 0, -1])
async def test_supervisor_preserves_unlimited_timeout(api_env, monkeypatch, stored_timeout):
    client, factory = api_env["client"], api_env["session_factory"]
    resp = await client.post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
    task_id = resp.json()["id"]
    async with factory() as db:
        task = await db.get(AgentTask, task_id)
        task.timeout_seconds = stored_timeout
        await db.commit()
    worker = AsyncMock()
    monkeypatch.setattr(agent_tasks, "_run_agent_task", worker)
    await api_env["supervise"](task_id)
    worker.assert_awaited_once_with(task_id, None)
    assert task_id not in agent_tasks._running_asyncio_tasks


@pytest.mark.parametrize(
    ("outcome", "spent", "expected"),
    [
        ("budget_exhausted", 100, 20_000_100),  # The next prompt could not fit.
        ("partial", 950, 1000),
    ],
)
async def test_resume_adjusts_only_exhausted_budgets(
    api_env, monkeypatch, outcome, spent, expected
):
    client, factory = api_env["client"], api_env["session_factory"]
    resp = await client.post(
        "/api/v1/agent-tasks/", json={"project_id": api_env["project"].id, "token_budget": 1000}
    )
    task_id = resp.json()["id"]
    async with factory() as db:
        task = await db.get(AgentTask, task_id)
        task.status, task.tokens_used, task.audit_plan = "completed", spent, {"resumable": True}
        db.add(
            AgentTreeNode(
                task_id=task_id,
                agent_id="orchestrator",
                agent_name="Orchestrator",
                agent_type="orchestrator",
                role="orchestrator",
                status=outcome,
            )
        )
        await db.commit()
    monkeypatch.setattr(agent_tasks, "_execute_agent_task", AsyncMock())
    result = await client.post(f"/api/v1/agent-tasks/{task_id}/resume")
    assert result.status_code == 200 and result.json()["token_budget"] == expected


async def test_live_checkpoints_reuse_one_row_per_agent_and_preserve_milestones(api_env):
    factory = api_env["session_factory"]
    task_id = (
        await api_env["client"].post(
            "/api/v1/agent-tasks/", json={"project_id": api_env["project"].id}
        )
    ).json()["id"]

    async def save(aid, kind, turn, expected_count, task_key=task_id):
        state = {
            "version": 1,
            "agent_id": aid,
            "task_id": task_key,
            "role": "hunter",
            "context": {"messages": [str(turn)]},
            "state": {"duration_ms": turn},
        }
        await persist_checkpoint(
            factory,
            task_key,
            {
                "agent_id": aid,
                "agent_name": aid,
                "agent_type": "hunter" if aid != "orchestrator" else aid,
                "status": "completed" if kind == "completed" else "running",
                "iteration": turn,
                "checkpoint_type": kind,
                "checkpoint_name": f"{kind}-{turn}",
                "tool_calls": turn,
                "total_tokens": turn * 5,
                "findings_count": turn,
                "state_data": state,
                "metadata": {"turn": turn},
            },
        )
        async with factory() as db:
            rows = (
                await db.scalars(
                    select(AgentCheckpoint)
                    .where(AgentCheckpoint.task_id == task_key)
                    .order_by(AgentCheckpoint.created_at)
                )
            ).all()
            assert (
                len(rows)
                == expected_count
                == (await db.get(AgentTask, task_key)).audit_plan["checkpoint_count"]
            )
            row = rows[-1]
            assert (row.iteration, row.tool_calls, row.findings_count, row.total_tokens) == (
                turn,
                turn,
                turn,
                turn * 5,
            )
            assert row.checkpoint_name == f"{kind}-{turn}" and row.checkpoint_metadata == {
                "turn": turn
            }
            return row.id

    live = await save("hunter", "start", 0, 1)
    other_task = (
        await api_env["client"].post(
            "/api/v1/agent-tasks/", json={"project_id": api_env["project"].id}
        )
    ).json()["id"]
    other_live = await save("hunter", "turn", 2, 1, other_task)
    sibling = await save("sibling", "start", 0, 2)
    for i, kind in enumerate(("turn", "tool_result", "write_intent"), 1):
        assert await save("hunter", kind, i, 2) == live
    first = await save("hunter", "write_result", 4, 3)
    assert await save("hunter", "turn", 5, 3) == live
    second = await save("hunter", "write_result", 6, 4)
    done = await save("hunter", "completed", 7, 4)
    assert first != second
    for i, kind in enumerate(
        (
            "start",
            "start",
            "slice",
            "phase",
            "review",
            "error",
            "cancelled",
            "budget_exhausted",
            "final",
        ),
        1,
    ):
        await save("orchestrator", kind, i, 4 + i)
    async with factory() as db:
        assert await db.get(AgentCheckpoint, live) is None and await db.get(
            AgentCheckpoint, sibling
        )
        assert (await db.get(AgentCheckpoint, other_live)).task_id == other_task
        for key, turn in ((first, 4), (second, 6)):
            assert json.loads((await db.get(AgentCheckpoint, key)).state_data)["context"][
                "messages"
            ] == [str(turn)]
        compact = json.loads((await db.get(AgentCheckpoint, done)).state_data)
        assert set(compact) == {
            "version",
            "task_id",
            "agent_id",
            "role",
            "status",
            "slice_id",
            "finding_ids",
            "auto_retry_count",
        }
        node = await db.scalar(
            select(AgentTreeNode).where(
                AgentTreeNode.task_id == task_id, AgentTreeNode.agent_id == "hunter"
            )
        )
        assert node.checkpoint_state == compact


async def test_checkpoint_journal_and_manual_resume(api_env, monkeypatch):
    client, factory = api_env["client"], api_env["session_factory"]
    create = await client.post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
    task_id = create.json()["id"]
    url = f"/api/v1/agent-tasks/{task_id}"
    state = {
        "version": 2,
        "blackboard": {"task_id": task_id, "slices": {}},
        "warnings": ["before\0after"],
    }
    await persist_checkpoint(
        factory,
        task_id,
        {
            "agent_id": "orchestrator",
            "agent_name": "A" * 300,
            "agent_type": "orchestrator",
            "checkpoint_type": "phase",
            "checkpoint_name": "architect_complete",
            "status": "running",
            "state_data": state,
        },
    )
    (checkpoint,) = (await client.get(url + "/checkpoints")).json()
    assert len(checkpoint["agent_name"]) == 255 and checkpoint["checkpoint_type"] == "phase"
    checkpoint_id = checkpoint["id"]
    detail = (await client.get(url + "/checkpoints/" + checkpoint_id)).json()
    assert detail["state_data"]["warnings"] == ["beforeafter"]
    assert (await load_resume_state(factory, task_id, checkpoint_id))["warnings"] == ["beforeafter"]
    async with factory() as db:
        task = await db.get(AgentTask, task_id)
        task.status, task.tokens_used, task.token_budget = "completed", 9500, 10_000
        task.error_message = "Token 预算已耗尽"
        task.completed_at = datetime.now(UTC)
        task.audit_plan = {**task.audit_plan, "auto_retry_count": 1}
        await db.commit()
    execute = AsyncMock()
    monkeypatch.setattr(agent_tasks, "_execute_agent_task", execute)
    api_env["set_user"](api_env["other"])
    assert (await client.post(url + "/resume")).status_code == 403
    api_env["set_user"](api_env["owner"])
    assert (
        await client.post(url + "/resume", json={"checkpoint_id": "missing"})
    ).status_code == 404
    resp = await client.post(url + "/resume")
    assert resp.status_code == 200 and resp.json()["token_budget"] == 20_009_500
    assert (await client.post(url + "/resume")).json()["message"] == "任务已在运行中"
    execute.assert_awaited_once_with(task_id, resume=True, checkpoint_id=None)
    for before, body, expected, timeout in (
        (
            "failed",
            {"checkpoint_id": checkpoint_id, "token_budget": 0, "timeout_seconds": 120},
            None,
            120,
        ),
        ("paused", {}, None, 120),
        ("cancelled", {"additional_token_budget": 12_000, "timeout_seconds": 0}, 21_500, None),
        ("paused", {"token_budget": 40_000, "timeout_seconds": 86400}, 40_000, 86400),
        ("paused", {"timeout_seconds": None}, 40_000, None),
    ):
        async with factory() as db:
            task = await db.get(AgentTask, task_id)
            assert task.status == "running" and task.error_message is task.completed_at is None
            assert (
                task.audit_plan["auto_retry_count"] == 0
                and task.audit_plan["checkpoint_count"] == 1
            )
            task.status = before
            await db.commit()
        assert (await client.post(url + "/resume", json=body)).json()["token_budget"] == expected
        assert (await client.get(url)).json()["timeout_seconds"] == timeout
        execute.assert_awaited_with(task_id, resume=True, checkpoint_id=body.get("checkpoint_id"))
    async with factory() as db:
        task = await db.get(AgentTask, task_id)
        task.status, task.slices_completed, task.slices_total = "completed", 1, 1
        task.audit_plan = {**task.audit_plan, "resumable": False}
        await db.commit()
    resp = await client.post(url + "/resume")
    assert resp.status_code == 400 and resp.json()["detail"] == "任务已完整完成，无需断点续跑"


@pytest.mark.parametrize(
    ("fault", "attempts"),
    [
        (ConnectionError("network down"), 2),
        (ValueError("invalid config"), 1),
        (RuntimeError("HTTP 401"), 1),
        (asyncio.CancelledError(), 1),
    ],
)
async def test_workspace_auto_retry_bound_and_exclusions(api_env, fault, attempts):
    from app.services.audit_engine.persistence import run_v2_task_worker

    client, factory = api_env["client"], api_env["session_factory"]
    create = await client.post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
    task_id = create.json()["id"]
    loader = AsyncMock(side_effect=fault)
    job = run_v2_task_worker(task_id, factory, workspace_loader=loader)
    if isinstance(fault, asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):
            await job
    else:
        await job
    assert loader.await_count == attempts
    async with factory() as db:
        task = await db.get(AgentTask, task_id)
        assert (task.audit_plan or {}).get("auto_retry_count", 0) == attempts - 1
        assert task.status == (
            "cancelled" if isinstance(fault, asyncio.CancelledError) else "failed"
        )
        if task.status == "failed":
            assert task.error_message == str(fault) and task.audit_plan["resumable"]


async def test_worker_resumes_pipeline_once_and_materializes_each_write(
    api_env, tmp_path, monkeypatch
):
    from app.services.audit_engine import persistence
    from app.services.audit_engine.agents.orchestrator import AuditOrchestrator
    from app.services.audit_engine.sandbox import PersistentSandbox
    from app.services.llm import LLMConfig, LLMProvider

    client, factory = api_env["client"], api_env["session_factory"]
    scope = {
        "target_files": ["main.py"],
        "exclude_patterns": ["vendor/**"],
        "target_vulnerabilities": ["weak_crypto"],
    }
    task_id = (
        await client.post(
            "/api/v1/agent-tasks/", json={"project_id": api_env["project"].id, **scope}
        )
    ).json()["id"]
    url = f"/api/v1/agent-tasks/{task_id}"
    (tmp_path / "main.py").write_text("def review(value):\n    return value\n")
    roles, hunter_checkpoints = [], []

    async def stream(messages, **kwargs):
        assignment = json.loads(messages[1]["content"])
        if "slice" not in assignment:
            roles.append("architect")
            name = "submit_artifact"
            args = {
                "artifact_type": "architecture_plan",
                "payload": {
                    "slices": [
                        {
                            "slice_id": "main",
                            "title": "Main",
                            "target_files": ["main.py"],
                            "priority": "P0",
                            "slice_type": "entrypoint_module",
                        }
                    ],
                    "summary": "Reviewed entrypoints.",
                    "defense_primitives": [],
                    "taint_spec": {},
                    "entry_points": [],
                },
            }
        elif messages[-1]["role"] == "user":
            roles.append("hunter")
            name = "blackboard_ops"
            args = {
                "action": "record_function_summary",
                "function_summary": {
                    "symbol_key": "review",
                    "file_path": "main.py",
                    "signature": "review(value)",
                    "taint_propagation": "Identity.",
                },
            }
        else:
            state = await load_resume_state(factory, task_id)
            assert "review" in state["blackboard"]["function_summaries"]
            ckpt = state["slice_checkpoints"]["main"]
            assert (
                ckpt["state"]["tool_calls"] == 1
                and ckpt["context"]["messages"][-1]["role"] == "tool"
            )
            notes = (await client.get(url + "/blackboard")).json()
            assert any(n["note_key"] == "review" for n in notes)
            journal = (
                await client.get(url + "/checkpoints", params={"agent_id": ckpt["agent_id"]})
            ).json()
            assert journal[0]["checkpoint_type"] == "write_result"
            hunter_checkpoints.append(journal[0]["id"])
            name = "complete_slice"
            args = {"slice_id": "main", "summary": "Reviewed."}
        yield {
            "type": "done",
            "content": "",
            "finish_reason": "tool_calls",
            "tool_calls": [
                {
                    "id": str(uuid4()),
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ],
            "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
        }

    service = persistence.LLMService()
    service._config = LLMConfig(LLMProvider.OPENAI, "unused", "gpt-4", max_tokens=128)
    monkeypatch.setattr(service, "chat_completion_stream", stream)
    monkeypatch.setattr(persistence, "LLMService", lambda user_config: service)
    monkeypatch.setattr(persistence.LLMFactory, "create_adapter", lambda config: AsyncMock())
    monkeypatch.setattr(
        PersistentSandbox, "start", AsyncMock(side_effect=OSError("source index only"))
    )
    hunt = AuditOrchestrator._hunters
    calls = []

    async def interrupt_once(self):
        assert {key: getattr(self.config, key) for key in scope} == scope
        assert self.config.timeout_seconds is self.config.token_budget is None
        calls.append(self.config.resume_state)
        if len(calls) == 1:
            raise ConnectionResetError("worker interrupted between phases")
        await hunt(self)

    monkeypatch.setattr(AuditOrchestrator, "_hunters", interrupt_once)
    async with factory() as db:
        db.add(AgentEvent(task_id=task_id, event_type="task_complete", sequence=50))
        await db.commit()

    await persistence.run_v2_task_worker(
        task_id, factory, workspace_loader=AsyncMock(return_value=tmp_path)
    )
    assert len(calls) == 2 and calls[0] is None and calls[1]["architect_completed"]
    assert roles == ["architect", "hunter"]
    md = await client.get(url + "/report", params={"format": "markdown"})
    assert md.status_code == 200 and "standard / 定向深扫" in md.text
    old = await load_resume_state(factory, task_id, hunter_checkpoints[0])
    assert old["slice_checkpoints"]["main"]["state"]["tool_calls"] == 1
    assert "review" in old["blackboard"]["function_summaries"]
    meta = (await client.get(url + "/checkpoints/" + hunter_checkpoints[0])).json()["metadata"]
    assert "blackboard" not in meta and "signals" not in meta["blackboard_delta"]
    assert meta["blackboard_delta"]["function_summaries"] == old["blackboard"]["function_summaries"]
    latest = await load_resume_state(factory, task_id)
    assert (
        latest["blackboard"]["slices"]["main"]["status"] == "completed"
        and not latest["slice_checkpoints"]
    )
    for node in latest["nodes"].values():
        if node["role"] != "orchestrator":
            assert node["status"] == "completed" and "context" not in node["checkpoint_state"]
    async with factory() as db:
        completed = (
            await db.scalars(
                select(AgentCheckpoint).where(
                    AgentCheckpoint.task_id == task_id,
                    AgentCheckpoint.checkpoint_type == "completed",
                )
            )
        ).all()
        assert {row.agent_type for row in completed} == {"architect", "hunter"}
        for row in completed:
            # Recover at completion itself, before the next phase/slice root snapshot.
            state = await load_resume_state(factory, task_id, row.id)
            ledger_calls = state["budget"]["calls"]
            assert len(ledger_calls) == (1 if row.agent_type == "architect" else 3)
            assert sum(call["usage"]["total_tokens"] for call in ledger_calls.values()) == 12 * len(
                ledger_calls
            )
            assert "state" not in state["nodes"][row.agent_id]["checkpoint_state"]
        task = await db.get(AgentTask, task_id)
        assert task.status == "completed" and task.security_score == 100 and task.tokens_used == 36
        assert task.audit_plan["auto_retry_count"] == 1 and not task.audit_plan["resumable"]
        assert task.audit_plan["checkpoint_count"] == await db.scalar(
            select(func.count())
            .select_from(AgentCheckpoint)
            .where(AgentCheckpoint.task_id == task_id)
        )
    events = (await client.get(url + "/events/list", params={"after_sequence": 50})).json()
    assert events[0]["sequence"] == 51
    assert sum("任务发生异常中断" in event["message"] for event in events) == 1
    # Selecting a historical turn must retain a later completed slice and its billed usage.
    await persistence.run_v2_task_worker(
        task_id,
        factory,
        resume=True,
        checkpoint_id=hunter_checkpoints[0],
        workspace_loader=AsyncMock(return_value=tmp_path),
    )
    assert roles == ["architect", "hunter"]
    async with factory() as db:
        task = await db.get(AgentTask, task_id)
        assert task.tokens_used == 36 and task.slices_completed == 1 and task.security_score == 100


async def test_running_sibling_and_ordered_blackboard_deltas_restore_at_historical_checkpoints(
    api_env, tmp_path
):
    from app.services.audit_engine import AuditPipelineConfig, run_standalone_audit
    from test_pipeline import ScriptedLLM, submit, tool

    client, factory = api_env["client"], api_env["session_factory"]
    task_id = (
        await client.post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
    ).json()["id"]
    slices = {}
    for key in ("slow", "fast"):
        path = f"{key}.py"
        (tmp_path / path).write_text(f"def {key}():\n    return 1\n")
        slices[key] = AuditSlice(
            slice_id=key,
            title=key,
            priority="P1",
            slice_type="entrypoint_module",
            target_files=[path],
            signal_ids=["0"] if key == "slow" else [],
        ).model_dump()
    signals = {
        str(i): SastSignal(
            signal_id=str(i),
            tool_name="scanner",
            rule_id="review",
            severity="low",
            file_path="slow.py",
            line_start=1,
            line_end=1,
            message="Observation. " * 150,
            cluster_key="review",
        ).model_dump()
        for i in range(48)
    }
    board = {"task_id": task_id, "slices": slices, "signals": signals}
    config = AuditPipelineConfig(
        project_root=tmp_path,
        task_id=task_id,
        use_sandbox=False,
        max_concurrency=2,
        resume_state={"blackboard": board, "architect_completed": True, "baseline_completed": True},
    )
    read_done, root_saved = asyncio.Event(), asyncio.Event()

    async def script(system, task, turn, messages):
        key = task["slice"]["slice_id"]
        if key == "fast":
            await asyncio.wait_for(read_done.wait(), 5)
        elif turn == 0:
            return [tool("read_code", file_path="slow.py", mode="lines")]
        elif turn == 1:
            read_done.set()
            await asyncio.wait_for(root_saved.wait(), 5)
            return [
                tool(
                    "blackboard_ops",
                    action="update_signal_triage",
                    signal_id="0",
                    triage_status="skipped",
                ),
                tool(
                    "blackboard_ops",
                    action="record_function_summary",
                    function_summary={
                        "symbol_key": "slow",
                        "file_path": "slow.py",
                        "signature": "slow()",
                        "taint_propagation": "None.",
                    },
                ),
            ]
        return [submit("slice_complete", slice_id=key, summary="Reviewed.")]

    async def save(record):
        await persist_checkpoint(factory, task_id, record)
        if record["checkpoint_name"] == "slice:fast":
            state = record["state_data"]
            slow = next(n for n in state["nodes"].values() if n["slice_id"] == "slow")
            assert slow["status"] == slow["checkpoint_state"]["status"] == "running"
            assert not {"context", "state", "budget", "shared_artifacts"}.intersection(
                slow["checkpoint_state"]
            )
            assert "slow" not in state["slice_checkpoints"]
            live = (await load_resume_state(factory, task_id))["slice_checkpoints"]["slow"]
            assert (
                live["state"]["tool_calls"] == 1
                and "return 1" in live["context"]["messages"][-1]["content"]
            )
            root_saved.set()

    result = await run_standalone_audit(config, ScriptedLLM(script), on_checkpoint=save)
    assert result.status == "completed" and root_saved.is_set(), (result.error, result.warnings)
    async with factory() as db:
        writes = (
            await db.scalars(
                select(AgentCheckpoint)
                .where(
                    AgentCheckpoint.task_id == task_id,
                    AgentCheckpoint.checkpoint_type == "write_result",
                )
                .order_by(AgentCheckpoint.created_at)
            )
        ).all()
    assert writes and all(
        "blackboard_delta" in w.checkpoint_metadata and "blackboard" not in w.checkpoint_metadata
        for w in writes
    )
    triage = next(w for w in writes if "signals" in w.checkpoint_metadata["blackboard_delta"])
    summary = next(
        w for w in writes if "function_summaries" in w.checkpoint_metadata["blackboard_delta"]
    )
    assert triage.checkpoint_metadata["blackboard_delta"]["signals"] == {
        "0": {"triage_status": "skipped"}
    }
    assert set(summary.checkpoint_metadata["blackboard_delta"]) == {"function_summaries"}
    for write in (triage, summary):
        assert "blackboard" not in write.checkpoint_metadata
        historical = (await load_resume_state(factory, task_id, write.id))["blackboard"]
        assert (
            historical["signals"]["0"]["triage_status"] == "skipped"
            and len(historical["signals"]) == 48
        )
        assert historical["slices"]["fast"]["status"] == "completed"
        assert ("slow" in historical["function_summaries"]) == (write is summary)
        compact_bytes = len((write.state_data + json.dumps(write.checkpoint_metadata)).encode())
        full_bytes = len((write.state_data + json.dumps(historical)).encode())
        assert compact_bytes < full_bytes * 0.15


async def test_active_duration_across_worker_pause_resume_and_live_snapshots(
    api_env, tmp_path, monkeypatch
):
    from app.services.audit_engine import persistence
    from app.services.audit_engine.agents import orchestrator

    client, factory = api_env["client"], api_env["session_factory"]
    task_id = (
        await client.post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
    ).json()["id"]
    url = f"/api/v1/agent-tasks/{task_id}"
    clock = 1_700_000_000
    samples = []

    class Clock:
        @staticmethod
        def now(tz):
            return datetime.fromtimestamp(clock, tz)

    async def sample():
        task = (await client.get(url)).json()
        samples.append(
            (task["active_duration_ms"], datetime.fromisoformat(task["run_started_at"]).timestamp())
        )

    async def drive(self, resources, scratch):
        nonlocal clock
        await sample()
        clock += 2
        await self._save_orchestrator_checkpoint("phase", "sample")
        await sample()
        clock += 1
        self.status = "completed" if self.config.resume_state else "cancelled"

    monkeypatch.setattr(persistence, "datetime", Clock)
    monkeypatch.setattr(orchestrator, "monotonic", lambda: clock)
    monkeypatch.setattr(orchestrator.AuditOrchestrator, "_drive", drive)
    monkeypatch.setattr(persistence.LLMFactory, "create_adapter", lambda config: AsyncMock())
    loader = AsyncMock(return_value=tmp_path)
    start = clock
    await persistence.run_v2_task_worker(task_id, factory, workspace_loader=loader)
    clock += 86_400
    paused = (await client.get(url)).json()
    assert paused["status"] == "cancelled" and paused["active_duration_ms"] == 3000
    monkeypatch.setattr(agent_tasks, "_execute_agent_task", AsyncMock())
    assert (await client.post(url + "/resume")).status_code == 200
    resumed = clock
    await persistence.run_v2_task_worker(task_id, factory, resume=True, workspace_loader=loader)
    assert samples == [(0, start), (2000, start + 2), (3000, resumed), (5000, resumed + 2)]
    done = (await client.get(url)).json()
    assert done["status"] == "completed" and done["active_duration_ms"] == 6000
    assert (await load_resume_state(factory, task_id))["nodes"]["orchestrator"][
        "duration_ms"
    ] == 6000


async def test_startup_recovery_marks_only_orphaned_running_v2_tasks(api_env, monkeypatch):
    from app.main import recover_interrupted_v2_tasks

    factory = api_env["session_factory"]
    async with factory() as db:
        for key, version, status in (
            ("orphan", "v2", "running"),
            ("live", "v2", "running"),
            ("legacy", "v1", "running"),
            ("queued", "v2", "pending"),
        ):
            db.add(
                AgentTask(
                    id=key,
                    project_id=api_env["project"].id,
                    created_by=api_env["owner"].id,
                    engine_version=version,
                    status=status,
                )
            )
        await db.commit()
        monkeypatch.setitem(agent_tasks._running_asyncio_tasks, "live", asyncio.current_task())
        await recover_interrupted_v2_tasks(db)
        orphan = await db.get(AgentTask, "orphan")
        assert (
            orphan.status == "failed" and orphan.completed_at and "服务重启" in orphan.error_message
        )
        for key, expected in (("live", "running"), ("legacy", "running"), ("queued", "pending")):
            assert (await db.get(AgentTask, key)).status == expected


async def test_get_project_root_accepts_cancel_check_from_worker(monkeypatch):
    """Ensure _get_project_root matches run_v2_task_worker's workspace_loader call contract."""
    from app.api.v1.endpoints import agent_tasks as agent_tasks_ep

    captured = {}

    async def _fake_loader(project, task_id, **kwargs):
        captured["project"] = project
        captured["task_id"] = task_id
        captured["kwargs"] = kwargs
        return "/tmp/fake-workspace"

    monkeypatch.setattr(agent_tasks_ep, "load_project_workspace", _fake_loader)
    cancel_fn = lambda: False  # noqa: E731
    project = SimpleNamespace(id="proj-1", source_type="repository")

    root = await agent_tasks_ep._get_project_root(
        project,
        "task-123",
        branch_name="main",
        github_token="ghp_x",
        gitlab_token=None,
        gitea_token=None,
        cancel_check=cancel_fn,
    )
    assert root == "/tmp/fake-workspace"
    assert captured["kwargs"]["cancel_check"] is cancel_fn


def test_pg_sanitization_helpers():
    from app.services.audit_engine.persistence import _clamp, _clean_pg_value

    assert _clean_pg_value({"a\x00b": ["hello\x00world", ("x\x00y", 1)]}) == {
        "ab": ["helloworld", ["xy", 1]]
    }
    assert _clamp("abc\x00defgh", 5) == "abcde"
    assert _clamp(None, 5) is None


async def test_orchestrator_review_checkpoints_upsert_in_place(api_env):
    from app.services.audit_engine.persistence import load_resume_state, persist_checkpoint

    client, factory = api_env["client"], api_env["session_factory"]
    task_id = (
        await client.post("/api/v1/agent-tasks/", json={"project_id": api_env["project"].id})
    ).json()["id"]

    def make_review_record(name: str, iteration: int, finding_status: str) -> dict:
        return {
            "agent_id": "orchestrator",
            "agent_name": "Audit orchestrator",
            "agent_type": "orchestrator",
            "parent_agent_id": None,
            "iteration": iteration,
            "status": "running",
            "total_tokens": iteration * 100,
            "tool_calls": iteration,
            "findings_count": 1,
            "checkpoint_type": "review",
            "checkpoint_name": name,
            "state_data": {
                "version": 2,
                "phase": "critic" if name == "critic_batch" else "verification",
                "status": "running",
                "blackboard": {
                    "task_id": task_id,
                    "slices": {},
                    "signals": {},
                    "findings": {"f1": {"status": finding_status}},
                },
                "nodes": {
                    "orchestrator": {
                        "agent_id": "orchestrator",
                        "role": "orchestrator",
                        "name": "Audit orchestrator",
                    }
                },
            },
        }

    for i in range(1, 5):
        await persist_checkpoint(
            factory, task_id, make_review_record("critic_batch", i, f"critic-{i}")
        )
    for i in range(5, 9):
        await persist_checkpoint(
            factory, task_id, make_review_record("verify_finding", i, f"verify-{i}")
        )

    async with factory() as db:
        rows = (
            (await db.execute(select(AgentCheckpoint).where(AgentCheckpoint.task_id == task_id)))
            .scalars()
            .all()
        )
        task = await db.get(AgentTask, task_id)
        assert len(rows) == 2
        assert {r.checkpoint_name for r in rows} == {"critic_batch", "verify_finding"}
        assert task.audit_plan["checkpoint_count"] == 2

    restored = await load_resume_state(factory, task_id)
    assert restored["blackboard"]["findings"]["f1"]["status"] == "verify-8"
