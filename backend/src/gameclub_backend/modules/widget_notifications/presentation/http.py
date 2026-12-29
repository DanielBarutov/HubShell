import json
import typing
import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, ValidationError

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.domain import WidgetNotification
from gameclub_backend.presentation.http.auth import require_permissions

Operator = typing.Annotated[Principal, Depends(require_permissions("settings.manage"))]


class WidgetNotificationBody(BaseModel):
    enabled: bool = Field(strict=True)
    audience_clients: bool = Field(strict=True)
    audience_guests: bool = Field(strict=True)
    duration_seconds: int = Field(strict=True)
    text: str = Field(strict=True)
    qr_url: str = Field(strict=True)


class WidgetNotificationResponse(BaseModel):
    id: uuid.UUID
    enabled: bool
    audience_clients: bool
    audience_guests: bool
    duration_seconds: int
    text: str
    qr_url: str
    revision: int
    created_at: str
    updated_at: str

    @classmethod
    def from_domain(cls, notification: WidgetNotification) -> "WidgetNotificationResponse":
        return cls(
            id=notification.id,
            enabled=notification.enabled,
            audience_clients=notification.audience_clients,
            audience_guests=notification.audience_guests,
            duration_seconds=notification.duration_seconds,
            text=notification.text,
            qr_url=notification.qr_url,
            revision=notification.revision,
            created_at=notification.created_at.isoformat(),
            updated_at=notification.updated_at.isoformat(),
        )


def _parse_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as error:
        raise ApplicationError(
            ErrorCode.INVALID_ARGUMENT, "notification_id must be a valid UUID"
        ) from error


async def _parse_body(request: Request) -> WidgetNotificationBody:
    try:
        return WidgetNotificationBody.model_validate(await request.json())
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as error:
        raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error


def create_router(service: WidgetNotificationService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/widget-notifications", tags=["widget-notifications"])

    @router.get("", response_model=list[WidgetNotificationResponse])
    async def list_notifications(principal: Operator) -> list[WidgetNotificationResponse]:
        return [
            WidgetNotificationResponse.from_domain(item) for item in await service.list(principal)
        ]

    @router.post("", response_model=WidgetNotificationResponse, status_code=201)
    async def create_notification(
        request: Request, principal: Operator
    ) -> WidgetNotificationResponse:
        body = await _parse_body(request)
        notification = await service.create(
            principal,
            **body.model_dump(),
            request_id=str(getattr(request.state, "request_id", ""))[:128] or None,
        )
        return WidgetNotificationResponse.from_domain(notification)

    @router.put("/{notification_id}", response_model=WidgetNotificationResponse)
    async def update_notification(
        notification_id: str, request: Request, principal: Operator
    ) -> WidgetNotificationResponse:
        body = await _parse_body(request)
        notification = await service.update(
            principal,
            _parse_id(notification_id),
            **body.model_dump(),
            request_id=str(getattr(request.state, "request_id", ""))[:128] or None,
        )
        return WidgetNotificationResponse.from_domain(notification)

    @router.delete("/{notification_id}", status_code=204)
    async def delete_notification(
        notification_id: str, request: Request, principal: Operator
    ) -> None:
        await service.delete(
            principal,
            _parse_id(notification_id),
            request_id=str(getattr(request.state, "request_id", ""))[:128] or None,
        )

    return router
