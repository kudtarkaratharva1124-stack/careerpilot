"""Ensure draft fingerprints and notification worker tables exist.

Revision ID: 0002_drafts_notifications
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from app.models import Artifact, JobApplication, Notification, Reminder
revision="0002_drafts_notifications"
down_revision="0001_secure_careerpilot"
branch_labels=None
depends_on=None

def upgrade():
    bind=op.get_bind(); inspector=inspect(bind)
    if "applications" in inspector.get_table_names():
        cols={c["name"] for c in inspector.get_columns("applications")}
        if "resume_hash" not in cols: op.add_column("applications", sa.Column("resume_hash",sa.String(64),nullable=False,server_default=""))
        if "cover_letter" not in cols: op.add_column("applications", sa.Column("cover_letter",sa.Text(),nullable=False,server_default=""))
    if "artifacts" in inspector.get_table_names() and "source_resume_id" not in {c["name"] for c in inspector.get_columns("artifacts")}:
        with op.batch_alter_table("artifacts") as batch:
            batch.add_column(sa.Column("source_resume_id",sa.Integer(),sa.ForeignKey("resume_sources.id",ondelete="SET NULL"),nullable=True))
    Notification.__table__.create(bind=bind,checkfirst=True)
    Reminder.__table__.create(bind=bind,checkfirst=True)
def downgrade():
    raise RuntimeError("CareerPilot data migrations are intentionally irreversible; restore a verified backup for rollback.")
