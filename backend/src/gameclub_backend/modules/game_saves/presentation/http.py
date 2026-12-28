import json
import typing

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, ValidationError

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.game_saves.application.service import GameSavesService
from gameclub_backend.modules.game_saves.domain import GameSavesSettings
from gameclub_backend.presentation.http.auth import require_permissions


class GameSavesSettingsBody(BaseModel):
    enabled: bool = Field(strict=True)
    smb_folder: str
    local_path: str
    process_names: list[str]


class GameSavesSettingsResponse(BaseModel):
    enabled: bool
    smb_folder: str
    local_path: str
    process_names: list[str]
    revision: int
    updated_at: str | None

    @classmethod
    def from_domain(cls, settings: GameSavesSettings) -> "GameSavesSettingsResponse":
        return cls(
            enabled=settings.enabled,
            smb_folder=settings.smb_folder,
            local_path=settings.local_path,
            process_names=list(settings.process_names),
            revision=settings.revision,
            updated_at=settings.updated_at.isoformat() if settings.updated_at else None,
        )


def create_game_saves_router(service: GameSavesService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/game-saves", tags=["game-saves"])
    settings_operator = typing.Annotated[Principal, Depends(require_permissions("settings.manage"))]

    @router.get("/settings", response_model=GameSavesSettingsResponse)
    async def get_settings(principal: settings_operator) -> GameSavesSettingsResponse:
        return GameSavesSettingsResponse.from_domain(await service.get_settings(principal))

    @router.put("/settings", response_model=GameSavesSettingsResponse)
    async def update_settings(
        request: Request, principal: settings_operator
    ) -> GameSavesSettingsResponse:
        try:
            body = GameSavesSettingsBody.model_validate(await request.json())
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return GameSavesSettingsResponse.from_domain(
            await service.update_settings(principal, **body.model_dump())
        )

    return router
