"""Store point coordinates for the workstation map."""

import sqlalchemy as sa
from alembic import op

revision = "20261205_0092"
down_revision = "20261116_0091"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workstations", sa.Column("map_position", sa.JSON(none_as_null=True)))


def downgrade() -> None:
    op.drop_column("workstations", "map_position")
