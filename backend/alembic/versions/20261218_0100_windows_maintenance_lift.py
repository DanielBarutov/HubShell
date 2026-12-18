"""Grant the temporary Windows restrictions lift to a zone."""

import sqlalchemy as sa
from alembic import op

revision = "20261218_0100"
down_revision = "20261217_0099"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workstation_groups",
        sa.Column(
            "maintenance_lift_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("workstation_groups", "maintenance_lift_enabled")
