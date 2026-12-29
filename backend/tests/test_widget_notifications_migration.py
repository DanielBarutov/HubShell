import datetime
import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from _widget_notification_helpers import NOW

pytestmark = [pytest.mark.postgres, pytest.mark.integration]

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1] / "alembic/versions/20261229_0107_widget_notifications.py"
)
spec = importlib.util.spec_from_file_location("widget_notifications_migration", MIGRATION_PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def _run_migration(connection: object, action: str) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, action)()


@pytest.fixture
async def legacy_schema():
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run widget notifications PostgreSQL tests")
    engine = create_async_engine(dsn)
    schema = f"widget_notifications_migration_{uuid.uuid4().hex}"
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            await connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            await connection.execute(
                text("""
                CREATE TABLE post_login_notification_settings (
                    id integer PRIMARY KEY,
                    enabled boolean NOT NULL DEFAULT false,
                    account_text varchar(512) NOT NULL DEFAULT '',
                    guest_text varchar(512) NOT NULL DEFAULT '',
                    qr_url varchar(1024) NOT NULL DEFAULT '',
                    revision bigint NOT NULL DEFAULT 0,
                    updated_at timestamptz,
                    CONSTRAINT ck_post_login_notification_singleton CHECK (id = 1),
                    CONSTRAINT ck_post_login_notification_revision CHECK (revision >= 0)
                )
                """)
            )
            try:
                yield connection
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_migration_upgrade_transfers_legacy_settings_and_downgrade_restores(
    legacy_schema,
) -> None:
    """Проверяет upgrade 0107, перенос старой настройки, downgrade и повторный upgrade."""
    connection = legacy_schema
    await connection.execute(
        text("""
        INSERT INTO post_login_notification_settings
            (id, enabled, account_text, guest_text, qr_url, revision, updated_at)
        VALUES (1, true, 'Для клиентов', 'Для гостей', 'https://example.com/legacy', 3, :now)
        """),
        {"now": NOW},
    )

    await connection.run_sync(_run_migration, "upgrade")
    assert (
        await connection.scalar(text("SELECT to_regclass('post_login_notification_settings')"))
        is None
    )
    rows = (
        (
            await connection.execute(
                text("""
            SELECT enabled, audience_clients, audience_guests, duration_seconds, text,
                   qr_url, revision, created_at, updated_at
            FROM widget_notifications ORDER BY created_at, id
            """)
            )
        )
        .mappings()
        .all()
    )
    assert len(rows) == 2
    assert rows[0]["enabled"] is True
    assert rows[0]["audience_clients"] is True
    assert rows[0]["audience_guests"] is False
    assert rows[0]["duration_seconds"] == 20
    assert rows[0]["text"] == "Для клиентов"
    assert rows[0]["qr_url"] == "https://example.com/legacy"
    assert rows[0]["revision"] == 3
    assert rows[0]["created_at"] == NOW
    assert rows[1]["audience_clients"] is False
    assert rows[1]["audience_guests"] is True
    assert rows[1]["duration_seconds"] == 20
    assert rows[1]["text"] == "Для гостей"
    assert rows[1]["qr_url"] == ""
    assert rows[1]["created_at"] == NOW + datetime.timedelta(microseconds=1)

    await connection.run_sync(_run_migration, "downgrade")
    assert await connection.scalar(text("SELECT to_regclass('widget_notifications')")) is None
    legacy = (
        (
            await connection.execute(
                text("""
            SELECT id, enabled, account_text, guest_text, qr_url, revision, updated_at
            FROM post_login_notification_settings
            """)
            )
        )
        .mappings()
        .one()
    )
    assert legacy["id"] == 1
    assert legacy["enabled"] is True
    assert legacy["account_text"] == "Для клиентов"
    assert legacy["guest_text"] == "Для гостей"
    assert legacy["qr_url"] == "https://example.com/legacy"
    assert legacy["revision"] == 3
    assert legacy["updated_at"] == NOW + datetime.timedelta(microseconds=1)

    await connection.run_sync(_run_migration, "upgrade")
    restored = (
        await connection.execute(text("SELECT text, qr_url FROM widget_notifications"))
    ).all()
    assert set(restored) == {
        ("Для клиентов", "https://example.com/legacy"),
        ("Для гостей", ""),
    }


@pytest.mark.parametrize(
    "enabled,account_text,guest_text,qr_url,revision,expected",
    [
        pytest.param(
            True,
            "Клиентам",
            "Гостям",
            "ftp://invalid-legacy",
            0,
            [
                ("Клиентам", True, False, "", 1, True),
                ("Гостям", False, True, "", 1, True),
            ],
            id="invalid_qr_and_zero_revision",
        ),
        pytest.param(
            False,
            "   ",
            " _only_guests  ",
            "https://example.com/ignored",
            2,
            [("_only_guests", False, True, "", 2, False)],
            id="blank_account_text_and_disabled",
        ),
        pytest.param(
            True,
            "  ",
            " ",
            "",
            1,
            [],
            id="both_texts_blank",
        ),
        pytest.param(
            True,
            "Клиентам",
            "Гостям",
            "https://example.com:notaport/",
            1,
            [
                ("Клиентам", True, False, "", 1, True),
                ("Гостям", False, True, "", 1, True),
            ],
            id="invalid_port_qr",
        ),
    ],
)
async def test_migration_handles_legacy_edge_cases(
    enabled: bool,
    account_text: str,
    guest_text: str,
    qr_url: str,
    revision: int,
    expected: list[tuple[str, bool, bool, str, int, bool]],
    legacy_schema,
) -> None:
    """Проверяет отбрасывание невалидного QR, пустые тексты и флаг включения при переносе."""
    connection = legacy_schema
    await connection.execute(
        text("""
        INSERT INTO post_login_notification_settings
            (id, enabled, account_text, guest_text, qr_url, revision, updated_at)
        VALUES (1, :enabled, :account_text, :guest_text, :qr_url, :revision, :now)
        """),
        {
            "enabled": enabled,
            "account_text": account_text,
            "guest_text": guest_text,
            "qr_url": qr_url,
            "revision": revision,
            "now": NOW,
        },
    )
    await connection.run_sync(_run_migration, "upgrade")
    rows = (
        await connection.execute(
            text("""
            SELECT text, audience_clients, audience_guests, qr_url, revision, enabled
            FROM widget_notifications ORDER BY created_at, id
            """)
        )
    ).all()
    assert rows == expected


@pytest.mark.parametrize(
    "rows,expected_enabled",
    [
        pytest.param([("Гостю", False, True, True, 1)], False, id="guests_only"),
        pytest.param([("Клиенту", True, False, False, 2)], False, id="clients_only"),
        pytest.param(
            [("Клиенту", True, False, True, 2), ("Гостю", False, True, True, 3)],
            True,
            id="both_texts",
        ),
    ],
)
async def test_migration_downgrade_requires_both_texts_for_enabled(
    rows: list[tuple[str, bool, bool, bool, int]],
    expected_enabled: bool,
    legacy_schema,
) -> None:
    """Проверяет, что downgrade включает старую настройку только при наличии обоих текстов."""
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
