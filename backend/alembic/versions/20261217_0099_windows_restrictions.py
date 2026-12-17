"""Store zone Windows restrictions and the PC's last report."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_0099"
down_revision = "20261216_0098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workstation_groups", sa.Column("windows_restrictions", sa.JSON()))
    op.add_column("workstations", sa.Column("windows_restrictions_report", sa.JSON()))


def downgrade() -> None:
    op.drop_column("workstations", "windows_restrictions_report")
    op.drop_column("workstation_groups", "windows_restrictions")
