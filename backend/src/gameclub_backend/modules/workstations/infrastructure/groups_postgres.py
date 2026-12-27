import dataclasses
import datetime
import json
import uuid

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    LargeBinary,
    String,
    Text,
    Uuid,
    select,
    update,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.infrastructure.database import EngineProvider, open_session
from gameclub_backend.modules.workstations.domain import (
    LockdownDeploymentMode,
    LockdownPolicy,
    Wallpaper,
    Workstation,
    WorkstationGroup,
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictions
from gameclub_backend.modules.workstations.infrastructure.postgres import WorkstationModel


def policy_to_json(policy: LockdownPolicy) -> str:
    return json.dumps(
        {
            "deployment_mode": policy.deployment_mode.value,
            "shell_enabled": policy.shell_enabled,
            "user_self_login_enabled": policy.user_self_login_enabled,
            "lock_after_session": policy.lock_after_session,
            "restart_after_session": policy.restart_after_session,
            "hidden_drives": list(policy.hidden_drives),
            "block_external_storage": policy.block_external_storage,
            "disable_start_menu": policy.disable_start_menu,
            "disable_desktop_switching": policy.disable_desktop_switching,
            "blocked_window_rules": list(policy.blocked_window_rules),
            "allowed_application_ids": list(policy.allowed_application_ids),
            "version": policy.version,
        },
        separators=(",", ":"),
    )


def policy_from_json(value: str | None) -> LockdownPolicy:
    if not value:
        return LockdownPolicy()
    try:
        payload = json.loads(value)
        if not isinstance(payload, dict):
            return LockdownPolicy()

        def read_bool(name: str, default: bool) -> bool:
            candidate = payload.get(name, default)
            if not isinstance(candidate, bool):
                raise ValueError(f"{name} must be a boolean")
            return candidate

        def read_strings(name: str) -> tuple[str, ...]:
            candidate = payload.get(name, [])
            if not isinstance(candidate, list) or any(
                not isinstance(item, str) for item in candidate
            ):
                raise ValueError(f"{name} must be a list of strings")
            return tuple(candidate)

        deployment_mode = payload.get("deployment_mode", "app_gate")
        version = payload.get("version", 1)
        if (
            not isinstance(deployment_mode, str)
            or not isinstance(version, int)
            or isinstance(version, bool)
        ):
            raise ValueError("Lockdown policy scalar has an invalid type")
        return LockdownPolicy(
            deployment_mode=LockdownDeploymentMode(deployment_mode),
            shell_enabled=read_bool("shell_enabled", True),
            user_self_login_enabled=read_bool("user_self_login_enabled", True),
            lock_after_session=read_bool("lock_after_session", True),
            restart_after_session=read_bool("restart_after_session", True),
            hidden_drives=read_strings("hidden_drives"),
            block_external_storage=read_bool("block_external_storage", False),
            disable_start_menu=read_bool("disable_start_menu", False),
            disable_desktop_switching=read_bool("disable_desktop_switching", False),
            blocked_window_rules=read_strings("blocked_window_rules"),
            allowed_application_ids=read_strings("allowed_application_ids"),
            version=version,
        )
    except (TypeError, ValueError, json.JSONDecodeError):
        # Повреждённая политика не должна включить неизвестную, более мягкую
        # конфигурацию. Безопасное значение домена оставляет app gate включённым.
        return LockdownPolicy()


class WorkstationGroupBase(DeclarativeBase):
    pass


class WorkstationGroupModel(WorkstationGroupBase):
    __tablename__ = "workstation_groups"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    theme: Mapped[str] = mapped_column(String(32))
    accent_color: Mapped[str | None] = mapped_column(String(7))
    per_minute_price_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    per_minute_rate_updated_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    manager_password_verifier: Mapped[str | None] = mapped_column(String(4096), nullable=True)
    lockdown_policy_json: Mapped[str] = mapped_column(Text, default="{}")
    wallpaper_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    wallpaper_sha256: Mapped[str | None] = mapped_column(String(64))
    wallpaper_media_type: Mapped[str | None] = mapped_column(String(10))
    wallpaper_content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    windows_restrictions: Mapped[dict[str, bool] | None] = mapped_column(JSON(none_as_null=True))
    maintenance_lift_enabled: Mapped[bool] = mapped_column(Boolean, default=False)

    def to_domain(self) -> WorkstationGroup:
        return WorkstationGroup(
            id=self.id,
            name=self.name,
            theme=self.theme,
            accent_color=self.accent_color,
            per_minute_price_cents=self.per_minute_price_cents,
            updated_at=self.updated_at,
            per_minute_rate_updated_at=self.per_minute_rate_updated_at,
            manager_password_verifier=self.manager_password_verifier,
            lockdown_policy=policy_from_json(self.lockdown_policy_json),
            windows_restrictions=WindowsRestrictions(**(self.windows_restrictions or {})),
            maintenance_lift_enabled=bool(self.maintenance_lift_enabled),
            wallpaper=(
                Wallpaper(self.wallpaper_id, self.wallpaper_sha256, self.wallpaper_media_type)
                if self.wallpaper_id and self.wallpaper_sha256 and self.wallpaper_media_type
                else None
            ),
        )

    @classmethod
    def from_domain(cls, group: WorkstationGroup) -> "WorkstationGroupModel":
        return cls(
            id=group.id,
            name=group.name,
            theme=group.theme,
            accent_color=group.accent_color,
            per_minute_price_cents=group.per_minute_price_cents,
            updated_at=group.updated_at or datetime.datetime.now(datetime.UTC),
            per_minute_rate_updated_at=group.per_minute_rate_updated_at,
            manager_password_verifier=group.manager_password_verifier,
            lockdown_policy_json=policy_to_json(group.lockdown_policy),
            maintenance_lift_enabled=group.maintenance_lift_enabled,
        )


class PostgresWorkstationGroupRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def get(self, group_id: str) -> WorkstationGroup | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WorkstationGroupModel, group_id)
            return model.to_domain() if model else None

    async def list(self) -> list[WorkstationGroup]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(WorkstationGroupModel).order_by(WorkstationGroupModel.id)
            )
            return [model.to_domain() for model in result]

    async def save(
        self, group: WorkstationGroup, *, update_accent_color: bool = True
    ) -> WorkstationGroup:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WorkstationGroupModel, group.id)
            if model is None:
                model = WorkstationGroupModel.from_domain(group)
                session.add(model)
            else:
                model.name = group.name
                model.theme = group.theme
                if update_accent_color:
                    model.accent_color = group.accent_color
                model.per_minute_price_cents = group.per_minute_price_cents
                model.updated_at = group.updated_at or datetime.datetime.now(datetime.UTC)
                model.per_minute_rate_updated_at = group.per_minute_rate_updated_at
                model.manager_password_verifier = group.manager_password_verifier
                model.lockdown_policy_json = policy_to_json(group.lockdown_policy)
            await session.commit()
            return model.to_domain()

    async def delete(self, group_id: str) -> None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WorkstationGroupModel, group_id)
            if model is not None:
                await session.delete(model)
                await session.commit()

    async def set_windows_restrictions(
        self, group_id: str, restrictions: WindowsRestrictions
    ) -> WorkstationGroup | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                update(WorkstationGroupModel)
                .where(WorkstationGroupModel.id == group_id)
                .values(windows_restrictions=dataclasses.asdict(restrictions))
                .returning(WorkstationGroupModel)
            )
            result = model.to_domain() if model else None
            await session.commit()
            return result

    async def set_maintenance_lift(self, group_id: str, enabled: bool) -> WorkstationGroup | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                update(WorkstationGroupModel)
                .where(WorkstationGroupModel.id == group_id)
                .values(maintenance_lift_enabled=enabled)
                .returning(WorkstationGroupModel)
            )
            result = model.to_domain() if model else None
            await session.commit()
            return result

    async def set_wallpaper(
        self, group_id: str, wallpaper: Wallpaper | None, content: bytes | None
    ) -> bool:
        async with open_session(self._engine_provider) as session:
            updated_id = await session.scalar(
                update(WorkstationGroupModel)
                .where(WorkstationGroupModel.id == group_id)
                .values(
                    wallpaper_id=wallpaper.id if wallpaper else None,
                    wallpaper_sha256=wallpaper.sha256 if wallpaper else None,
                    wallpaper_media_type=wallpaper.media_type if wallpaper else None,
                    wallpaper_content=content,
                )
                .returning(WorkstationGroupModel.id)
            )
            await session.commit()
            return updated_id is not None

    async def get_wallpaper(
        self, group_id: str, wallpaper_id: uuid.UUID, *, device: Workstation | None = None
    ) -> tuple[Wallpaper, bytes] | None:
        query = select(
            WorkstationGroupModel.wallpaper_sha256,
            WorkstationGroupModel.wallpaper_media_type,
            WorkstationGroupModel.wallpaper_content,
        ).where(
            WorkstationGroupModel.id == group_id,
            WorkstationGroupModel.wallpaper_id == wallpaper_id,
        )
        if device is not None:
            # Match the assignment and enrollment in the same database snapshot.
            query = query.join(
                WorkstationModel, WorkstationModel.group_id == WorkstationGroupModel.id
            ).where(
                WorkstationModel.id == device.id,
                WorkstationModel.device_id == device.device_id,
                WorkstationModel.installation_id == device.installation_id,
                WorkstationModel.archived_at.is_(None),
                WorkstationModel.equipment_type == EquipmentType.PC.value,
                WorkstationModel.status != WorkstationStatus.DISABLED.value,
            )
        async with open_session(self._engine_provider) as session:
            model = (await session.execute(query)).one_or_none()
            if model is None:
                return None
            sha256, media_type, content = model
            assert sha256 is not None and media_type is not None and content is not None
            return Wallpaper(wallpaper_id, sha256, media_type), content
