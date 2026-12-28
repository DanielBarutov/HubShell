from __future__ import annotations

import dataclasses
import datetime
import json
import typing
import uuid

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.game_saves.application.ports import GameSavesRepository
from gameclub_backend.modules.game_saves.domain import GameSavesSettings, disabled_settings


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class GameSavesService:
    def __init__(
        self,
        repository: GameSavesRepository,
        audit: AuditRepository | None = None,
        clock: UtcClock | None = None,
    ) -> None:
        self._repository = repository
        self._audit = audit
        self._clock = clock or UtcClock()

    @staticmethod
    def _require_permission(principal: Principal) -> None:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "settings.manage"
        ):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED, "Game saves settings are not permitted"
            )

    async def current_settings(self) -> GameSavesSettings:
        return await self._repository.get() or disabled_settings()

    async def get_settings(self, principal: Principal) -> GameSavesSettings:
        self._require_permission(principal)
        return await self.current_settings()

    async def update_settings(
        self,
        principal: Principal,
        *,
        enabled: bool,
        smb_folder: str,
        local_path: str,
        process_names: typing.Sequence[str],
    ) -> GameSavesSettings:
        self._require_permission(principal)
        try:
            submitted = GameSavesSettings(
                enabled=enabled,
                smb_folder=smb_folder,
                local_path=local_path,
                process_names=tuple(process_names),
            )
        except (TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        existing = await self._repository.get()
        if existing is not None and existing.data_equal(submitted):
            return existing
        candidate = dataclasses.replace(
            submitted,
            revision=(existing.revision if existing is not None else 0) + 1,
            updated_at=self._clock.now(),
        )
        event = self._build_audit_event(principal, candidate)
        return await self._repository.save_with_audit(candidate, event)

    def _build_audit_event(
        self, principal: Principal, settings: GameSavesSettings
    ) -> AuditEvent | None:
        if self._audit is None:
            return None
        return AuditEvent(
            id=uuid.uuid4(),
            actor_id=principal.subject_id.strip() or None,
            action="game_saves.settings_updated",
            resource_path="/api/v1/game-saves/settings",
            outcome="success",
            status_code=200,
            request_id=None,
            created_at=self._clock.now(),
            details=json.dumps(
                {
                    "enabled": settings.enabled,
                    "smb_folder": settings.smb_folder,
                    "local_path": settings.local_path,
                    "process_names": list(settings.process_names),
                },
                sort_keys=True,
                ensure_ascii=False,
            ),
        )
