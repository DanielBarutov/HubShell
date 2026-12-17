"""Persist night requests, reusing reservation bot events for audit and retries."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_0096"
down_revision = "20261216_0095"
branch_labels = None
depends_on = None

_EVENTS = "reservation_bot_events"
_REQUESTS = "reservation_night_requests"
_NIGHT_EVENTS = (
    "'night_pending', 'night_approved', 'night_rejected', 'night_withdrawn', 'night_unavailable'"
)


def upgrade() -> None:
    op.create_table(
        _REQUESTS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("origin_bot_id", sa.String(72), nullable=False),
        sa.Column("workstation_id", sa.Uuid(), nullable=False),
        sa.Column("workstation_name", sa.String(), nullable=False),
        sa.Column("zone_id", sa.String(64), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        # Preserve the approval link even if an operator later deletes the booking.
        sa.Column("reservation_id", sa.Uuid(), unique=True),
        sa.Column("reason_code", sa.String(32)),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'withdrawn', 'unavailable')"
            " AND (status = 'approved') = (reservation_id IS NOT NULL)",
            name="ck_night_request_result",
        ),
    )
    pending = sa.text("status = 'pending'")
    op.create_index(
        "uq_night_request_pending",
        _REQUESTS,
        ["client_id", "workstation_id", "start_at"],
        unique=True,
        postgresql_where=pending,
    )
    op.create_index("ix_night_request_client_page", _REQUESTS, ["client_id", "created_at", "id"])
    op.create_index(
        "ix_night_request_queue_page", _REQUESTS, ["created_at", "id"], postgresql_where=pending
    )
    op.add_column(
        _EVENTS,
        sa.Column(
            "night_request_id",
            sa.Uuid(),
            sa.ForeignKey(f"{_REQUESTS}.id", name="fk_event_night_request"),
        ),
    )
    op.add_column(_EVENTS, sa.Column("reason_code", sa.String(32)))
    op.add_column(_EVENTS, sa.Column("staff_chat_id", sa.BigInteger()))
    op.add_column(_EVENTS, sa.Column("staff_user_id", sa.BigInteger()))
    op.alter_column(_EVENTS, "reservation_id", nullable=True)
    op.drop_constraint("ck_bot_booking_event_type", _EVENTS, type_="check")
    op.create_check_constraint(
        "ck_bot_booking_event_type",
        _EVENTS,
        "(event_type IN ('created', 'cancelled') AND night_request_id IS NULL"
        " AND reservation_id IS NOT NULL)"
        f" OR (event_type IN ({_NIGHT_EVENTS}) AND night_request_id IS NOT NULL"
        " AND (event_type = 'night_approved') = (reservation_id IS NOT NULL))",
    )
    op.create_index(
        "uq_bot_booking_staff_key",
        _EVENTS,
        ["actor_bot_id", "key_hash"],
        unique=True,
        postgresql_where=sa.text("staff_user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_night_request_resolution",
        _EVENTS,
        ["night_request_id"],
        unique=True,
        postgresql_where=sa.text("night_request_id IS NOT NULL AND event_type <> 'night_pending'"),
    )
    op.drop_index("ix_bot_booking_created_event", table_name=_EVENTS)
    op.create_index(
        "ix_bot_booking_created_event",
        _EVENTS,
        ["reservation_id"],
        unique=True,
        postgresql_where=sa.text("event_type IN ('created', 'night_approved')"),
    )


def downgrade() -> None:
    # Do not silently erase requests, audit or idempotency results.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM reservation_night_requests) THEN "
        "RAISE EXCEPTION 'Cannot downgrade with persisted night requests'; END IF; END $$"
    )
    op.drop_index("ix_bot_booking_created_event", table_name=_EVENTS)
    op.create_index(
        "ix_bot_booking_created_event",
        _EVENTS,
        ["reservation_id"],
        unique=True,
        postgresql_where=sa.text("event_type = 'created'"),
    )
    op.drop_index("uq_bot_booking_staff_key", table_name=_EVENTS)
    op.drop_index("uq_night_request_resolution", table_name=_EVENTS)
    op.drop_constraint("ck_bot_booking_event_type", _EVENTS, type_="check")
    op.create_check_constraint(
        "ck_bot_booking_event_type", _EVENTS, "event_type IN ('created', 'cancelled')"
    )
    op.alter_column(_EVENTS, "reservation_id", nullable=False)
    op.drop_column(_EVENTS, "staff_user_id")
    op.drop_column(_EVENTS, "staff_chat_id")
    op.drop_column(_EVENTS, "reason_code")
    op.drop_column(_EVENTS, "night_request_id")
    op.drop_table(_REQUESTS)
