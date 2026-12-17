"""Separate bot guest ownership from club accounts."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_0098"
down_revision = "20261216_0097"
branch_labels = None
depends_on = None

_EVENTS = "reservation_bot_events"
_REQUESTS = "reservation_night_requests"


def upgrade() -> None:
    for table in (_EVENTS, _REQUESTS):
        op.add_column(table, sa.Column("guest_owner", sa.String(64)))
        op.alter_column(table, "client_id", nullable=True)
        op.create_check_constraint(
            f"ck_{table}_owner",
            table,
            "(client_id IS NULL) <> (guest_owner IS NULL)",
        )
    op.create_index(
        "uq_bot_guest_actor_key",
        _EVENTS,
        ["guest_owner", "actor_bot_id", "key_hash"],
        unique=True,
        postgresql_where=sa.text("guest_owner IS NOT NULL"),
    )
    op.create_index(
        "ix_bot_guest_booking_origin",
        _EVENTS,
        ["guest_owner", "origin_bot_id", "reservation_id"],
        postgresql_where=sa.text("event_type IN ('created', 'night_approved')"),
    )
    op.create_index(
        "ix_bot_guest_night_pending",
        _REQUESTS,
        ["guest_owner", "origin_bot_id", "start_at"],
        postgresql_where=sa.text("status = 'pending' AND guest_owner IS NOT NULL"),
    )


def downgrade() -> None:
    # Do not orphan reservations or erase the guest audit and replay results.
    op.execute(f"LOCK TABLE {_EVENTS}, {_REQUESTS} IN ACCESS EXCLUSIVE MODE")
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM {_EVENTS} WHERE guest_owner IS NOT NULL)"
        f" OR EXISTS (SELECT 1 FROM {_REQUESTS} WHERE guest_owner IS NOT NULL) THEN "
        "RAISE EXCEPTION 'Cannot downgrade with persisted bot guest ownership'; END IF; END $$"
    )
    op.drop_index("ix_bot_guest_night_pending", table_name=_REQUESTS)
    op.drop_index("ix_bot_guest_booking_origin", table_name=_EVENTS)
    op.drop_index("uq_bot_guest_actor_key", table_name=_EVENTS)
    for table in (_EVENTS, _REQUESTS):
        op.drop_constraint(f"ck_{table}_owner", table, type_="check")
        op.alter_column(table, "client_id", nullable=False)
        op.drop_column(table, "guest_owner")
