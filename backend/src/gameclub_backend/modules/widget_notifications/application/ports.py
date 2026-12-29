from __future__ import annotations

import typing
import uuid

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.modules.widget_notifications.domain import WidgetNotification

AuditBuilder = typing.Callable[[WidgetNotification], AuditEvent | None]
BudgetValidator = typing.Callable[
    [list[WidgetNotification], WidgetNotification], typing.Awaitable[None]
]


class WidgetNotificationRepository(typing.Protocol):
    async def list(self) -> list[WidgetNotification]:
        """Return notifications in display order (created_at ASC, id ASC)."""

    async def get(self, notification_id: uuid.UUID) -> WidgetNotification | None:
        """Return a notification by id, or None when absent."""

    async def create_with_audit(
        self,
        notification: WidgetNotification,
        audit_builder: AuditBuilder,
        validate: BudgetValidator | None = None,
    ) -> WidgetNotification:
        """Atomically validate, persist a notification and its audit event."""

    async def update_with_audit(
        self,
        notification: WidgetNotification,
        audit_builder: AuditBuilder,
        validate: BudgetValidator | None = None,
    ) -> WidgetNotification | None:
        """Atomically validate, update data and audit; return None when absent."""

    async def delete_with_audit(
        self,
        notification_id: uuid.UUID,
        audit_builder: AuditBuilder,
    ) -> bool:
        """Atomically delete a notification and write its audit event."""


class WidgetNotificationHeartbeatProvider(typing.Protocol):
    async def enabled_notifications(self) -> list[WidgetNotification]:
        """Return enabled notifications in display order for device heartbeat."""

    def qr_png(self, notification: WidgetNotification) -> bytes:
        """Return QR PNG for a notification, or empty bytes when unavailable."""
