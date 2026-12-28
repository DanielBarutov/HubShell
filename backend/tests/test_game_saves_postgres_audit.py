"""Детерминированная проверка ветвлений save_with_audit без PostgreSQL."""

from __future__ import annotations

import datetime
import uuid
from contextlib import asynccontextmanager
from typing import cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.base import Executable

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider
from gameclub_backend.modules.game_saves.domain import GameSavesSettings
from gameclub_backend.modules.game_saves.infrastructure import postgres as game_saves_postgres
from gameclub_backend.modules.game_saves.infrastructure.postgres import GameSavesSettingsModel

pytestmark = pytest.mark.unit
DIALECT = postgresql.dialect()
NOW = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)


def _audit_event() -> AuditEvent:
    return AuditEvent(
        uuid.uuid4(),
        "game-saves-operator",
        "game_saves.settings_updated",
        "/api/v1/game-saves/settings",
        "success",
        200,
        None,
        NOW,
        "{}",
    )


class _Result:
    def __init__(self, row: GameSavesSettingsModel | None) -> None:
        self._row = row

    def scalar_one_or_none(self) -> GameSavesSettingsModel | None:
        return self._row

    def scalar_one(self) -> GameSavesSettingsModel:
        assert self._row is not None
        return self._row


class _Session:
    def __init__(
        self, inserted: GameSavesSettingsModel | None, existing: GameSavesSettingsModel | None
    ) -> None:
        self._inserted = inserted
        self._existing = existing
        self.statements: list[str] = []
        self.added: list[AuditEventModel] = []

    async def execute(self, statement: Executable) -> _Result:
        sql = str(statement.compile(dialect=DIALECT))
        self.statements.append(sql)
        return _Result(self._inserted if "INSERT INTO" in sql else self._existing)

    def add(self, value: AuditEventModel) -> None:
        self.added.append(value)


def _repository_with_session(
    monkeypatch: pytest.MonkeyPatch, session: _Session
) -> game_saves_postgres.PostgresGameSavesRepository:
    @asynccontextmanager
    async def _open_session(_provider: object):
        yield session

    @asynccontextmanager
    async def _begin_session(_session: object):
        yield

    monkeypatch.setattr(game_saves_postgres, "open_session", _open_session)
    monkeypatch.setattr(game_saves_postgres, "begin_session", _begin_session)
    return game_saves_postgres.PostgresGameSavesRepository(cast(EngineProvider, None))


def _model(settings: GameSavesSettings) -> GameSavesSettingsModel:
    return GameSavesSettingsModel(
        id=1,
        enabled=settings.enabled,
        smb_folder=settings.smb_folder,
        local_path=settings.local_path,
        process_names=list(settings.process_names),
        revision=settings.revision,
        updated_at=settings.updated_at,
    )


@pytest.mark.asyncio
async def test_first_insert_writes_audit_and_returns_saved_settings(monkeypatch) -> None:
    """Проверяет, что первый INSERT с RETURNING добавляет аудит и возвращает настройки."""
    candidate = GameSavesSettings(True, "GTA6", r"C:\Games\Saves", ("GTA6.exe",), 1, NOW)
    event = _audit_event()
    session = _Session(_model(candidate), None)
    repository = _repository_with_session(monkeypatch, session)

    saved = await repository.save_with_audit(candidate, event)

    assert saved == candidate
    assert len(session.added) == 1
    assert session.added[0].id == event.id
    assert "ON CONFLICT (id) DO NOTHING RETURNING" in session.statements[0]
    assert len(session.statements) == 1


@pytest.mark.asyncio
async def test_existing_row_equal_skips_audit(monkeypatch) -> None:
    """Проверяет, что неизменившаяся существующая строка не порождает аудит."""
    existing = GameSavesSettings(True, "GTA6", r"C:\Games\Saves", ("GTA6.exe",), 1, NOW)
    session = _Session(None, _model(existing))
    repository = _repository_with_session(monkeypatch, session)

    saved = await repository.save_with_audit(existing, _audit_event())

    assert saved == existing
    assert session.added == []
    assert "FOR UPDATE" in session.statements[1]


@pytest.mark.asyncio
async def test_existing_row_changed_increments_revision_and_writes_audit(monkeypatch) -> None:
    """Проверяет, что изменение существующей строки увеличивает revision и пишет аудит."""
    previous = GameSavesSettings(True, "GTA6", r"C:\Games\Saves", ("GTA6.exe",), 1, NOW)
    candidate = GameSavesSettings(False, "", "", (), 2, NOW)
    event = _audit_event()
    session = _Session(None, _model(previous))
    repository = _repository_with_session(monkeypatch, session)

    saved = await repository.save_with_audit(candidate, event)

    assert saved == candidate
    assert len(session.added) == 1
    assert session.added[0].id == event.id
