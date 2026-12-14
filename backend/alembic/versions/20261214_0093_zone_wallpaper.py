"""Store one wallpaper per workstation group."""

import sqlalchemy as sa
from alembic import op

revision = "20261214_0093"
down_revision = "20261205_0092"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workstation_groups", sa.Column("wallpaper_id", sa.Uuid()))
    op.add_column("workstation_groups", sa.Column("wallpaper_sha256", sa.String(64)))
    op.add_column("workstation_groups", sa.Column("wallpaper_media_type", sa.String(10)))
    op.add_column("workstation_groups", sa.Column("wallpaper_content", sa.LargeBinary()))


def downgrade() -> None:
    for column in ("wallpaper_content", "wallpaper_media_type", "wallpaper_sha256", "wallpaper_id"):
        op.drop_column("workstation_groups", column)
