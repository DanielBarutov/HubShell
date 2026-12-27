"""Store operator-defined Windows game processes for loyalty."""

import sqlalchemy as sa
from alembic import op

revision = "20261227_0103"
down_revision = "20261227_0102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "client_loyalty_game_processes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(32), nullable=False),
        sa.Column("title", sa.String(128), nullable=False),
        sa.Column("process_name", sa.String(128), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="1"),
        sa.PrimaryKeyConstraint("id", name="pk_client_loyalty_game_processes"),
        sa.UniqueConstraint("key", name="uq_loyalty_process_key"),
        sa.UniqueConstraint("process_name", name="uq_loyalty_process_name"),
        sa.CheckConstraint(
            "btrim(title) <> '' AND length(title) <= 128",
            name="ck_loyalty_process_title",
        ),
        sa.CheckConstraint(
            "btrim(process_name) <> '' AND length(process_name) <= 128"
            " AND process_name LIKE '%.exe'",
            name="ck_loyalty_process_name",
        ),
        sa.CheckConstraint("revision >= 1", name="ck_loyalty_process_revision"),
    )


def downgrade() -> None:
    op.drop_table("client_loyalty_game_processes")
