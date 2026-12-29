from __future__ import annotations

import dataclasses
import datetime
import io
import json
import typing
import uuid

import qrcode
from qrcode.exceptions import DataOverflowError

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.post_login_notification.application.ports import (
    PostLoginNotificationRepository,
)
from gameclub_backend.modules.post_login_notification.domain import (
    PostLoginNotificationSettings,
    disabled_settings,
    validate_qr_url_bytes,
)


class PostLoginNotificationService:
    def __init__(
        self,
        repository: PostLoginNotificationRepository,
        audit: AuditRepository | None = None,
        clock: typing.Callable[[], datetime.datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._audit = audit
        self._clock = clock or (lambda: datetime.datetime.now(datetime.UTC))
        self._qr_cache: dict[tuple[int, str], bytes] = {}

    @staticmethod
    def _require_permission(principal: Principal) -> None:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "settings.manage"
        ):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED, "Post-login notification settings are not permitted"
            )

    async def current_settings(self) -> PostLoginNotificationSettings:
        return await self._repository.get() or disabled_settings()

    async def get_settings(self, principal: Principal) -> PostLoginNotificationSettings:
        self._require_permission(principal)
        return await self.current_settings()

    async def update_settings(
        self,
        principal: Principal,
        *,
        enabled: bool,
        account_text: str,
        guest_text: str,
        qr_url: str,
        request_id: str | None = None,
    ) -> PostLoginNotificationSettings:
        self._require_permission(principal)
        try:
            submitted = PostLoginNotificationSettings(
                enabled=enabled,
                account_text=account_text,
                guest_text=guest_text,
                qr_url=qr_url,
            )
            validate_qr_url_bytes(submitted.qr_url)
        except (TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        existing = await self._repository.get()
        if existing is not None and existing.data_equal(submitted):
            return existing
        candidate = dataclasses.replace(
            submitted,
            revision=(existing.revision if existing is not None else 0) + 1,
            updated_at=self._clock(),
        )
        event = self._build_audit_event(principal, candidate, request_id)
        return await self._repository.save_with_audit(candidate, event)

    def account_qr_png(self, settings: PostLoginNotificationSettings) -> bytes:
        if not settings.enabled or not settings.qr_url:
            return b""
        key = (settings.revision, settings.qr_url)
        cached = self._qr_cache.get(key)
        if cached is not None:
            return cached
        try:
            qr = qrcode.QRCode()
            qr.add_data(settings.qr_url)
            qr.make(fit=True)
            image = qr.make_image(fill_color="black", back_color="white")
        except (DataOverflowError, ValueError):
            return b""
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        png = buffer.getvalue()
        self._qr_cache[key] = png
        return png

    def _build_audit_event(
        self,
        principal: Principal,
        settings: PostLoginNotificationSettings,
        request_id: str | None,
    ) -> AuditEvent | None:
        if self._audit is None:
            return None
        return AuditEvent(
            id=uuid.uuid4(),
            actor_id=principal.subject_id.strip() or None,
            action="post_login_notification.settings_updated",
            resource_path="/api/v1/post-login-notification/settings",
            outcome="success",
            status_code=200,
            request_id=request_id[:128] if request_id else None,
            created_at=self._clock(),
            details=json.dumps(
                {
                    "enabled": settings.enabled,
                    "account_text": settings.account_text,
                    "guest_text": settings.guest_text,
                    "qr_url": settings.qr_url,
                },
                sort_keys=True,
                ensure_ascii=False,
            ),
        )
