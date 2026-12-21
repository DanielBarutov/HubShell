from __future__ import annotations

import dataclasses
import datetime
import uuid
from collections.abc import Mapping

from sqlalchemy import JSON, DateTime, String, select, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm.attributes import flag_modified

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.modules.workstations.domain import (
    MapPosition,
    Workstation,
    WorkstationSessionMode,
    WorkstationStatus,
    validate_map_layout,
)
from gameclub_backend.modules.workstations.domain_relay import RelaySettings
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictionsReport
from gameclub_backend.modules.workstations.infrastructure.deployment_freeze import (
    require_membership_change_allowed,
)


class WorkstationBase(DeclarativeBase):
    pass


class WorkstationModel(WorkstationBase):
    __tablename__ = "workstations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    device_id: Mapped[str | None] = mapped_column(
        String(128), unique=True, index=True, nullable=True
    )
    equipment_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pc", server_default="pc"
    )
    relay_settings: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    mac_address: Mapped[str | None] = mapped_column(
        String(17), unique=True, index=True, nullable=True
    )
    installation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    session_mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=WorkstationSessionMode.LOCAL_LEDGER.value,
        server_default=WorkstationSessionMode.LOCAL_LEDGER.value,
    )
    name: Mapped[str] = mapped_column(String(128))
    group_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    position: Mapped[int | None] = mapped_column(nullable=True)
    map_position: Mapped[dict[str, int] | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(32))
    last_seen_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    client_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disabled_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    windows_restrictions_report: Mapped[dict[str, str | None] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    archived_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def to_domain(self) -> Workstation:
        return Workstation(
            id=self.id,
            device_id=self.device_id,
            equipment_type=EquipmentType(self.equipment_type),
            relay_settings=RelaySettings(**self.relay_settings) if self.relay_settings else None,
            name=self.name,
            group_id=self.group_id,
            position=self.position,
            map_position=MapPosition(**self.map_position) if self.map_position else None,
            status=WorkstationStatus(self.status),
            last_seen_at=self.last_seen_at,
            client_version=self.client_version,
            disabled_reason=self.disabled_reason,
            capabilities=tuple(self.capabilities or ()),
            archived_at=self.archived_at,
            mac_address=self.mac_address,
            installation_id=self.installation_id,
            session_mode=WorkstationSessionMode(self.session_mode),
            windows_restrictions_report=(
                WindowsRestrictionsReport(**self.windows_restrictions_report)
                if self.windows_restrictions_report is not None
                else None
            ),
        )

    @classmethod
    def from_domain(cls, workstation: Workstation) -> WorkstationModel:
        return cls(
            id=workstation.id,
            device_id=workstation.device_id,
            equipment_type=workstation.equipment_type.value,
            relay_settings=(
                {
                    "ip": workstation.relay_settings.ip,
                    "port": workstation.relay_settings.port,
                    "deviceid": workstation.relay_settings.deviceid,
                }
                if workstation.relay_settings
                else None
            ),
            name=workstation.name,
            group_id=workstation.group_id,
            position=workstation.position,
            map_position=dataclasses.asdict(workstation.map_position)
            if workstation.map_position
            else None,
            status=workstation.status.value,
            last_seen_at=workstation.last_seen_at,
            client_version=workstation.client_version,
            disabled_reason=workstation.disabled_reason,
            capabilities=list(workstation.capabilities),
            archived_at=workstation.archived_at,
            mac_address=workstation.mac_address,
            installation_id=workstation.installation_id,
            session_mode=workstation.session_mode.value,
        )


class PostgresWorkstationRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WorkstationModel, workstation_id)
            return model.to_domain() if model else None

    async def get_by_device_id(self, device_id: str) -> Workstation | None:
        async with open_session(self._engine_provider) as session:
            result = await session.scalar(
                select(WorkstationModel).where(WorkstationModel.device_id == device_id)
            )
            return result.to_domain() if result else None

    async def get_by_mac_address(self, mac_address: str) -> Workstation | None:
        async with open_session(self._engine_provider) as session:
            result = await session.scalar(
                select(WorkstationModel).where(WorkstationModel.mac_address == mac_address)
            )
            return result.to_domain() if result else None

    async def list(self) -> list[Workstation]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(WorkstationModel)
                .where(WorkstationModel.archived_at.is_(None))
                .order_by(
                    WorkstationModel.position.is_(None),
                    WorkstationModel.position,
                )
                .execution_options(gameclub_query_name="workstations.list")
            )
            return [model.to_domain() for model in result]

    async def list_including_archived(self) -> list[Workstation]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(select(WorkstationModel).order_by(WorkstationModel.id))
            return [row.to_domain() for row in rows]

    async def save(self, workstation: Workstation) -> Workstation:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WorkstationModel, workstation.id)
            membership_fields = (
                "device_id",
                "equipment_type",
                "archived_at",
                "installation_id",
                "mac_address",
            )
            affects_pc = workstation.equipment_type is EquipmentType.PC or (
                model is not None and model.equipment_type == EquipmentType.PC.value
            )
            if affects_pc and (
                model is None
                or any(
                    getattr(model, key) != getattr(workstation, key) for key in membership_fields
                )
            ):
                await require_membership_change_allowed(session)
            if model is None:
                session.add(WorkstationModel.from_domain(workstation))
            else:
                if (
                    model.installation_id != workstation.installation_id
                    or model.device_id != workstation.device_id
                ):
                    model.windows_restrictions_report = None
                    # The old installation may have reported after this row was read.
                    flag_modified(model, "windows_restrictions_report")
                for key, value in WorkstationModel.from_domain(workstation).__dict__.items():
                    if not key.startswith("_") and key != "map_position":
                        setattr(model, key, value)
            await session.commit()
            return workstation

    async def record_heartbeat(
        self,
        device_id: str,
        now: datetime.datetime,
        client_version: str | None,
        capabilities: tuple[str, ...],
        *,
        installation_id: str | None = None,
        windows_restrictions_report: WindowsRestrictionsReport | None = None,
    ) -> Workstation | None:
        values: dict[str, object] = {
            "status": WorkstationStatus.ONLINE.value,
            "last_seen_at": now,
            "capabilities": list(capabilities),
        }
        if client_version:
            values["client_version"] = client_version
        if windows_restrictions_report is not None:
            values["windows_restrictions_report"] = dataclasses.asdict(windows_restrictions_report)
        conditions = [
            WorkstationModel.device_id == device_id,
            WorkstationModel.archived_at.is_(None),
            WorkstationModel.equipment_type != EquipmentType.XBOX.value,
            WorkstationModel.status != WorkstationStatus.DISABLED.value,
        ]
        if installation_id is not None:
            conditions.append(WorkstationModel.installation_id == installation_id)
        async with open_session(self._engine_provider) as session, begin_session(session):
            updated_model = await session.scalar(
                update(WorkstationModel)
                .where(*conditions)
                .values(**values)
                .returning(WorkstationModel)
            )
            if updated_model is not None:
                return updated_model.to_domain()
            current = await session.scalar(
                select(WorkstationModel).where(WorkstationModel.device_id == device_id)
            )
            if current is None:
                return None
            if current.equipment_type == EquipmentType.XBOX.value:
                return current.to_domain()
            if current.archived_at is not None or (
                installation_id is not None and current.installation_id != installation_id
            ):
                return None
            if current.status == WorkstationStatus.DISABLED.value:
                return current.to_domain()
            return None

    async def save_map_positions(self, positions: Mapping[uuid.UUID, MapPosition]) -> None:
        async with open_session(self._engine_provider) as session:
            # Lock in one order so concurrent layout edits validate the latest coordinates.
            result = await session.scalars(
                select(WorkstationModel)
                .where(WorkstationModel.archived_at.is_(None))
                .order_by(WorkstationModel.id)
                .with_for_update()
            )
            active = {model.id: model for model in result}
            if positions.keys() - active.keys():
                raise ApplicationError(ErrorCode.NOT_FOUND, "Место больше недоступно")
            final = (
                positions[model.id]
                if model.id in positions
                else MapPosition(**model.map_position)
                if model.map_position
                else None
                for model in active.values()
            )
            validate_map_layout(position for position in final if position is not None)
            for workstation_id, position in positions.items():
                active[workstation_id].map_position = dataclasses.asdict(position)
            await session.commit()

    async def delete(self, workstation_id: uuid.UUID) -> None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WorkstationModel, workstation_id)
            if model is not None:
                if model.equipment_type == EquipmentType.PC.value:
                    await require_membership_change_allowed(session)
                await session.delete(model)
                await session.commit()
