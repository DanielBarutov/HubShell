"""Store confirmed game launch intervals owned by Sessions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20261219_0101"
down_revision = "20261218_0100"
branch_labels = None
depends_on = None

_TABLE = "game_launch_intervals"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("event_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("operation_id", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("session_id", UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", UUID(as_uuid=True), nullable=False),
        sa.Column("device_id", sa.String(128), nullable=False),
        sa.Column("game_key", sa.String(64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("started_at < ended_at", name="ck_game_launch_interval_bounds"),
    )
    op.create_index("ix_game_launch_intervals_period", _TABLE, ["started_at", "ended_at"])
    op.create_index(
        "ix_game_launch_intervals_client_period",
        _TABLE,
        ["client_id", "started_at", "ended_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_game_launch_intervals_client_period", table_name=_TABLE)
    op.drop_index("ix_game_launch_intervals_period", table_name=_TABLE)
    op.drop_table(_TABLE)
