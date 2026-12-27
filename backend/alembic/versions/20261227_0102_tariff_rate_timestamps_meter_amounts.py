"""Track zone rate timestamps and exact meter gross/discount amounts."""

import sqlalchemy as sa
from alembic import op

revision = "20261227_0102"
down_revision = "20261223_0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workstation_groups",
        sa.Column("per_minute_rate_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE workstation_groups "
            "SET per_minute_rate_updated_at = updated_at "
            "WHERE per_minute_rate_updated_at IS NULL"
        )
    )
    op.add_column(
        "session_meters",
        sa.Column(
            "billed_before_discount_cents",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "session_meters",
        sa.Column(
            "billed_discount_cents",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "session_meters",
        sa.Column(
            "discount_percent_bps",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "session_meters",
        sa.Column("discount_category", sa.String(64), nullable=True),
    )
    op.alter_column("session_meters", "billed_before_discount_cents", server_default=None)
    op.alter_column("session_meters", "billed_discount_cents", server_default=None)
    op.alter_column("session_meters", "discount_percent_bps", server_default=None)


def downgrade() -> None:
    op.drop_column("session_meters", "discount_category")
    op.drop_column("session_meters", "discount_percent_bps")
    op.drop_column("session_meters", "billed_discount_cents")
    op.drop_column("session_meters", "billed_before_discount_cents")
    op.drop_column("workstation_groups", "per_minute_rate_updated_at")
