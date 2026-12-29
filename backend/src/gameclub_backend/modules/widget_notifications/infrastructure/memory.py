from __future__ import annotations

import asyncio
import dataclasses
import uuid

from gameclub_backend.application.audit import AuditRepository
from gameclub_backend.modules.widget_notifications.application.ports import (
    AuditBuilder,
    BudgetValidator,
)
from gameclub_backend.modules.widget_notifications.domain import WidgetNotification, from_stored


class InMemoryWidgetNotificationRepository:
    def __init__(self, audit: AuditRepository | None = None) -> None:
        self._items: dict[uuid.UUID, WidgetNotification] = {}
        self._audit = audit
        self._lock = asyncio.Lock()

    def _stored_items(self) -> list[WidgetNotification]:
        return [from_stored(**dataclasses.asdict(item)) for item in self._items.values()]

    async def list(self) -> list[WidgetNotification]:
        return sorted(self._stored_items(), key=lambda item: (item.created_at, item.id))

    async def get(self, notification_id: uuid.UUID) -> WidgetNotification | None:
        item = self._items.get(notification_id)
        return from_stored(**dataclasses.asdict(item)) if item is not None else None

    async def create_with_audit(
        self,
        notification: WidgetNotification,
        audit_builder: AuditBuilder,
        validate: BudgetValidator | None = None,
    ) -> WidgetNotification:
        async with self._lock:
            if validate is not None:
                validate(self._stored_items() + [notification], notification)
            event = audit_builder(notification)
            # Аудит пишется до публикации записи: при сбое аудита создание не применяется.
            if event is not None and self._audit is not None:
                await self._audit.record(event)
            self._items[notification.id] = notification
            return notification

    async def update_with_audit(
        self,
        notification: WidgetNotification,
        audit_builder: AuditBuilder,
        validate: BudgetValidator | None = None,
    ) -> WidgetNotification | None:
        async with self._lock:
            existing = self._items.get(notification.id)
            if existing is None:
                return None
            current = from_stored(**dataclasses.asdict(existing))
            if current.data_equal(notification):
                return current
            others = [
                from_stored(**dataclasses.asdict(item))
                for item in self._items.values()
                if item.id != notification.id
            ]
            if validate is not None:
                validate(others + [notification], notification)
            stored = dataclasses.replace(
                notification,
                revision=current.revision + 1,
                created_at=current.created_at,
            )
            event = audit_builder(stored)
            if event is not None and self._audit is not None:
                await self._audit.record(event)
            self._items[stored.id] = stored
            return stored

    async def delete_with_audit(
        self,
        notification_id: uuid.UUID,
        audit_builder: AuditBuilder,
    ) -> bool:
        async with self._lock:
            existing = self._items.get(notification_id)
            if existing is None:
                return False
            event = audit_builder(from_stored(**dataclasses.asdict(existing)))
            if event is not None and self._audit is not None:
                await self._audit.record(event)
            del self._items[notification_id]
            return True
