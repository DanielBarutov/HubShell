import json
import typing
import uuid

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.domain import SessionSnapshot
from gameclub_backend.modules.sessions.presentation.http import SessionSnapshotResponse
from gameclub_backend.modules.workstations.application.commands import (
    WorkstationCommandService,
)
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import (
    MAP_COORDINATE_MAX,
    MapPosition,
    Workstation,
    WorkstationSessionMode,
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.domain_commands import (
    WorkstationCommand,
    WorkstationCommandStatus,
)
from gameclub_backend.modules.workstations.domain_relay import RelaySettings
from gameclub_backend.presentation.http.auth import require_permissions

Operator = typing.Annotated[Principal, Depends(require_permissions("workstations.manage"))]


class RelaySettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ip: str = Field(min_length=1, max_length=45)
    port: int = Field(ge=1, le=65535, strict=True)
    deviceid: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_settings(self) -> "RelaySettingsRequest":
        RelaySettings(**self.model_dump())
        return self


class RegisterWorkstationRequest(BaseModel):
    equipment_type: EquipmentType = EquipmentType.PC
    relay_settings: RelaySettingsRequest | None = None
    device_id: str | None = Field(default=None, max_length=128)
    mac_address: str | None = Field(default=None, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    group_id: str | None = Field(default=None, max_length=128)
    position: int | None = Field(default=None, ge=0)
    client_version: str | None = Field(default=None, max_length=64)
    capabilities: list[str] = Field(default_factory=list)


class UpdateWorkstationRequest(BaseModel):
    relay_settings: RelaySettingsRequest | None = None
    name: str = Field(min_length=1, max_length=128)
    group_id: str | None = Field(default=None, max_length=128)
    position: int | None = Field(default=None, ge=0)
    mac_address: str | None = Field(default=None, max_length=32)


class MapPositionBody(BaseModel):
    x: int = Field(ge=0, le=MAP_COORDINATE_MAX, strict=True)
    y: int = Field(ge=0, le=MAP_COORDINATE_MAX, strict=True)


class MapPositionUpdate(MapPositionBody):
    workstation_id: uuid.UUID


class MapLayoutRequest(BaseModel):
    positions: list[MapPositionUpdate] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def unique_places(self) -> "MapLayoutRequest":
        if len({item.workstation_id for item in self.positions}) != len(self.positions):
            raise ValueError("Место повторяется в схеме")
        return self


class HeartbeatRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    client_version: str | None = Field(default=None, max_length=64)
    capabilities: list[str] = Field(default_factory=list)


class DisableWorkstationRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=255)


class DispatchCommandRequest(BaseModel):
    command_type: str = Field(min_length=1, max_length=64)
    payload: dict[str, typing.Any] = Field(default_factory=dict)


class WorkstationCommandResponse(BaseModel):
    id: uuid.UUID
    workstation_id: uuid.UUID
    command_type: str
    payload: dict[str, typing.Any]
    idempotency_key: str
    status: WorkstationCommandStatus
    created_at: str
    expires_at: str
    acknowledged_at: str | None
    acknowledgement_message: str | None

    @classmethod
    def from_domain(cls, command: WorkstationCommand) -> "WorkstationCommandResponse":
        return cls(
            id=command.id,
            workstation_id=command.workstation_id,
            command_type=command.command_type,
            payload=json.loads(command.payload_json),
            idempotency_key=command.idempotency_key,
            status=command.status,
            created_at=command.created_at.isoformat(),
            expires_at=command.expires_at.isoformat(),
            acknowledged_at=(
                command.acknowledged_at.isoformat() if command.acknowledged_at else None
            ),
            acknowledgement_message=command.acknowledgement_message,
        )


class WorkstationResponse(BaseModel):
    relay_off_pending: bool = False
    transfer_reserved: bool = False
    relay_settings: RelaySettingsRequest | None = None
    id: uuid.UUID
    device_id: str | None
    equipment_type: EquipmentType = EquipmentType.PC
    name: str
    group_id: str | None
    position: int | None
    map_position: MapPositionBody | None = None
    status: WorkstationStatus
    last_seen_at: str | None
    client_version: str | None
    disabled_reason: str | None
    capabilities: tuple[str, ...]
    theme: str
    archived_at: str | None
    mac_address: str | None
    installation_bound: bool
    active_session_id: uuid.UUID | None = None
    active_session_status: str | None = None
    session_server_time: str | None = None
    session_snapshot: SessionSnapshotResponse | None = None
    windows_restrictions_applied_version: str | None = None
    windows_restrictions_failed_version: str | None = None
    windows_restrictions_failed_reason: str | None = None

    @classmethod
    def from_domain(
        cls,
        workstation: Workstation,
        session_snapshot: SessionSnapshot | None = None,
        relay_off_pending: bool = False,
        transfer_reserved: bool = False,
    ) -> "WorkstationResponse":
        report = workstation.windows_restrictions_report
        return cls(
            windows_restrictions_applied_version=report.applied_version if report else None,
            windows_restrictions_failed_version=report.failed_version if report else None,
            windows_restrictions_failed_reason=report.failed_reason if report else None,
            relay_off_pending=relay_off_pending,
            transfer_reserved=transfer_reserved,
            relay_settings=(
                RelaySettingsRequest(
                    ip=workstation.relay_settings.ip,
                    port=workstation.relay_settings.port,
                    deviceid=workstation.relay_settings.deviceid,
                )
                if workstation.relay_settings
                else None
            ),
            id=workstation.id,
            device_id=workstation.device_id,
            equipment_type=workstation.equipment_type,
            name=workstation.name,
            group_id=workstation.group_id,
            position=workstation.position,
            map_position=MapPositionBody(x=workstation.map_position.x, y=workstation.map_position.y)
            if workstation.map_position
            else None,
            status=workstation.status,
            last_seen_at=workstation.last_seen_at.isoformat() if workstation.last_seen_at else None,
            client_version=workstation.client_version,
            disabled_reason=workstation.disabled_reason,
            capabilities=workstation.capabilities,
            theme=workstation.theme,
            archived_at=workstation.archived_at.isoformat() if workstation.archived_at else None,
            mac_address=workstation.mac_address,
            installation_bound=workstation.installation_id is not None,
            active_session_id=session_snapshot.session.id if session_snapshot else None,
            active_session_status=(
                session_snapshot.session.status.value if session_snapshot else None
            ),
            session_server_time=(
                session_snapshot.server_time.isoformat() if session_snapshot else None
            ),
            session_snapshot=(
                SessionSnapshotResponse.from_domain(session_snapshot) if session_snapshot else None
            ),
        )


def create_router(
    service: WorkstationService,
    command_service: WorkstationCommandService | None = None,
    session_service: SessionService | None = None,
    pending_relay_workstations: typing.Callable[[], typing.Awaitable[set[uuid.UUID]]] | None = None,
    reserved_transfer_targets: typing.Callable[[], typing.Awaitable[set[uuid.UUID]]] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/workstations", tags=["workstations"])
    operator = Depends(require_permissions("workstations.manage"))

    @router.get("", response_model=list[WorkstationResponse], dependencies=[operator])
    async def list_workstations() -> list[WorkstationResponse]:
        workstations = await service.list()
        pending = await pending_relay_workstations() if pending_relay_workstations else set()
        reserved = await reserved_transfer_targets() if reserved_transfer_targets else set()
        snapshots_by_workstation_id: dict[uuid.UUID, SessionSnapshot] = {}
        if session_service is not None:
            for active_session in await session_service.list(active_only=True):
                snapshots_by_workstation_id[
                    active_session.workstation_id
                ] = await session_service.snapshot(active_session.id)
        return [
            WorkstationResponse.from_domain(
                item,
                snapshots_by_workstation_id.get(item.id),
                relay_off_pending=item.id in pending,
                transfer_reserved=item.id in reserved,
            )
            for item in workstations
        ]

    @router.post("", response_model=WorkstationResponse, status_code=status.HTTP_201_CREATED)
    async def register_workstation(
        body: RegisterWorkstationRequest,
        principal: Operator,
    ) -> WorkstationResponse:
        del principal
        workstation = await service.register(
            **body.model_dump(exclude={"relay_settings"}),
            relay_settings=RelaySettings(**body.relay_settings.model_dump())
            if body.relay_settings
            else None,
            session_mode=WorkstationSessionMode.LOCAL_LEDGER,
        )
        return WorkstationResponse.from_domain(workstation)

    @router.post("/heartbeat", response_model=WorkstationResponse)
    async def heartbeat(
        body: HeartbeatRequest,
        principal: Operator,
    ) -> WorkstationResponse:
        del principal
        workstation = await service.heartbeat(
            body.device_id,
            body.client_version,
            capabilities=body.capabilities,
        )
        snapshot = None
        if session_service is not None:
            active_sessions = await session_service.list(
                workstation_id=workstation.id,
                active_only=True,
            )
            if active_sessions:
                snapshot = await session_service.snapshot(active_sessions[0].id)
        return WorkstationResponse.from_domain(workstation, snapshot)

    @router.post("/{workstation_id}/disable", response_model=WorkstationResponse)
    async def disable(
        workstation_id: uuid.UUID,
        body: DisableWorkstationRequest,
        principal: Operator,
    ) -> WorkstationResponse:
        del principal
        workstation = await service.disable(workstation_id, body.reason)
        return WorkstationResponse.from_domain(workstation)

    @router.put("/map-layout", status_code=status.HTTP_204_NO_CONTENT)
    async def save_map_layout(body: MapLayoutRequest, principal: Operator) -> None:
        del principal
        await service.save_map_positions(
            {item.workstation_id: MapPosition(item.x, item.y) for item in body.positions}
        )

    @router.put("/{workstation_id}", response_model=WorkstationResponse)
    async def update_workstation(
        workstation_id: uuid.UUID,
        body: UpdateWorkstationRequest,
        principal: Operator,
    ) -> WorkstationResponse:
        del principal
        return WorkstationResponse.from_domain(
            await service.update(
                workstation_id,
                **body.model_dump(exclude={"relay_settings"}),
                relay_settings=RelaySettings(**body.relay_settings.model_dump())
                if body.relay_settings
                else None,
                relay_settings_provided="relay_settings" in body.model_fields_set,
            )
        )

    @router.post("/{workstation_id}/relay/{state}")
    async def test_relay(
        workstation_id: uuid.UUID,
        state: typing.Literal["on", "off"],
        principal: Operator,
    ) -> dict[str, str]:
        del principal
        return {"state": await service.test_relay(workstation_id, on=state == "on")}

    @router.post("/{workstation_id}/enable", response_model=WorkstationResponse)
    async def enable_workstation(
        workstation_id: uuid.UUID,
        principal: Operator,
    ) -> WorkstationResponse:
        del principal
        return WorkstationResponse.from_domain(await service.enable(workstation_id))

    @router.delete("/{workstation_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def archive_workstation(workstation_id: uuid.UUID, principal: Operator) -> None:
        del principal
        await service.archive(workstation_id)

    if command_service is not None:

        @router.post(
            "/{workstation_id}/commands",
            response_model=WorkstationCommandResponse,
            status_code=status.HTTP_202_ACCEPTED,
        )
        async def dispatch_command(
            workstation_id: uuid.UUID,
            body: DispatchCommandRequest,
            principal: Operator,
            idempotency_key: str = Header(min_length=1, alias="Idempotency-Key"),
        ) -> WorkstationCommandResponse:
            command = await command_service.dispatch(
                workstation_id=workstation_id,
                command_type=body.command_type,
                payload_json=json.dumps(body.payload),
                idempotency_key=idempotency_key,
            )
            del principal
            return WorkstationCommandResponse.from_domain(command)

        @router.get(
            "/{workstation_id}/commands/{command_id}",
            response_model=WorkstationCommandResponse,
        )
        async def get_command(
            workstation_id: uuid.UUID,
            command_id: uuid.UUID,
            principal: Operator,
        ) -> WorkstationCommandResponse:
            del principal
            command = await command_service.get(workstation_id, command_id)
            return WorkstationCommandResponse.from_domain(command)

    return router
