import os
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.modules.auth.domain import Principal, SubjectType

GROUPS = "/api/v1/workstation-groups"
ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"


async def test_group_accent_update_preserves_omission_and_supports_explicit_reset(
    api_context,
) -> None:
    """Проверяет установку и сброс акцента, сохранение при пропуске поля, права и аудит."""
    app, client, headers = api_context.application, api_context.client, api_context.headers
    body = {"name": "VIP", "theme": "vip"}
    response = await client.post(GROUPS, headers=headers, json={**body, "accent_color": "#ff7a0b"})
    assert response.status_code == 201
    assert response.json()["accent_color"] == "#FF7A0B"
    url = f"{GROUPS}/{response.json()['id']}"
    legacy = await client.post(GROUPS, headers=headers, json={"name": "Standard"})
    assert legacy.status_code == 201
    assert legacy.json()["accent_color"] is None
    assert (await client.put(url, json={**body, "accent_color": None})).status_code == 401
    token, _ = app.state.jwt_service.issue_access_token(
        Principal("operator-no-manage", SubjectType.OPERATOR, frozenset(), frozenset())
    )
    denied = await client.put(
        url, headers={"Authorization": f"Bearer {token}"}, json={**body, "accent_color": None}
    )
    assert denied.status_code == 403
    for invalid in ("", "FF7A0B", "#f80", "#FF7A0B00", "#ZZ0000", "#FF7A0B\n", " #FF7A0B", 123):
        response = await client.put(url, headers=headers, json={**body, "accent_color": invalid})
        assert response.status_code == (422 if invalid == 123 else 400)
    response = await client.put(url, headers=headers, json={**body, "theme": "neon"})
    assert response.raise_for_status().json()["accent_color"] == "#FF7A0B"
    groups = (await client.get(GROUPS, headers=headers)).raise_for_status().json()
    assert next(item for item in groups if item["id"] == "vip")["accent_color"] == "#FF7A0B"
    response = await client.put(
        url, headers=headers, json={**body, "theme": "neon", "accent_color": None}
    )
    assert response.raise_for_status().json()["accent_color"] is None
    assert response.json()["theme"] == "neon"
    events = await app.state.audit_repository.list_recent()
    assert {(e.action, e.actor_id, e.status_code) for e in events if e.resource_path == url} >= {
        ("PUT", "operator-no-manage", 403),
        ("PUT", "dev-operator", 200),
    }


@pytest.mark.integration
@pytest.mark.postgres
async def test_group_accent_migration_preserves_existing_theme_and_wallpaper() -> None:
    """Миграция оставляет старой группе цвет темы и прежние обои при обновлении и откате."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN for PostgreSQL migration checks")
    scripts = ScriptDirectory(str(ALEMBIC_DIR))
    migration = scripts.get_revision("20261214_0094").module
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection, connection.begin():
            # Временная таблица скрывает настоящую таблицу только в этом соединении.
            await connection.execute(
                text("""
                CREATE TEMP TABLE workstation_groups (
                    id text PRIMARY KEY, theme text NOT NULL, wallpaper_content bytea
                ) ON COMMIT DROP
            """)
            )
            await connection.execute(
                text("INSERT INTO workstation_groups VALUES ('vip', 'vip', :wallpaper)"),
                {"wallpaper": b"original-image-bytes"},
            )

            def migrate(sync_connection, action):
                with Operations.context(MigrationContext.configure(sync_connection)):
                    action()

            await connection.run_sync(migrate, migration.upgrade)
            row = await connection.execute(
                text("SELECT theme, wallpaper_content, accent_color FROM workstation_groups")
            )
            assert row.one() == ("vip", b"original-image-bytes", None)
            await connection.execute(
                text("UPDATE workstation_groups SET accent_color = '#F80A11' WHERE id = 'vip'")
            )
            await connection.run_sync(migrate, migration.downgrade)
            row = await connection.execute(text("SELECT * FROM workstation_groups"))
            assert list(row.keys()) == ["id", "theme", "wallpaper_content"]
            assert row.one() == ("vip", "vip", b"original-image-bytes")
    finally:
        await engine.dispose()
