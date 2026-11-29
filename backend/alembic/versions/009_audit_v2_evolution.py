"""Extend the existing agent audit tables and add task-scoped v2 records.

Revision ID: 009_audit_v2_evolution
Revises: 008_add_files_with_findings
"""

import sqlalchemy as sa
from alembic.util import CommandError

from alembic import op

revision = "009_audit_v2_evolution"
down_revision = "008_add_files_with_findings"
branch_labels = None
depends_on = None


_AGENT_INDEX = "ix_agent_tree_nodes_agent_id"
_TASK_AGENT_UNIQUE = "uq_agent_tree_nodes_task_agent"
_FINDING_INDEXES = ("cwe_id", "critic_verdict", "verification_tier", "slice_id", "signal_id")


def _task_columns():
    return (
        sa.Column("engine_version", sa.String(16), nullable=False, server_default="v1"),
        sa.Column("engine_mode", sa.String(32), nullable=False, server_default="standard"),
        sa.Column("audit_profile", sa.String(32), nullable=False, server_default="standard"),
        sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="4"),
        sa.Column("repo_stats", sa.JSON()),
        sa.Column("attack_surface_summary", sa.JSON()),
        sa.Column("slices_total", sa.Integer(), server_default="0"),
        sa.Column("slices_completed", sa.Integer(), server_default="0"),
        sa.Column("signals_total", sa.Integer(), server_default="0"),
        sa.Column("signals_triaged", sa.Integer(), server_default="0"),
        sa.Column("findings_rejected_fp", sa.Integer(), server_default="0"),
        sa.Column("tokens_prompt", sa.Integer(), server_default="0"),
        sa.Column("tokens_completion", sa.Integer(), server_default="0"),
        sa.Column("tokens_cached", sa.Integer(), server_default="0"),
        sa.Column("estimated_cost_usd", sa.Float()),
    )


def _finding_columns():
    return (
        sa.Column("cwe_id", sa.String(32)),
        sa.Column("original_severity", sa.String(20)),
        sa.Column("evidence_chain", sa.JSON()),
        sa.Column("hard_gate_passed", sa.Boolean()),
        sa.Column("critic_verdict", sa.String(32)),
        sa.Column("critic_confidence", sa.Float()),
        sa.Column("critic_reasoning", sa.Text()),
        sa.Column("counter_evidence", sa.JSON()),
        sa.Column("attack_preconditions", sa.Text()),
        sa.Column("verification_tier", sa.String(32), nullable=False, server_default="unverified"),
        sa.Column("poc_output", sa.Text()),
        sa.Column("slice_id", sa.String(36)),
        sa.Column("signal_id", sa.String(36)),
    )


