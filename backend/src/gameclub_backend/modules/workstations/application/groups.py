import base64
import dataclasses
import datetime
import hashlib
import io
import re
import secrets
import struct
import uuid

from anyio import CapacityLimiter, to_thread
from PIL import Image

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.workstations.application.ports import (
    Clock,
    WorkstationGroupRepository,
    ZoneRateSynchronizer,
)
from gameclub_backend.modules.workstations.domain import LockdownPolicy, Wallpaper, WorkstationGroup
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictions

MAX_WALLPAPER_BYTES = 5 * 1024 * 1024
MAX_WALLPAPER_SIDE = 4096
WALLPAPER_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG"}
_wallpaper_decoder_limit = CapacityLimiter(2)


def _validate_wallpaper(content: bytes, media_type: str) -> None:
    try:
        formats = [WALLPAPER_FORMATS[media_type]]
        with Image.open(io.BytesIO(content), formats=formats) as image:
            if max(image.size) > MAX_WALLPAPER_SIDE or getattr(image, "is_animated", False):
                raise ValueError("Invalid image dimensions or animation")
            image.verify()
        with Image.open(io.BytesIO(content), formats=formats) as image:
            image.load()
    except (
        KeyError,
        OSError,
        ValueError,
        SyntaxError,
        struct.error,
        Image.DecompressionBombError,
    ) as error:
        raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid wallpaper image") from error


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class WorkstationGroupService:
    _allowed_themes = frozenset({"standard", "vip", "neon", "minimal"})
    _password_iterations = 210_000

    def __init__(
        self,
        repository: WorkstationGroupRepository,
        clock: Clock | None = None,
        zone_rate_synchronizer: ZoneRateSynchronizer | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or UtcClock()
        self._zone_rate_synchronizer = zone_rate_synchronizer

    async def list(self) -> list[WorkstationGroup]:
        return await self._repository.list()

    async def restore_per_minute_tariffs(self) -> None:
        """Restore internal metered tariffs for groups saved before tariff synchronization."""
        if self._zone_rate_synchronizer is None:
            return
        for group in await self._repository.list():
            await self._zone_rate_synchronizer.sync_per_minute_tariff(
                group.id,
                group.name,
                group.per_minute_price_cents,
                group.per_minute_rate_updated_at or group.updated_at or self._clock.now(),
            )

    async def save(
        self,
        group_id: str,
        name: str,
        theme: str,
        lockdown_policy: LockdownPolicy | None = None,
        per_minute_price_cents: int | None = None,
        *,
        accent_color: str | None = None,
        reset_accent_color: bool = False,
    ) -> WorkstationGroup:
        normalized_id = group_id.strip().lower()
        normalized_name = name.strip()
        normalized_theme = theme.strip().lower()
        if not normalized_id or not normalized_name:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "group_id and name are required")
        if normalized_theme not in self._allowed_themes:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT, "Unsupported workstation group theme"
            )
        if per_minute_price_cents is not None and per_minute_price_cents < 0:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT, "Per-minute price cannot be negative"
            )
        if accent_color is not None and not re.fullmatch(r"#[0-9A-Fa-f]{6}", accent_color):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Accent color must be #RRGGBB")
        existing = await self._repository.get(normalized_id)
        if accent_color is not None:
            accent_color = accent_color.upper()
        now = self._clock.now()
        effective_rate = (
            per_minute_price_cents
            if per_minute_price_cents is not None
            else (existing.per_minute_price_cents if existing else 0)
        )
        rate_changed = existing is None or effective_rate != existing.per_minute_price_cents
        per_minute_rate_updated_at = (
            now
            if rate_changed
            else (existing.per_minute_rate_updated_at or existing.updated_at or now)
        )
        group = WorkstationGroup(
            id=normalized_id,
            name=normalized_name,
            theme=normalized_theme,
            accent_color=accent_color,
            per_minute_price_cents=effective_rate,
            updated_at=now,
            per_minute_rate_updated_at=per_minute_rate_updated_at,
            manager_password_verifier=(existing.manager_password_verifier if existing else None),
            wallpaper=existing.wallpaper if existing else None,
            lockdown_policy=(
                lockdown_policy
                if lockdown_policy is not None
                else (existing.lockdown_policy if existing else LockdownPolicy())
            ),
        )
        saved = await self._repository.save(
            group, update_accent_color=accent_color is not None or reset_accent_color
        )
        if self._zone_rate_synchronizer is not None:
            await self._zone_rate_synchronizer.sync_per_minute_tariff(
                saved.id,
                saved.name,
                saved.per_minute_price_cents,
                saved.per_minute_rate_updated_at or saved.updated_at or self._clock.now(),
            )
        return saved

    async def set_lockdown_policy(
        self, group_id: str, lockdown_policy: LockdownPolicy
    ) -> WorkstationGroup:
        normalized_id = group_id.strip().lower()
        group = await self._repository.get(normalized_id)
        if group is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        return await self._repository.save(
            dataclasses.replace(
                group,
                lockdown_policy=lockdown_policy,
                updated_at=self._clock.now(),
            ),
            update_accent_color=False,
        )

    async def set_windows_restrictions(
        self, principal: Principal, group_id: str, restrictions: WindowsRestrictions
    ) -> WorkstationGroup:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "workstations.manage"
        ):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED, "Cannot manage Windows restrictions"
            )
        group = await self._repository.set_windows_restrictions(
            group_id.strip().lower(), restrictions
        )
        if group is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        return group

    async def set_maintenance_lift(
        self, principal: Principal, group_id: str, enabled: bool
    ) -> WorkstationGroup:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "workstations.manage"
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Cannot grant maintenance lift")
        group = await self._repository.set_maintenance_lift(group_id.strip().lower(), enabled)
        if group is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        return group

    async def set_manager_password(self, group_id: str, password: str) -> WorkstationGroup:
        normalized_id = group_id.strip().lower()
        if not password.strip() or len(password) < 8 or len(password) > 128:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Manager password must contain from 8 to 128 characters",
            )
        group = await self._repository.get(normalized_id)
        if group is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        salt = secrets.token_bytes(24)
        derived = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            self._password_iterations,
            dklen=32,
        )
        verifier = "$".join(
            (
                "pbkdf2-sha256",
                str(self._password_iterations),
                base64.b64encode(salt).decode("ascii"),
                base64.b64encode(derived).decode("ascii"),
            )
        )
        return await self._repository.save(
            dataclasses.replace(
                group,
                manager_password_verifier=verifier,
                updated_at=self._clock.now(),
            ),
            update_accent_color=False,
        )

    async def delete(self, group_id: str) -> None:
        normalized_id = group_id.strip().lower()
        if await self._repository.get(normalized_id) is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        await self._repository.delete(normalized_id)

    async def theme_for(self, group_id: str | None) -> str:
        if not group_id:
            return "standard"
        group = await self._repository.get(group_id)
        return group.theme if group is not None else "standard"

    async def set_wallpaper(
        self, principal: Principal, group_id: str, content: bytes | None, media_type: str = ""
    ) -> Wallpaper | None:
        self.require_wallpaper_manager(principal)
        wallpaper = None
        if content is not None:
            if not 0 < len(content) <= MAX_WALLPAPER_BYTES:
                raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid wallpaper size")
            await to_thread.run_sync(
                _validate_wallpaper, content, media_type, limiter=_wallpaper_decoder_limit
            )
            wallpaper = Wallpaper(uuid.uuid4(), hashlib.sha256(content).hexdigest(), media_type)
        if not await self._repository.set_wallpaper(group_id.strip().lower(), wallpaper, content):
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        return wallpaper

    async def preview_wallpaper(
        self, principal: Principal, group_id: str, wallpaper_id: uuid.UUID
    ) -> tuple[Wallpaper, bytes]:
        self.require_wallpaper_manager(principal)
        result = await self._repository.get_wallpaper(group_id.strip().lower(), wallpaper_id)
        if result is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Wallpaper not found")
        return result

    @staticmethod
    def require_wallpaper_manager(principal: Principal) -> None:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "workstations.manage"
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Wallpaper management is forbidden")
