"""Add details column to audit_events."""

import sqlalchemy as sa
from alembic import op

revision = "20261227_0104"
down_revision = "20261227_0103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("details", sa.String(1024), nullable=True))


def downgrade() -> None:
    op.drop_column("audit_events", "details")
