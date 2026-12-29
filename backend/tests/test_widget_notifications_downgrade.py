import datetime
import uuid

import pytest
from sqlalchemy import text

import test_widget_notifications_migration as migration_tests

NOW = migration_tests.NOW
_run_migration = migration_tests._run_migration
legacy_schema = migration_tests.legacy_schema

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


@pytest.mark.parametrize(
    "rows,expected_enabled",
    [
        pytest.param([("Гостю", False, True, True, 1)], False, id="guests_only"),
        pytest.param([("Клиенту", True, False, False, 2)], False, id="clients_only"),
        pytest.param(
            [("Клиенту", True, False, True, 2), ("Гостю", False, True, True, 3)],
            True,
            id="both_texts_both_enabled",
        ),
        pytest.param(
            [("Клиенту", True, False, False, 2), ("Гостю", False, True, False, 3)],
            False,
            id="both_texts_both_disabled",
        ),
        pytest.param(
            [("Клиенту", True, False, True, 2), ("Гостю", False, True, False, 3)],
            True,
            id="both_texts_client_enabled",
        ),
        pytest.param(
            [("Клиенту", True, False, False, 2), ("Гостю", False, True, True, 3)],
            True,
            id="both_texts_guest_enabled",
        ),
    ],
)
async def test_migration_downgrade_requires_both_texts_and_any_enabled(
    rows: list[tuple[str, bool, bool, bool, int]],
    expected_enabled: bool,
    legacy_schema,
) -> None:
    """Проверяет downgrade: enabled нужен оба текста и хотя бы одно включённое уведомление."""
    connection = legacy_schema
    await connection.run_sync(_run_migration, "upgrade")
    for step, (message, clients, guests, enabled, revision) in enumerate(rows):
        timestamp = NOW + datetime.timedelta(seconds=step)
        await connection.execute(
            text("""
            INSERT INTO widget_notifications
                (id, enabled, audience_clients, audience_guests, duration_seconds,
                 text, qr_url, revision, created_at, updated_at)
            VALUES (:id, :enabled, :clients, :guests, 20, :message, '', :revision, :ts, :ts)
            """),
            {
                "id": uuid.uuid4(),
                "enabled": enabled,
                "clients": clients,
                "guests": guests,
                "message": message,
                "revision": revision,
                "ts": timestamp,
            },
        )
    await connection.run_sync(_run_migration, "downgrade")
    result = await connection.execute(
        text("SELECT enabled, account_text, guest_text FROM post_login_notification_settings")
    )
    legacy = result.mappings().one()
    assert legacy["enabled"] is expected_enabled
