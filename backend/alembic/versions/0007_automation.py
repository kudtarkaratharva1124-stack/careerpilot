"""Add account-owned automation, integration and OAuth transaction state."""

from alembic import op
from app.models import AutomationControl, AutomationRecord, Integration, OAuthTransaction

revision = "0007_automation"
down_revision = "0006_scheduler_state"
branch_labels = None
depends_on = None


def upgrade():
    for model in (Integration, OAuthTransaction, AutomationRecord, AutomationControl):
        model.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    raise RuntimeError("Restore a verified backup to roll back integration data.")
