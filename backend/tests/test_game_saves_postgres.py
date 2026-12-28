import datetime
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.modules.game_saves.domain import GameSavesSettings
from gameclub_backend.modules.game_saves.infrastructure.postgres import (
    GameSavesBase,
    PostgresGameSavesRepository,
)

pytestmark = pytest.mark.postgres


@pytest.mark.postgres
async def test_game_saves_postgres_repository_atomic_audit():
    """Проверяет сохранение строки настроек и аудита в PostgreSQL."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run game saves PostgreSQL tests")
    engine = create_async_engine(dsn)
    audit_id = uuid.uuid4()
    now = datetime.datetime.now(datetime.UTC)
    event = AuditEvent(
        audit_id,
        "game-saves-operator",
        "game_saves.settings_updated",
        "/api/v1/game-saves/settings",
        "success",
        200,
        None,
        now,
        "{}",
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(GameSavesBase.metadata.create_all)
        repository = PostgresGameSavesRepository(lambda: engine)
        assert await repository.get() is None
        local_path = r"C:\Games\GTA6\7952987A\saves"
        saved = await repository.save_with_audit(
            GameSavesSettings(True, "GTA6", local_path, ("GTA6.exe",), 1, now), event
        )
        assert saved.revision == 1 and await repository.get() == saved
        again = await repository.save_with_audit(GameSavesSettings(False, "", "", (), 2, now), None)
        assert again.revision == 2
        async with engine.begin() as connection:
            assert (
                await connection.scalar(
                    text("SELECT details FROM audit_events WHERE id = :id"), {"id": audit_id}
                )
                == "{}"
            )
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM audit_events WHERE id = :id"), {"id": audit_id}
            )
            await connection.execute(text("DELETE FROM game_saves_settings WHERE id = 1"))
        await engine.dispose()
