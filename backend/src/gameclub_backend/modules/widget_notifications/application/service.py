from __future__ import annotations

import asyncio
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
from gameclub_backend.modules.widget_notifications.application.ports import (
    AuditBuilder,
    BudgetValidator,
    WidgetNotificationRepository,
)
from gameclub_backend.modules.widget_notifications.domain import (
    HEARTBEAT_BUDGET_BYTES,
    HEARTBEAT_OVERHEAD_BYTES,
    WidgetNotification,
)


class WidgetNotificationService:
    def __init__(
        self,
        repository: WidgetNotificationRepository,
        audit: AuditRepository | None = None,
        clock: typing.Callable[[], datetime.datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._audit = audit
        self._clock = clock or (lambda: datetime.datetime.now(datetime.UTC))
        self._qr_cache: dict[tuple[uuid.UUID, int], bytes] = {}

    @staticmethod
    def _require_permission(principal: Principal) -> None:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "settings.manage"
        ):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED, "Widget notifications are not permitted"
            )

    async def list(self, principal: Principal) -> list[WidgetNotification]:
        self._require_permission(principal)
        return await self._repository.list()

    async def create(
        self,
        principal: Principal,
        *,
        enabled: bool,
        audience_clients: bool,
        audience_guests: bool,
        duration_seconds: int,
        text: str,
        qr_url: str,
        request_id: str | None = None,
    ) -> WidgetNotification:
        self._require_permission(principal)
        now = self._clock()
        try:
            notification = WidgetNotification(
                id=uuid.uuid4(),
                enabled=enabled,
                audience_clients=audience_clients,
                audience_guests=audience_guests,
                duration_seconds=duration_seconds,
                text=text,
                qr_url=qr_url,
                revision=1,
                created_at=now,
                updated_at=now,
            )
        except (TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        audit_builder = self._audit_builder(
            "widget_notification.created", 201, principal, request_id
        )
        return await self._repository.create_with_audit(
            notification, audit_builder, self._budget_validator()
        )

    async def update(
        self,
        principal: Principal,
        notification_id: uuid.UUID,
        *,
        enabled: bool,
        audience_clients: bool,
        audience_guests: bool,
        duration_seconds: int,
        text: str,
        qr_url: str,
        request_id: str | None = None,
    ) -> WidgetNotification:
        self._require_permission(principal)
        existing = await self._repository.get(notification_id)
        if existing is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Widget notification not found")
        try:
            candidate = dataclasses.replace(
                existing,
                enabled=enabled,
                audience_clients=audience_clients,
                audience_guests=audience_guests,
                duration_seconds=duration_seconds,
                text=text,
                qr_url=qr_url,
                updated_at=self._clock(),
            )
        except (TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        audit_builder = self._audit_builder(
            "widget_notification.updated", 200, principal, request_id
        )
        stored = await self._repository.update_with_audit(
            candidate, audit_builder, self._budget_validator()
        )
        if stored is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Widget notification not found")
        return stored

    async def delete(
        self,
        principal: Principal,
        notification_id: uuid.UUID,
        request_id: str | None = None,
    ) -> None:
        self._require_permission(principal)
        audit_builder = self._audit_builder(
            "widget_notification.deleted", 204, principal, request_id
        )
        if not await self._repository.delete_with_audit(notification_id, audit_builder):
            raise ApplicationError(ErrorCode.NOT_FOUND, "Widget notification not found")

    async def enabled_notifications(self) -> list[WidgetNotification]:
        return [item for item in await self._repository.list() if item.enabled]

    def _budget_validator(self) -> BudgetValidator:
        async def validate(items: list[WidgetNotification], candidate: WidgetNotification) -> None:
            if not candidate.enabled:
                return
            saved = [item for item in items if item.enabled]
            pngs = await asyncio.gather(
                *(self._saved_qr_png(item) for item in saved),
                asyncio.to_thread(self._render_qr_png, candidate.qr_url),
            )
            saved_pngs = pngs[:-1]
            estimated = sum(
                len(str(item.id).encode("utf-8"))
                + len(item.text.encode("utf-8"))
                + len(png)
                + HEARTBEAT_OVERHEAD_BYTES
                for item, png in zip(saved, saved_pngs, strict=True)
            ) + (
                len(str(candidate.id).encode("utf-8"))
                + len(candidate.text.encode("utf-8"))
                + len(pngs[-1])
                + HEARTBEAT_OVERHEAD_BYTES
            )
            if estimated > HEARTBEAT_BUDGET_BYTES:
                raise ApplicationError(
                    ErrorCode.INVALID_ARGUMENT, "Widget notifications exceed heartbeat budget"
                )

        return validate

    async def _saved_qr_png(self, item: WidgetNotification) -> bytes:
        if not item.qr_url:
            return b""
        key = (item.id, item.revision)
        cached = self._qr_cache.get(key)
        if cached is not None:
            return cached
        png = await asyncio.to_thread(self._render_qr_png, item.qr_url)
        if png:
            self._qr_cache[key] = png
        return png

    def _render_qr_png(self, qr_url: str) -> bytes:
        if not qr_url:
            return b""
        try:
            qr = qrcode.QRCode()
            qr.add_data(qr_url)
            qr.make(fit=True)
            image = qr.make_image(fill_color="black", back_color="white")
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
        except (DataOverflowError, ValueError, OSError):
            return b""
        return buffer.getvalue()

    def qr_png(self, notification: WidgetNotification) -> bytes:
        if not notification.qr_url:
            return b""
        key = (notification.id, notification.revision)
        cached = self._qr_cache.get(key)
        if cached is not None:
            return cached
        png = self._render_qr_png(notification.qr_url)
        if png:
            self._qr_cache[key] = png
        return png

    def _audit_builder(
        self,
        action: str,
        status_code: int,
        principal: Principal,
        request_id: str | None,
    ) -> AuditBuilder:
        def build(notification: WidgetNotification) -> AuditEvent | None:
            if self._audit is None:
                return None
            return AuditEvent(
                id=uuid.uuid4(),
                actor_id=principal.subject_id.strip() or None,
                action=action,
                resource_path=f"/api/v1/widget-notifications/{notification.id}",
                outcome="success",
                status_code=status_code,
                request_id=request_id[:128] if request_id else None,
                created_at=self._clock(),
                details=json.dumps(
                    {
                        "id": str(notification.id),
                        "enabled": notification.enabled,
                        "audience_clients": notification.audience_clients,
                        "audience_guests": notification.audience_guests,
                        "duration_seconds": notification.duration_seconds,
                        "text": notification.text,
                        "qr_url": notification.qr_url,
                        "revision": notification.revision,
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                ),
            )

        return build
