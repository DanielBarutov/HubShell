"""Give reservation bot events a commit-safe feed order."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_0097"
down_revision = "20261216_0096"
branch_labels = None
depends_on = None

_EVENTS = "reservation_bot_events"
_REASONS = "reservation_bot_cancel_reasons"


def upgrade() -> None:
    op.add_column(_EVENTS, sa.Column("feed_position", sa.BigInteger()))
    # ALTER TABLE holds the table lock until commit, including the backfill.
    op.execute(
        "WITH ordered AS (SELECT id, row_number() OVER (ORDER BY happened_at, id) AS position"
        " FROM reservation_bot_events) UPDATE reservation_bot_events AS event"
        " SET feed_position = ordered.position FROM ordered WHERE event.id = ordered.id"
    )
    op.alter_column(_EVENTS, "feed_position", nullable=False)
    op.create_index("uq_bot_event_feed_position", _EVENTS, ["feed_position"], unique=True)
    op.create_index("ix_bot_event_origin_position", _EVENTS, ["origin_bot_id", "feed_position"])
    op.create_index(
        "uq_bot_event_staff_cancellation",
        _EVENTS,
        ["reservation_id"],
        unique=True,
        postgresql_where=sa.text("event_type = 'cancelled' AND staff_user_id IS NOT NULL"),
    )
    op.create_table(
        _REASONS,
        sa.Column(
            "event_id",
            sa.Uuid(),
            sa.ForeignKey(f"{_EVENTS}.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("reason", sa.String(240), nullable=False),
    )
    op.execute(
        "CREATE TABLE reservation_bot_feed_counter ("
        "singleton boolean PRIMARY KEY CHECK (singleton), position bigint NOT NULL)"
    )
    op.execute(
        "INSERT INTO reservation_bot_feed_counter"
        " SELECT true, COALESCE(max(feed_position), 0) FROM reservation_bot_events"
    )
    # shortcut: one club-wide counter; partition if contention is measured.
    op.execute(
        """
        CREATE FUNCTION reservation_bot_assign_position() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE reservation_bot_feed_counter SET position = position + 1
            WHERE singleton RETURNING position INTO NEW.feed_position;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER reservation_bot_event_position BEFORE INSERT ON reservation_bot_events"
        " FOR EACH ROW EXECUTE FUNCTION reservation_bot_assign_position()"
    )


def downgrade() -> None:
    op.execute("LOCK TABLE reservation_bot_events IN ACCESS EXCLUSIVE MODE")
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM reservation_bot_events) THEN "
        "RAISE EXCEPTION 'Cannot downgrade a populated reservation bot event feed'; "
        "END IF; END $$"
    )
    op.execute("DROP TRIGGER reservation_bot_event_position ON reservation_bot_events")
    op.execute("DROP FUNCTION reservation_bot_assign_position()")
    op.drop_table("reservation_bot_feed_counter")
    op.drop_table(_REASONS)
    op.drop_index("uq_bot_event_staff_cancellation", table_name=_EVENTS)
    op.drop_index("ix_bot_event_origin_position", table_name=_EVENTS)
    op.drop_index("uq_bot_event_feed_position", table_name=_EVENTS)
    op.drop_column(_EVENTS, "feed_position")
