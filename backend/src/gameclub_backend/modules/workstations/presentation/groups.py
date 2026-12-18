import typing
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.workstations.application.groups import (
    MAX_WALLPAPER_BYTES,
    WALLPAPER_FORMATS,
    WorkstationGroupService,
)
from gameclub_backend.modules.workstations.domain import (
    LockdownDeploymentMode,
    LockdownPolicy,
    Wallpaper,
    WorkstationGroup,
)
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictions
from gameclub_backend.presentation.http.auth import require_permissions

Operator = typing.Annotated[Principal, Depends(require_permissions("workstations.manage"))]


class WorkstationGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    theme: str = Field(default="standard", min_length=1, max_length=32)
    accent_color: str | None = None
    per_minute_price_cents: int | None = Field(default=None, ge=0)
    lockdown_policy: "LockdownPolicyRequest | None" = None


class ManagerPasswordRequest(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class WindowsRestrictionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lock_wallpaper: StrictBool
    lock_theme: StrictBool
    read_only_desktop: StrictBool
    restore_shortcut_layout: StrictBool
    block_chrome_downloads: StrictBool
    clean_chrome_profile: StrictBool


class MaintenanceLiftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class LockdownPolicyRequest(BaseModel):
    deployment_mode: str = Field(default="app_gate", max_length=32)
    shell_enabled: bool = True
    user_self_login_enabled: bool = True
    lock_after_session: bool = True
    restart_after_session: bool = True
    hidden_drives: list[str] = Field(default_factory=list, max_length=26)
    block_external_storage: bool = False
    disable_start_menu: bool = False
    disable_desktop_switching: bool = False
    blocked_window_rules: list[str] = Field(default_factory=list, max_length=128)
    allowed_application_ids: list[str] = Field(default_factory=list, max_length=128)
    version: int = Field(default=1, ge=1, le=1_000_000)

    def to_domain(self) -> LockdownPolicy:
        return LockdownPolicy(
            deployment_mode=LockdownDeploymentMode(self.deployment_mode.strip().lower()),
            shell_enabled=self.shell_enabled,
            user_self_login_enabled=self.user_self_login_enabled,
            lock_after_session=self.lock_after_session,
            restart_after_session=self.restart_after_session,
            hidden_drives=tuple(self.hidden_drives),
            block_external_storage=self.block_external_storage,
            disable_start_menu=self.disable_start_menu,
            disable_desktop_switching=self.disable_desktop_switching,
            blocked_window_rules=tuple(self.blocked_window_rules),
            allowed_application_ids=tuple(self.allowed_application_ids),
            version=self.version,
        )


class LockdownPolicyResponse(BaseModel):
    deployment_mode: str
    shell_enabled: bool
    user_self_login_enabled: bool
    lock_after_session: bool
    restart_after_session: bool
    hidden_drives: tuple[str, ...]
    block_external_storage: bool
    disable_start_menu: bool
    disable_desktop_switching: bool
    blocked_window_rules: tuple[str, ...]
    allowed_application_ids: tuple[str, ...]
    version: int

    @classmethod
    def from_domain(cls, policy: LockdownPolicy) -> "LockdownPolicyResponse":
        return cls(
            deployment_mode=policy.deployment_mode.value,
            shell_enabled=policy.shell_enabled,
            user_self_login_enabled=policy.user_self_login_enabled,
            lock_after_session=policy.lock_after_session,
            restart_after_session=policy.restart_after_session,
            hidden_drives=policy.hidden_drives,
            block_external_storage=policy.block_external_storage,
            disable_start_menu=policy.disable_start_menu,
            disable_desktop_switching=policy.disable_desktop_switching,
            blocked_window_rules=policy.blocked_window_rules,
            allowed_application_ids=policy.allowed_application_ids,
            version=policy.version,
        )


class WallpaperResponse(BaseModel):
    id: uuid.UUID
    sha256: str
    media_type: str

    @classmethod
    def from_domain(cls, wallpaper: Wallpaper) -> "WallpaperResponse":
        return cls(id=wallpaper.id, sha256=wallpaper.sha256, media_type=wallpaper.media_type)


class WorkstationGroupResponse(BaseModel):
    id: str
    name: str
    theme: str
    accent_color: str | None
    per_minute_price_cents: int
    updated_at: str | None
    lockdown_policy: LockdownPolicyResponse
    wallpaper: WallpaperResponse | None
    windows_restrictions: WindowsRestrictions
    windows_restrictions_version: str
    maintenance_lift_enabled: bool

    @classmethod
    def from_domain(cls, group: WorkstationGroup) -> "WorkstationGroupResponse":
        return cls(
            id=group.id,
            name=group.name,
            theme=group.theme,
            accent_color=group.accent_color,
            per_minute_price_cents=group.per_minute_price_cents,
            updated_at=group.updated_at.isoformat() if group.updated_at else None,
            lockdown_policy=LockdownPolicyResponse.from_domain(group.lockdown_policy),
            wallpaper=WallpaperResponse.from_domain(group.wallpaper) if group.wallpaper else None,
            windows_restrictions=group.windows_restrictions,
            windows_restrictions_version=group.windows_restrictions.version(
                group.id, group.wallpaper.id if group.wallpaper else None
            ),
            maintenance_lift_enabled=group.maintenance_lift_enabled,
        )


def create_router(service: WorkstationGroupService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/workstation-groups", tags=["workstation-groups"])

    @router.get("", response_model=list[WorkstationGroupResponse])
    async def list_groups(principal: Operator) -> list[WorkstationGroupResponse]:
        del principal
        return [WorkstationGroupResponse.from_domain(item) for item in await service.list()]

    @router.put("/{group_id}", response_model=WorkstationGroupResponse)
    async def save_group(
        group_id: str,
        body: WorkstationGroupRequest,
        principal: Operator,
    ) -> WorkstationGroupResponse:
        del principal
        try:
            policy = body.lockdown_policy.to_domain() if body.lockdown_policy else None
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            ) from error
        group = await service.save(
            group_id,
            body.name,
            body.theme,
            policy,
            per_minute_price_cents=body.per_minute_price_cents,
            accent_color=body.accent_color,
            reset_accent_color=body.accent_color is None
            and "accent_color" in body.model_fields_set,
        )
        return WorkstationGroupResponse.from_domain(group)

    @router.post("", response_model=WorkstationGroupResponse, status_code=status.HTTP_201_CREATED)
    async def create_group(
        body: WorkstationGroupRequest,
        principal: Operator,
    ) -> WorkstationGroupResponse:
        del principal
        group_id = body.name.strip().lower().replace(" ", "-")
        try:
            policy = body.lockdown_policy.to_domain() if body.lockdown_policy else None
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            ) from error
        return WorkstationGroupResponse.from_domain(
            await service.save(
                group_id,
                body.name,
                body.theme,
                policy,
                per_minute_price_cents=body.per_minute_price_cents,
                accent_color=body.accent_color,
                reset_accent_color=body.accent_color is None
                and "accent_color" in body.model_fields_set,
            )
        )

    @router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_group(group_id: str, principal: Operator) -> None:
        del principal
        await service.delete(group_id)

    @router.put("/{group_id}/lockdown-policy", response_model=WorkstationGroupResponse)
    async def set_lockdown_policy(
        group_id: str,
        body: LockdownPolicyRequest,
        principal: Operator,
    ) -> WorkstationGroupResponse:
        del principal
        try:
            policy = body.to_domain()
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            ) from error
        return WorkstationGroupResponse.from_domain(
            await service.set_lockdown_policy(group_id, policy)
        )

    @router.put("/{group_id}/windows-restrictions", response_model=WorkstationGroupResponse)
    async def set_windows_restrictions(
        group_id: str, body: WindowsRestrictionsRequest, principal: Operator
    ) -> WorkstationGroupResponse:
        return WorkstationGroupResponse.from_domain(
            await service.set_windows_restrictions(
                principal, group_id, WindowsRestrictions(**body.model_dump())
            )
        )

    @router.put("/{group_id}/maintenance-lift", response_model=WorkstationGroupResponse)
    async def set_maintenance_lift(
        group_id: str, body: MaintenanceLiftRequest, principal: Operator
    ) -> WorkstationGroupResponse:
        return WorkstationGroupResponse.from_domain(
            await service.set_maintenance_lift(principal, group_id, body.enabled)
        )

    @router.put("/{group_id}/manager-password", status_code=status.HTTP_204_NO_CONTENT)
    async def set_manager_password(
        group_id: str,
        body: ManagerPasswordRequest,
        principal: Operator,
    ) -> None:
        del principal
        await service.set_manager_password(group_id, body.password)

    @router.put("/{group_id}/wallpaper", response_model=WallpaperResponse)
    async def upload_wallpaper(
        group_id: str, request: Request, principal: Operator
    ) -> WallpaperResponse:
        service.require_wallpaper_manager(principal)
        media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type not in WALLPAPER_FORMATS:
            raise HTTPException(415, "Wallpapers must be JPEG or PNG")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_WALLPAPER_BYTES:
                raise HTTPException(413, f"Wallpaper is larger than {MAX_WALLPAPER_BYTES} bytes")
            content.extend(chunk)
        wallpaper = await service.set_wallpaper(principal, group_id, bytes(content), media_type)
        assert wallpaper is not None
        return WallpaperResponse.from_domain(wallpaper)

    @router.get("/{group_id}/wallpaper/{wallpaper_id}", response_class=Response)
    async def preview_wallpaper(
        group_id: str, wallpaper_id: uuid.UUID, principal: Operator
    ) -> Response:
        wallpaper, content = await service.preview_wallpaper(principal, group_id, wallpaper_id)
        return Response(
            content,
            media_type=wallpaper.media_type,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.delete("/{group_id}/wallpaper", status_code=status.HTTP_204_NO_CONTENT)
    async def clear_wallpaper(group_id: str, principal: Operator) -> None:
        await service.set_wallpaper(principal, group_id, None)

    return router
