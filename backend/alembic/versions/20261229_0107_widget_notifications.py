"""Replace post-login notification settings with widget notifications."""

import datetime
import uuid

import sqlalchemy as sa
from alembic import op

from gameclub_backend.modules.widget_notifications.domain import (
    MAX_QR_URL_LENGTH,
    MAX_TEXT_LENGTH,
    MIGRATION_DURATION_SECONDS,
    validate_qr_url,
)

revision = "20261229_0107"
down_revision = "20261229_0106"
branch_labels = None
depends_on = None

legacy_settings = sa.table(
    "post_login_notification_settings",
    sa.column("id", sa.Integer()),
    sa.column("enabled", sa.Boolean()),
    sa.column("account_text", sa.String(MAX_TEXT_LENGTH)),
    sa.column("guest_text", sa.String(MAX_TEXT_LENGTH)),
    sa.column("qr_url", sa.String(MAX_QR_URL_LENGTH)),
    sa.column("revision", sa.BigInteger()),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)

widget_notifications = sa.table(
    "widget_notifications",
    sa.column("id", sa.dialects.postgresql.UUID(as_uuid=True)),
    sa.column("enabled", sa.Boolean()),
    sa.column("audience_clients", sa.Boolean()),
    sa.column("audience_guests", sa.Boolean()),
    sa.column("duration_seconds", sa.Integer()),
    sa.column("text", sa.String(MAX_TEXT_LENGTH)),
    sa.column("qr_url", sa.String(MAX_QR_URL_LENGTH)),
    sa.column("revision", sa.BigInteger()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def _create_legacy_table() -> None:
    op.create_table(
        "post_login_notification_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("account_text", sa.String(MAX_TEXT_LENGTH), nullable=False, server_default=""),
        sa.Column("guest_text", sa.String(MAX_TEXT_LENGTH), nullable=False, server_default=""),
        sa.Column("qr_url", sa.String(MAX_QR_URL_LENGTH), nullable=False, server_default=""),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_post_login_notification_singleton"),
        sa.CheckConstraint("revision >= 0", name="ck_post_login_notification_revision"),
    )


def upgrade() -> None:
    op.create_table(
        "widget_notifications",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("audience_clients", sa.Boolean(), nullable=False),
        sa.Column("audience_guests", sa.Boolean(), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(MAX_TEXT_LENGTH), nullable=False),
        sa.Column("qr_url", sa.String(MAX_QR_URL_LENGTH), nullable=False, server_default=""),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "duration_seconds BETWEEN 1 AND 86400",
            name="ck_widget_notifications_duration",
        ),
        sa.CheckConstraint("revision >= 1", name="ck_widget_notifications_revision"),
        sa.CheckConstraint(
            "audience_clients OR audience_guests",
            name="ck_widget_notifications_audience",
        ),
    )

    bind = op.get_bind()
    legacy = bind.execute(sa.select(legacy_settings)).mappings().first()
    if legacy is not None:
        created_at = legacy["updated_at"] or datetime.datetime.now(datetime.UTC)
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=datetime.UTC)
        revision = max(int(legacy["revision"] or 0), 1)
        qr_url = (legacy["qr_url"] or "").strip()
        try:
            validate_qr_url(qr_url)
        except (TypeError, ValueError, AttributeError):
            qr_url = ""

        entries: list[tuple[str, bool, bool, str, datetime.datetime]] = []
        account_text = (legacy["account_text"] or "").strip()
        guest_text = (legacy["guest_text"] or "").strip()
        if account_text:
            entries.append((account_text, True, False, qr_url, created_at))
        if guest_text:
            # Сдвиг на микросекунду фиксирует порядок клиент -> гость при одном updated_at.
            entries.append(
                (
                    guest_text,
                    False,
                    True,
                    "",
                    created_at + datetime.timedelta(microseconds=1),
                )
            )
        if entries:
            bind.execute(
                sa.insert(widget_notifications).values(
                    [
                        {
                            "id": uuid.uuid4(),
                            "enabled": bool(legacy["enabled"]),
                            "audience_clients": audience_clients,
                            "audience_guests": audience_guests,
                            "duration_seconds": MIGRATION_DURATION_SECONDS,
                            "text": text,
                            "qr_url": url,
                            "revision": revision,
                            "created_at": timestamp,
                            "updated_at": timestamp,
                        }
                        for text, audience_clients, audience_guests, url, timestamp in entries
                    ]
                )
            )
    op.drop_table("post_login_notification_settings")


def downgrade() -> None:
    _create_legacy_table()
    bind = op.get_bind()
    rows = (
        bind.execute(
            sa.select(widget_notifications).order_by(
                widget_notifications.c.created_at, widget_notifications.c.id
            )
        )
        .mappings()
        .all()
    )
    client_row = next((row for row in rows if row["audience_clients"]), None)
    guest_row = next((row for row in rows if row["audience_guests"]), None)
    sources = [row for row in (client_row, guest_row) if row is not None]
    account_text = (client_row or {}).get("text") or ""
    guest_text = (guest_row or {}).get("text") or ""
    bind.execute(
        sa.insert(legacy_settings).values(
            id=1,
            enabled=bool(
                account_text
                and guest_text
                and ((client_row or {}).get("enabled") or (guest_row or {}).get("enabled"))
            ),
            account_text=account_text,
            guest_text=guest_text,
            qr_url=(client_row or {}).get("qr_url") or "",
            revision=max((int(row["revision"]) for row in sources), default=0),
            updated_at=max((row["updated_at"] for row in sources), default=None),
        )
    )
    op.drop_table("widget_notifications")
