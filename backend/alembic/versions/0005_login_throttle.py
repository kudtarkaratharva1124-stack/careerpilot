"""Persist login throttling across API instances."""
from alembic import op
from app.models import AuthThrottle
revision="0005_login_throttle"
down_revision="0004_legacy_import_receipts"
branch_labels=None
depends_on=None
def upgrade(): AuthThrottle.__table__.create(bind=op.get_bind(),checkfirst=True)
def downgrade(): raise RuntimeError("Login throttle state is retained; restore a verified backup for rollback.")
