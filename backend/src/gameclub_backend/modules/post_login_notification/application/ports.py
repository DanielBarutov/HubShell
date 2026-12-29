from __future__ import annotations

import typing

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.modules.post_login_notification.domain import PostLoginNotificationSettings


class PostLoginNotificationRepository(typing.Protocol):
    async def get(self) -> PostLoginNotificationSettings | None:
        """Return the single club settings row, or None when not configured."""

    async def save_with_audit(
        self,
        settings: PostLoginNotificationSettings,
        audit_event: AuditEvent | None,
    ) -> PostLoginNotificationSettings:
        """Atomically persist settings and the audit event, returning the stored row."""


class PostLoginNotificationSettingsProvider(typing.Protocol):
    async def current_settings(self) -> PostLoginNotificationSettings:
        """Return current settings for device heartbeat."""

    def account_qr_png(self, settings: PostLoginNotificationSettings) -> bytes:
        """Return QR PNG for settings, or empty bytes when no QR is configured."""
