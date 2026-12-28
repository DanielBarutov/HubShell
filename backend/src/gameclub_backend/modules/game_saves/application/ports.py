from __future__ import annotations

import typing

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.modules.game_saves.domain import GameSavesSettings


class GameSavesRepository(typing.Protocol):
    async def get(self) -> GameSavesSettings | None:
        """Return the single club settings row, or None when not configured."""

    async def save_with_audit(
        self,
        settings: GameSavesSettings,
        audit_event: AuditEvent | None,
    ) -> GameSavesSettings:
        """Atomically persist settings and the audit event, returning the stored row."""


class GameSavesSettingsProvider(typing.Protocol):
    async def current_settings(self) -> GameSavesSettings:
        """Return current settings for device heartbeat."""
