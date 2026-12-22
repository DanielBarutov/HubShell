"""Drop the temporary Clients loyalty game intervals table."""

import sqlalchemy as sa
from alembic import op

revision = "20261223_0101"
down_revision = "20261222_0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_loyalty_game_interval_client_game", table_name="client_loyalty_game_intervals"
    )
    op.drop_table("client_loyalty_game_intervals")


def downgrade() -> None:
    op.create_table(
        "client_loyalty_game_intervals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("game_key", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "client_id",
            "session_id",
            "game_key",
            "started_at",
            "ended_at",
            name="uq_loyalty_game_interval",
        ),
        sa.CheckConstraint("ended_at > started_at", name="ck_loyalty_game_interval_bounds"),
    )
    op.create_index(
        "ix_loyalty_game_interval_client_game",
        "client_loyalty_game_intervals",
        ["client_id", "game_key", "started_at"],
    )
