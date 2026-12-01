"""Index task event replay by task and sequence.

Revision ID: 011_add_agent_events_seq_index
Revises: 010_audit_v2_evolution
"""

from alembic import op

revision = "011_add_agent_events_seq_index"
down_revision = "010_audit_v2_evolution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_agent_events_task_id_sequence", "agent_events", ["task_id", "sequence"])


def downgrade() -> None:
    op.drop_index("ix_agent_events_task_id_sequence", table_name="agent_events")
