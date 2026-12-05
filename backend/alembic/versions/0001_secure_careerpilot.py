"""Create account-scoped CareerPilot schema while retaining legacy shared data.

Revision ID: 0001_secure_careerpilot
"""
from alembic import op
from sqlalchemy import inspect
from app.db import Base
from app import models
revision="0001_secure_careerpilot"
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    bind=op.get_bind(); inspector=inspect(bind); existing=set(inspector.get_table_names())
    # Keep legacy records intact and out of any user's account; they require an explicit owner-reviewed import.
    for old,new in (("profile","legacy_profile_unassigned"),("resume_sources","legacy_resume_sources_unassigned"),("applications","legacy_applications_unassigned")):
        if old in existing and not new in existing:
            cols={c["name"] for c in inspector.get_columns(old)}
            if old=="profile" and "user_id" not in cols: op.rename_table(old,new)
            elif old in ("resume_sources","applications") and "user_id" not in cols: op.rename_table(old,new)
    Base.metadata.create_all(bind=bind)
def downgrade():
    raise RuntimeError("CareerPilot account/data migrations are intentionally irreversible; restore a verified backup for rollback.")
