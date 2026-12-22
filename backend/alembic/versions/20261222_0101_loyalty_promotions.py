"""Store loyalty promotions, confirmed game intervals and issued rewards."""

import sqlalchemy as sa
from alembic import op

revision = "20261222_0101"
down_revision = "20261219_0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "client_loyalty_promotions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(128), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("condition", sa.String(32), nullable=False),
        sa.Column("game_key", sa.String(32)),
        sa.Column("threshold", sa.BigInteger(), nullable=False),
        sa.Column("reward_cents", sa.BigInteger(), nullable=False),
        sa.Column("repeatable", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "condition IN ('game_time', 'total_time', 'visits', 'streak', 'spend')",
            name="ck_loyalty_promotion_condition",
        ),
        sa.CheckConstraint(
            "threshold > 0 AND reward_cents > 0 AND reward_cents <= 1000000000000"
            " AND ends_at > starts_at",
            name="ck_loyalty_promotion_bounds",
        ),
        sa.CheckConstraint(
            "(condition = 'game_time') = (game_key IS NOT NULL)",
            name="ck_loyalty_promotion_game_key",
        ),
    )
    op.create_index(
        "ix_loyalty_promotion_created",
        "client_loyalty_promotions",
        ["created_at", "id"],
    )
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
    op.create_table(
        "client_loyalty_rewards",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), nullable=False),
        sa.Column("promotion_title", sa.String(128), nullable=False),
        sa.Column("achievement_number", sa.Integer(), nullable=False),
        sa.Column("reward_cents", sa.BigInteger(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bonus_operation_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint(
            "client_id",
            "promotion_id",
            "achievement_number",
            name="uq_loyalty_reward_achievement",
        ),
        sa.CheckConstraint(
            "achievement_number > 0 AND reward_cents > 0",
            name="ck_loyalty_reward_bounds",
        ),
    )
    op.create_index(
        "ix_loyalty_reward_client_issued",
        "client_loyalty_rewards",
        ["client_id", "issued_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_loyalty_reward_client_issued", table_name="client_loyalty_rewards")
    op.drop_table("client_loyalty_rewards")
    op.drop_index(
        "ix_loyalty_game_interval_client_game", table_name="client_loyalty_game_intervals"
    )
    op.drop_table("client_loyalty_game_intervals")
    op.drop_index("ix_loyalty_promotion_created", table_name="client_loyalty_promotions")
    op.drop_table("client_loyalty_promotions")
