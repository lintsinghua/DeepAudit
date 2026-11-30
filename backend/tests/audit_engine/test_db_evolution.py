"""Exercise the actual 008 and 009 revisions on a foreign-key-enforcing SQLite database."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy.orm import Session

from alembic import command, context
from app.models import (
    AgentEvent,
    AgentFinding,
    AgentTask,
    AgentTaskPhase,
    AgentTreeNode,
    AuditBlackboardNote,
    AuditProfile,
    AuditSastSignal,
    AuditSlice,
    CriticVerdict,
    EngineMode,
    VerificationTier,
)

V1 = "008_add_files_with_findings"
V2 = "009_audit_v2_evolution"
LEGACY_TABLES = (
    "agent_tasks",
    "agent_findings",
    "agent_events",
    "agent_tree_nodes",
    "agent_checkpoints",
)


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'audit.db'}")

    @sa.event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    # Supply a synchronous SQLite connection in place of env.py's configured
    # async production connection. Alembic still traverses and stamps the real revisions.
    def run_sqlite_env(_):
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()

    monkeypatch.setattr(ScriptDirectory, "run_env", run_sqlite_env)
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    try:
        command.upgrade(config, V1)
        yield engine, config
    finally:
        engine.dispose()


def seed_v1(engine):
    metadata = sa.MetaData()
    with engine.begin() as conn:
        metadata.reflect(conn, only=(*LEGACY_TABLES, "users", "projects"))
        tables = metadata.tables
        conn.execute(
            tables["users"].insert(),
            {
                "id": "owner",
                "email": "owner@example.test",
                "hashed_password": "test-hash",
            },
        )
        conn.execute(
            tables["projects"].insert(),
            {
                "id": "project",
                "name": "Example repository",
                "owner_id": "owner",
            },
        )
        conn.execute(
            tables["agent_tasks"].insert(),
            {
                "id": "v1-task",
                "project_id": "project",
                "created_by": "owner",
                "name": "Release audit",
                "branch_name": "release/3.8",
                "status": "completed",
                "current_phase": "reporting",
                "audit_scope": {"paths": ["src"]},
                "total_files": 18,
                "indexed_files": 18,
                "total_chunks": 41,
                "files_with_findings": 2,
                "findings_count": 2,
                "verified_count": 1,
                "false_positive_count": 0,
            },
        )
        for finding_id, verified in (("confirmed", True), ("unreviewed", False)):
            conn.execute(
                tables["agent_findings"].insert(),
                {
                    "id": finding_id,
                    "task_id": "v1-task",
                    "title": "Review configuration",
                    "vulnerability_type": "other",
                    "severity": "medium",
                    "file_path": f"src/{finding_id}.py",
                    "line_start": 12,
                    "is_verified": verified,
                    "status": "verified" if verified else "new",
                    "verification_result": {"confirmed": True} if verified else None,
                },
            )
        conn.execute(
            tables["agent_events"].insert(),
            {
                "id": "event",
                "task_id": "v1-task",
                "event_type": "finding_verified",
                "phase": "verification",
                "message": "Review complete",
                "finding_id": "confirmed",
                "sequence": 7,
                "event_metadata": {"source": "review"},
            },
        )
        conn.execute(
            tables["agent_tree_nodes"].insert(),
            {
                "id": "v1-node",
                "task_id": "v1-task",
                "agent_id": "root",
                "agent_name": "Coordinator",
                "agent_type": "orchestrator",
                "status": "completed",
                "knowledge_modules": ["config"],
            },
        )
        conn.execute(
            tables["agent_checkpoints"].insert(),
            {
                "id": "checkpoint",
                "task_id": "v1-task",
                "agent_id": "root",
                "agent_name": "Coordinator",
                "agent_type": "orchestrator",
                "status": "completed",
                "iteration": 3,
                "state_data": '{"phase":"reporting"}',
                "checkpoint_type": "final",
            },
        )
    return [tables[name] for name in LEGACY_TABLES]


def legacy_rows(conn, tables):
    # Tables reflected at 008 select precisely the old columns, including timestamps and JSON.
    return {table.name: conn.execute(table.select().order_by(table.c.id)).all() for table in tables}


def test_all_legacy_rows_survive_upgrade_and_downgrade(database):
    engine, config = database
    tables = seed_v1(engine)
    with engine.connect() as conn:
        before = legacy_rows(conn, tables)
        old_tables = sa.inspect(conn).get_table_names()

    command.upgrade(config, V2)
    with engine.connect() as conn:
        assert MigrationContext.configure(conn).get_current_revision() == V2
        assert legacy_rows(conn, tables) == before
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    with Session(engine) as session:
        assert session.get(AgentTask, "v1-task").engine_version == "v1"
        assert (
            session.get(AgentFinding, "confirmed").to_dict()["verification_tier"]
            == VerificationTier.LEGACY_VERIFIED
        )
        assert (
            session.get(AgentFinding, "unreviewed").verification_tier == VerificationTier.UNVERIFIED
        )
        event = session.get(AgentEvent, "event").to_sse_dict()
        assert event["metadata"] == {"source": "review"} and event["finding_id"] == "confirmed"
        assert event["sequence"] == 7 and event["type"] == "finding_verified"
        assert event["agent_id"] is None and event["payload"] is None

    command.downgrade(config, V1)
    with engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert MigrationContext.configure(conn).get_current_revision() == V1
        assert inspector.get_table_names() == old_tables
        for table in tables:
            assert [c["name"] for c in inspector.get_columns(table.name)] == list(table.c.keys())
        assert legacy_rows(conn, tables) == before
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert any(
            i["unique"] and i["column_names"] == ["agent_id"]
            for i in inspector.get_indexes("agent_tree_nodes")
        )


def test_v2_records_and_task_scoped_agent_ids(database):
    engine, config = database
    seed_v1(engine)
    command.upgrade(config, V2)
    evidence = [
        {
            "step": 1,
            "role": "source",
            "file_path": "src/config.py",
            "line_start": 12,
            "line_end": 12,
            "symbol": "read_config",
            "code_snippet": "config = read_config()",
            "explanation": "Reads settings.",
        }
    ]
    slice_ = AuditSlice(
        slice_key="config",
        slice_type="entrypoint_module",
        title="Configuration",
        target_files=["src/config.py"],
    )
    signal = AuditSastSignal(
        tool_name="semgrep",
        rule_id="config-review",
        severity="medium",
        file_path="src/config.py",
        line_start=12,
        message="Review configuration",
        raw_metadata={"scan": 1},
    )
    finding = AgentFinding(
        title="Configuration finding",
        vulnerability_type="other",
        severity="low",
        slice=slice_,
        signal=signal,
        cwe_id="CWE-16",
        original_severity="medium",
        evidence_chain=evidence,
        hard_gate_passed=True,
        critic_verdict=CriticVerdict.DOWNGRADED,
        critic_reasoning="Limited scope",
        critic_confidence=0.9,
        counter_evidence=[{"scope": "internal"}],
        attack_preconditions="Local access",
        verification_tier=VerificationTier.TIER_B_SCRIPT,
        poc_output="Check passed",
    )
    with Session(engine) as session:
        session.add(
            AgentTask(
                id="v2-task",
                project_id="project",
                created_by="owner",
                slices=[slice_],
                sast_signals=[signal],
                findings=[finding],
                blackboard_notes=[
                    AuditBlackboardNote(
                        note_type="entrypoint",
                        note_key="config",
                        payload={"path": "src/config.py"},
                        author_agent_id="root",
                    )
                ],
                tree_nodes=[
                    AgentTreeNode(
                        agent_id="root",
                        agent_name="Coordinator",
                        agent_type="agent",
                        role="architect",
                        slice=slice_,
                        checkpoint_state={"step": 2},
                    )
                ],
                events=[
                    AgentEvent(event_type="progress", agent_id="root", payload={"completed": 1})
                ],
            )
        )
        session.commit()

    # A fresh session exercises persisted relationships, generated IDs and JSON decoding.
    with Session(engine) as session:
        task = session.get(AgentTask, "v2-task")
        assert (
            task.engine_version,
            task.engine_mode,
            task.audit_profile,
            task.max_concurrency,
        ) == (
            "v2",
            EngineMode.STANDARD,
            AuditProfile.STANDARD,
            6,
        )
        assert task.progress_percentage == 0.0
        assert (
            task.slices[0].target_files == ["src/config.py"] and task.slices[0].status == "pending"
        )
        assert task.sast_signals[0].raw_metadata == {"scan": 1}
        assert task.blackboard_notes[0].payload == {"path": "src/config.py"}
        assert task.tree_nodes[0].checkpoint_state == {"step": 2}
        assert task.tree_nodes[0].slice_id == task.slices[0].id
        event = task.events[0].to_sse_dict()
        assert event["agent_id"] == "root" and event["payload"] == {"completed": 1}
        serialized = task.findings[0].to_dict()
        expected = {
            "title": "Configuration finding",
            "is_verified": False,
            "slice_id": task.slices[0].id,
            "signal_id": task.sast_signals[0].id,
            "cwe_id": "CWE-16",
            "original_severity": "medium",
            "evidence_chain": evidence,
            "hard_gate_passed": True,
            "critic_verdict": "downgraded",
            "critic_confidence": 0.9,
            "critic_reasoning": "Limited scope",
            "counter_evidence": [{"scope": "internal"}],
            "attack_preconditions": "Local access",
            "verification_tier": "tier_b_script",
            "poc_output": "Check passed",
        }
        assert {key: serialized[key] for key in expected} == expected
        assert set(
            session.scalars(
                sa.select(AgentTreeNode.task_id).where(AgentTreeNode.agent_id == "root")
            )
        ) == {
            "v1-task",
            "v2-task",
        }
        with pytest.raises(sa.exc.IntegrityError), session.begin_nested():
            session.add(
                AgentTreeNode(
                    task_id=task.id, agent_id="root", agent_name="Duplicate", agent_type="agent"
                )
            )
            session.flush()

    # 008 cannot represent both root IDs. Refuse before modifying the schema or data.
    with pytest.raises(CommandError, match="agent_id 'root'"):
        command.downgrade(config, V1)
    with Session(engine) as session:
        assert MigrationContext.configure(session.connection()).get_current_revision() == V2
        task = session.get(AgentTask, "v2-task")
        assert task.findings[0].evidence_chain == evidence
        task.tree_nodes[0].agent_id = "v2-root"
        session.commit()

    # Delete-orphan and SET NULL must preserve the review if its inputs are removed.
    with Session(engine) as session:
        task = session.get(AgentTask, "v2-task")
        task.slices.clear()
        task.sast_signals.clear()
        session.flush()
        session.expire_all()
        assert task.findings[0].slice_id is None and task.findings[0].signal_id is None
        assert task.tree_nodes[0].slice_id is None
        session.rollback()

    command.downgrade(config, V1)
    with engine.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT agent_id FROM agent_tree_nodes ORDER BY agent_id"
        ).scalars().all() == [
            "root",
            "v2-root",
        ]
        assert conn.exec_driver_sql("SELECT count(*) FROM agent_findings").scalar_one() == 3


@pytest.mark.parametrize("constraint_name", [None, "agent_tree_nodes_agent_id_key"])
def test_legacy_agent_id_unique_constraint(database, constraint_name):
    engine, config = database
    # Some 008 installations have an inline UNIQUE instead of 007's explicit unique index.
    with engine.begin() as conn:
        nodes = sa.Table("agent_tree_nodes", sa.MetaData(), autoload_with=conn)
        nodes.drop(conn)
        nodes.indexes.remove(
            next(i for i in nodes.indexes if i.name == "ix_agent_tree_nodes_agent_id")
        )
        nodes.append_constraint(sa.UniqueConstraint(nodes.c.agent_id, name=constraint_name))
        nodes.create(conn)

    command.upgrade(config, V2)
    inspector = sa.inspect(engine)
    assert [
        (c["name"], c["column_names"]) for c in inspector.get_unique_constraints("agent_tree_nodes")
    ] == [
        ("uq_agent_tree_nodes_task_agent", ["task_id", "agent_id"]),
    ]
    assert all(not i["unique"] for i in inspector.get_indexes("agent_tree_nodes"))


def test_failed_upgrade_preserves_008_for_retry(database):
    engine, config = database
    tables = seed_v1(engine)
    with engine.begin() as conn:
        # A legacy installation missing its global index can contain a pair
        # that even the new per-task constraint cannot represent.
        conn.exec_driver_sql("DROP INDEX ix_agent_tree_nodes_agent_id")
        conn.execute(
            sa.text(
                "INSERT INTO agent_tree_nodes (id, task_id, agent_id, agent_name, agent_type) "
                "VALUES ('extra-node', 'v1-task', 'root', 'Second coordinator', 'orchestrator')"
            )
        )
        before = legacy_rows(conn, tables)
        original_tables = sa.inspect(conn).get_table_names()

    with pytest.raises(sa.exc.IntegrityError):
        command.upgrade(config, V2)
    with engine.begin() as conn:
        assert MigrationContext.configure(conn).get_current_revision() == V1
        assert sa.inspect(conn).get_table_names() == original_tables
        assert legacy_rows(conn, tables) == before
        conn.exec_driver_sql(
            "UPDATE agent_tree_nodes SET agent_id = 'second' WHERE id = 'extra-node'"
        )

    command.upgrade(config, V2)
    with Session(engine) as session:
        assert {node.agent_id for node in session.get(AgentTask, "v1-task").tree_nodes} == {
            "root",
            "second",
        }


@pytest.mark.parametrize(
    ("phase", "completed", "total", "expected"),
    [
        (AgentTaskPhase.BASELINE, 0, 0, 5.0),
        (AgentTaskPhase.ARCHITECT, 0, 0, 15.0),
        (AgentTaskPhase.HUNTING, 0, 0, 20.0),
        (AgentTaskPhase.HUNTING, 1, 4, 32.5),
        (AgentTaskPhase.HUNTING, 4, 4, 70.0),
        (AgentTaskPhase.HUNTING, 5, 4, 70.0),
        (AgentTaskPhase.CRITIC, 4, 4, 75.0),
        (AgentTaskPhase.VERIFICATION, 4, 4, 87.5),
        (AgentTaskPhase.REPORTING, 4, 4, 97.5),
    ],
)
def test_v2_phase_progress(phase, completed, total, expected):
    task = AgentTask(
        engine_version="v2", current_phase=phase, slices_completed=completed, slices_total=total
    )
    assert task.progress_percentage == expected
