"""Add game saves settings singleton table."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261228_0105"
down_revision = "20261227_0104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "game_saves_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("smb_folder", sa.String(128), nullable=False, server_default=""),
        sa.Column("local_path", sa.String(512), nullable=False, server_default=""),
        sa.Column(
            "process_names",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_game_saves_singleton"),
        sa.CheckConstraint("revision >= 0", name="ck_game_saves_revision"),
    )


def downgrade() -> None:
    op.drop_table("game_saves_settings")
