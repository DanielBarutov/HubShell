from __future__ import annotations

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.modules.game_saves.domain import GameSavesSettings


class InMemoryGameSavesRepository:
    def __init__(self, audit: AuditRepository | None = None) -> None:
        self._settings: GameSavesSettings | None = None
        self._audit = audit

    async def get(self) -> GameSavesSettings | None:
        return self._settings

    async def save_with_audit(
        self,
        settings: GameSavesSettings,
        audit_event: AuditEvent | None,
    ) -> GameSavesSettings:
        # Аудит пишется до публикации версии: при сбое аудита настройка не меняется.
        if audit_event is not None and self._audit is not None:
            await self._audit.record(audit_event)
        self._settings = settings
        return settings
