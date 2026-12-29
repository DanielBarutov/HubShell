from __future__ import annotations

import asyncio
import dataclasses

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.modules.post_login_notification.domain import (
    PostLoginNotificationSettings,
    from_stored,
)


class InMemoryPostLoginNotificationRepository:
    def __init__(self, audit: AuditRepository | None = None) -> None:
        self._settings: PostLoginNotificationSettings | None = None
        self._audit = audit
        self._lock = asyncio.Lock()

    async def get(self) -> PostLoginNotificationSettings | None:
        if self._settings is None:
            return None
        return from_stored(**dataclasses.asdict(self._settings))

    async def save_with_audit(
        self,
        settings: PostLoginNotificationSettings,
        audit_event: AuditEvent | None,
    ) -> PostLoginNotificationSettings:
        async with self._lock:
            existing = self._settings
            if existing is not None and existing.data_equal(settings):
                return existing
            stored = dataclasses.replace(
                settings,
                revision=(existing.revision if existing is not None else 0) + 1,
            )
            # Аудит пишется до публикации версии: при сбое аудита настройка не меняется.
            if audit_event is not None and self._audit is not None:
                await self._audit.record(audit_event)
            self._settings = stored
            return stored
