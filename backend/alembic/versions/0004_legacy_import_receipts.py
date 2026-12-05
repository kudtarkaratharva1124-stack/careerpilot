"""Record explicit legacy data imports to avoid duplicating source rows."""
from alembic import op
from app.models import LegacyImport
revision="0004_legacy_import_receipts"
down_revision="0003_revocable_sessions"
branch_labels=None
depends_on=None
def upgrade(): LegacyImport.__table__.create(bind=op.get_bind(),checkfirst=True)
def downgrade(): raise RuntimeError("Legacy import receipts are retained to prevent duplicate imports; restore a verified backup for rollback.")
