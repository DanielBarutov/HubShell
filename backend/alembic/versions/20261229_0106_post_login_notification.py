"""Add post-login notification settings singleton table."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_0106"
down_revision = "20261228_0105"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "post_login_notification_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("account_text", sa.String(512), nullable=False, server_default=""),
        sa.Column("guest_text", sa.String(512), nullable=False, server_default=""),
        sa.Column("qr_url", sa.String(1024), nullable=False, server_default=""),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_post_login_notification_singleton"),
        sa.CheckConstraint("revision >= 0", name="ck_post_login_notification_revision"),
    )


def downgrade() -> None:
    op.drop_table("post_login_notification_settings")
