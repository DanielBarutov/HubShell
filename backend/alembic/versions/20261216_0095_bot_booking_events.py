"""Persist bot booking results and events in the reservation transaction."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_0095"
down_revision = "20261214_0094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reservation_bot_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        # Keep audit and retry results even after an operator deletes the reservation.
        sa.Column("reservation_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("actor_bot_id", sa.String(72), nullable=False),
        sa.Column("origin_bot_id", sa.String(72)),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("happened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workstation_ids", sa.JSON(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "client_id", "actor_bot_id", "key_hash", name="uq_bot_booking_actor_key"
        ),
        sa.CheckConstraint(
            "event_type IN ('created', 'cancelled')", name="ck_bot_booking_event_type"
        ),
    )
    op.create_index(
        "ix_bot_booking_created_event",
        "reservation_bot_events",
        ["reservation_id"],
        unique=True,
        postgresql_where=sa.text("event_type = 'created'"),
    )
    op.create_index(
        "ix_reservations_client_created_id", "reservations", ["client_id", "created_at", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_reservations_client_created_id", table_name="reservations")
    op.drop_table("reservation_bot_events")
