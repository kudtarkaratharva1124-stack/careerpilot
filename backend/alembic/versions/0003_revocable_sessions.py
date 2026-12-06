"""Add revocable signed-cookie sessions.

Revision ID: 0003_revocable_sessions
"""
from alembic import op
from app.models import AuthSession
revision="0003_revocable_sessions"
down_revision="0002_drafts_notifications"
branch_labels=None
depends_on=None
def upgrade(): AuthSession.__table__.create(bind=op.get_bind(),checkfirst=True)
def downgrade(): raise RuntimeError("CareerPilot session migrations are intentionally irreversible; restore a verified backup for rollback.")
