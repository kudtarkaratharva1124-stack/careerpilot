"""Persist the discovery interval across worker processes."""

import sqlalchemy as sa
from alembic import op

revision = "0006_scheduler_state"
down_revision = "0005_login_throttle"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "scheduler_state",
        sa.Column("task", sa.String(40), primary_key=True),
        sa.Column("last_started_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("scheduler_state")
