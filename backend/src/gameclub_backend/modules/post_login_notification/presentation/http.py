import json
import typing

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, ValidationError

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
)
from gameclub_backend.modules.post_login_notification.domain import PostLoginNotificationSettings
from gameclub_backend.presentation.http.auth import require_permissions


class PostLoginNotificationSettingsBody(BaseModel):
    enabled: bool = Field(strict=True)
    account_text: str
    guest_text: str
    qr_url: str


class PostLoginNotificationSettingsResponse(BaseModel):
    enabled: bool
    account_text: str
    guest_text: str
    qr_url: str
    revision: int
    updated_at: str | None

    @classmethod
    def from_domain(
        cls, settings: PostLoginNotificationSettings
    ) -> "PostLoginNotificationSettingsResponse":
        return cls(
            enabled=settings.enabled,
            account_text=settings.account_text,
            guest_text=settings.guest_text,
            qr_url=settings.qr_url,
            revision=settings.revision,
            updated_at=settings.updated_at.isoformat() if settings.updated_at else None,
        )


def create_post_login_notification_router(service: PostLoginNotificationService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/post-login-notification", tags=["post-login-notification"])
    settings_operator = typing.Annotated[Principal, Depends(require_permissions("settings.manage"))]

    @router.get("/settings", response_model=PostLoginNotificationSettingsResponse)
    async def get_settings(
        principal: settings_operator,
    ) -> PostLoginNotificationSettingsResponse:
        return PostLoginNotificationSettingsResponse.from_domain(
            await service.get_settings(principal)
        )

    @router.put("/settings", response_model=PostLoginNotificationSettingsResponse)
    async def update_settings(
        request: Request, principal: settings_operator
    ) -> PostLoginNotificationSettingsResponse:
        try:
            body = PostLoginNotificationSettingsBody.model_validate(await request.json())
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return PostLoginNotificationSettingsResponse.from_domain(
            await service.update_settings(
                principal,
                **body.model_dump(),
                request_id=str(getattr(request.state, "request_id", ""))[:128] or None,
            )
        )

    return router
