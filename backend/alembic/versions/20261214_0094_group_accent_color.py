"""Store an optional workstation group accent color."""

import sqlalchemy as sa
from alembic import op

revision = "20261214_0094"
down_revision = "20261214_0093"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workstation_groups", sa.Column("accent_color", sa.String(7)))


def downgrade() -> None:
    op.drop_column("workstation_groups", "accent_color")
