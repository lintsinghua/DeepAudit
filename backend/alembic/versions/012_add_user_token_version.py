"""Track the version of each user's issued access tokens."""

import sqlalchemy as sa
from alembic import op

revision = "012_add_user_token_version"
down_revision = "011_add_agent_events_seq_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("users", "token_version")