def _begin_sqlite_ddl():
    # sqlite3's legacy transaction mode otherwise autocommits DDL before the
    # first write. Keep schema changes and Alembic's revision stamp atomic.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def _upgrade_tree_nodes():
    inspector = sa.inspect(op.get_bind())
    constraints = inspector.get_unique_constraints("agent_tree_nodes")
    indexes = inspector.get_indexes("agent_tree_nodes")
    # Give an unnamed SQLite UNIQUE(agent_id) a name during batch reflection.
    convention = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
    with op.batch_alter_table("agent_tree_nodes", naming_convention=convention) as batch:
        for constraint in constraints:
            if constraint["column_names"] == ["agent_id"]:
                batch.drop_constraint(
                    constraint["name"] or "uq_agent_tree_nodes_agent_id", type_="unique"
                )
        for index in indexes:
            # PostgreSQL may also report a constraint's backing index here.
            if (
                index["unique"]
                and index["column_names"] == ["agent_id"]
                and not index.get("duplicates_constraint")
            ):
                batch.drop_index(index["name"])

        if not any(index["name"] == _AGENT_INDEX and not index["unique"] for index in indexes):
            batch.create_index(_AGENT_INDEX, ["agent_id"])
        if not any(constraint["name"] == _TASK_AGENT_UNIQUE for constraint in constraints):
            batch.create_unique_constraint(_TASK_AGENT_UNIQUE, ["task_id", "agent_id"])

        batch.add_column(sa.Column("role", sa.String(50)))
        batch.add_column(sa.Column("slice_id", sa.String(36)))
        batch.add_column(sa.Column("checkpoint_state", sa.JSON()))
        batch.create_foreign_key(
            "fk_agent_tree_nodes_slice_id",
            "audit_slices",
            ["slice_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_agent_tree_nodes_slice_id", ["slice_id"])


def upgrade() -> None:
    _begin_sqlite_ddl()
    op.create_table(
        "audit_slices",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(36),
            sa.ForeignKey("agent_tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("slice_key", sa.String(255), nullable=False),
        sa.Column("slice_type", sa.String(32), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("priority", sa.String(2), nullable=False, server_default="P1"),
        sa.Column("target_files", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("entry_points", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("signal_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("assigned_agent_id", sa.String(64)),
        sa.Column("findings_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "audit_sast_signals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(36),
            sa.ForeignKey("agent_tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("tool_name", sa.String(100), nullable=False),
        sa.Column("rule_id", sa.String(255), nullable=False),
        sa.Column("cwe_id", sa.String(32)),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("file_path", sa.String(500), nullable=False),
        sa.Column("line_start", sa.Integer()),
        sa.Column("line_end", sa.Integer()),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("snippet", sa.Text()),
        sa.Column("cluster_key", sa.String(500)),
        sa.Column("triage_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("linked_finding_id", sa.String(36)),
        sa.Column("raw_metadata", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "audit_blackboard_notes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(36),
            sa.ForeignKey("agent_tasks.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("note_type", sa.String(50), nullable=False),
        sa.Column("note_key", sa.String(500), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("author_agent_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Alter the parent in place. Dropping it for a SQLite batch copy would
    # cascade to findings, events, checkpoints and tree nodes.
    for column in _task_columns():
        op.add_column("agent_tasks", column)
    op.create_index("ix_agent_tasks_engine_version", "agent_tasks", ["engine_version"])

    with op.batch_alter_table("agent_findings") as batch:
        for column in _finding_columns():
            batch.add_column(column)
        batch.create_foreign_key(
            "fk_agent_findings_slice_id", "audit_slices", ["slice_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_agent_findings_signal_id",
            "audit_sast_signals",
            ["signal_id"],
            ["id"],
            ondelete="SET NULL",
        )
        for name in _FINDING_INDEXES:
            batch.create_index(f"ix_agent_findings_{name}", [name])

    op.execute(
        "UPDATE agent_findings SET verification_tier = 'legacy_verified' WHERE is_verified IS TRUE"
    )
    _upgrade_tree_nodes()
    op.add_column("agent_events", sa.Column("agent_id", sa.String(64)))
    op.add_column("agent_events", sa.Column("payload", sa.JSON()))
    op.create_index("ix_agent_events_agent_id", "agent_events", ["agent_id"])


def downgrade() -> None:
    _begin_sqlite_ddl()
    # Detect data that 008 cannot represent before removing any v2 fields.
    duplicate = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT agent_id FROM agent_tree_nodes GROUP BY agent_id "
                "HAVING COUNT(*) > 1 ORDER BY agent_id LIMIT 1"
            )
        )
        .scalar_one_or_none()
    )
    if duplicate is not None:
        raise CommandError(
            f"Cannot downgrade to {down_revision}: agent_id {duplicate!r} is used by multiple tasks. "
            "Resolve duplicate agent IDs before retrying."
        )

    with op.batch_alter_table("agent_tree_nodes") as batch:
        batch.drop_constraint(_TASK_AGENT_UNIQUE, type_="unique")
        batch.drop_index(_AGENT_INDEX)
        batch.create_index(_AGENT_INDEX, ["agent_id"], unique=True)
        batch.drop_index("ix_agent_tree_nodes_slice_id")
        batch.drop_constraint("fk_agent_tree_nodes_slice_id", type_="foreignkey")
        batch.drop_column("checkpoint_state")
        batch.drop_column("slice_id")
        batch.drop_column("role")

    with op.batch_alter_table("agent_findings") as batch:
        for name in _FINDING_INDEXES:
            batch.drop_index(f"ix_agent_findings_{name}")
        batch.drop_constraint("fk_agent_findings_signal_id", type_="foreignkey")
        batch.drop_constraint("fk_agent_findings_slice_id", type_="foreignkey")
        for column in _finding_columns():
            batch.drop_column(column.name)

    op.drop_index("ix_agent_events_agent_id", table_name="agent_events")
    op.drop_column("agent_events", "payload")
    op.drop_column("agent_events", "agent_id")
    op.drop_table("audit_blackboard_notes")
    op.drop_table("audit_sast_signals")
    op.drop_table("audit_slices")
    op.drop_index("ix_agent_tasks_engine_version", table_name="agent_tasks")
    for column in _task_columns():
        op.drop_column("agent_tasks", column.name)
