from __future__ import annotations

import dataclasses
import datetime
import typing
import uuid
from collections.abc import Awaitable, Callable, Mapping

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.workstations.application.ports import (
    BookingPc,
    Clock,
    DeviceWorkstation,
    OccupancyPlace,
    RelayControl,
    WorkstationGroupRepository,
    WorkstationRepository,
    WorkstationSnapshotCache,
)
from gameclub_backend.modules.workstations.domain import (
    MapPosition,
    Wallpaper,
    Workstation,
    WorkstationGroup,
    WorkstationSessionMode,
    WorkstationStatus,
    effective_workstation_group_id,
    normalize_mac_address,
)
from gameclub_backend.modules.workstations.domain_relay import RelaySettings
from gameclub_backend.modules.workstations.domain_windows import (
    MAINTENANCE_LIFT_MINUTES,
    WindowsRestrictions,
    WindowsRestrictionsReport,
)

LEGACY_WORKSTATION_GROUP_IDS = frozenset({"main", "vip"})


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class WorkstationService:
    def __init__(
        self,
        repository: WorkstationRepository,
        clock: Clock | None = None,
        stale_after_seconds: int = 45,
        offline_after_seconds: int = 120,
        groups: WorkstationGroupRepository | None = None,
        cache: WorkstationSnapshotCache | None = None,
        cache_ttl_seconds: int = 4,
        relay: RelayControl | None = None,
        has_active_session: Callable[[uuid.UUID], Awaitable[bool]] | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or UtcClock()
        self._stale_after = datetime.timedelta(seconds=stale_after_seconds)
        self._offline_after = datetime.timedelta(seconds=offline_after_seconds)
        self._groups = groups
        self._cache = cache
        self._cache_ttl_seconds = cache_ttl_seconds
        self._relay = relay
        self._has_active_session = has_active_session

    async def register(
        self,
        device_id: str | None,
        name: str,
        group_id: str | None = None,
        position: int | None = None,
        client_version: str | None = None,
        capabilities: typing.Sequence[str] = (),
        mac_address: str | None = None,
        session_mode: WorkstationSessionMode = WorkstationSessionMode.SERVER_OWNED,
        equipment_type: EquipmentType = EquipmentType.PC,
        relay_settings: RelaySettings | None = None,
    ) -> Workstation:
        try:
            equipment_type = EquipmentType(equipment_type)
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid equipment type") from error
        if equipment_type is EquipmentType.XBOX:
            if device_id or mac_address or client_version or capabilities:
                raise ApplicationError(
                    ErrorCode.INVALID_ARGUMENT, "Xbox cannot have PC device settings"
                )
            session_mode = WorkstationSessionMode.SERVER_OWNED
        try:
            normalized_mac = normalize_mac_address(mac_address) if mac_address else None
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        normalized_device_id = device_id.strip() if device_id else ""
        if not normalized_device_id and normalized_mac:
            normalized_device_id = f"mac-{normalized_mac.replace(':', '').lower()}"
        normalized_name = name.strip()
        if (equipment_type is EquipmentType.PC and not normalized_device_id) or not normalized_name:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "name and either device_id or mac_address are required",
            )
        if normalized_device_id and await self._repository.get_by_device_id(normalized_device_id):
            raise ApplicationError(ErrorCode.CONFLICT, "Workstation already registered")
        if normalized_mac and await self._repository.get_by_mac_address(normalized_mac):
            raise ApplicationError(ErrorCode.CONFLICT, "MAC address is already assigned")

        try:
            workstation = Workstation(
                id=uuid.uuid4(),
                device_id=normalized_device_id or None,
                equipment_type=equipment_type,
                relay_settings=relay_settings,
                status=WorkstationStatus.ONLINE
                if equipment_type is EquipmentType.XBOX
                else WorkstationStatus.UNKNOWN,
                name=normalized_name,
                group_id=group_id,
                position=position,
                client_version=client_version,
                capabilities=self._normalize_capabilities(capabilities),
                mac_address=normalized_mac,
                session_mode=session_mode,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        saved = await self._with_group_theme(await self._repository.save(workstation))
        await self._invalidate_cache()
        return saved

    async def heartbeat(
        self,
        device_id: str,
        client_version: str | None = None,
        capabilities: typing.Sequence[str] = (),
        *,
        installation_id: str | None = None,
        windows_restrictions_report: WindowsRestrictionsReport | None = None,
    ) -> Workstation:
        if windows_restrictions_report is not None and not installation_id:
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Device enrollment is not active")
        device_id = device_id.strip()
        saved = await self._repository.record_heartbeat(
            device_id,
            self._clock.now(),
            client_version,
            self._normalize_capabilities(capabilities),
            installation_id=installation_id,
            windows_restrictions_report=windows_restrictions_report,
        )
        if saved is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        if saved.equipment_type is EquipmentType.XBOX:
            raise ApplicationError(ErrorCode.CONFLICT, "Xbox has no PC heartbeat")
        if saved.status is WorkstationStatus.DISABLED:
            raise ApplicationError(ErrorCode.CONFLICT, "Workstation is disabled")
        return await self._with_group_theme(saved)

    async def get_by_device_id(self, device_id: str) -> Workstation:
        workstation = await self._repository.get_by_device_id(device_id.strip())
        if workstation is None or workstation.archived_at is not None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        return await self._with_group_theme(workstation)

    async def get_device_workstation(self, device_id: str) -> DeviceWorkstation:
        workstation = await self._repository.get_by_device_id(device_id.strip())
        if workstation is None or workstation.archived_at is not None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        return DeviceWorkstation(
            id=workstation.id,
            session_mode=workstation.session_mode,
            group_id=workstation.group_id,
        )

    async def maintenance_lift_enabled(self, workstation: Workstation) -> bool:
        if self._groups is None or workstation.group_id is None:
            return False
        group = await self._groups.get(workstation.group_id)
        return group is not None and group.maintenance_lift_enabled

    async def request_maintenance_lift(
        self, device_id: str, installation_id: str | None
    ) -> datetime.datetime:
        if not installation_id:
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Device enrollment is not active")
        workstation = await self._repository.get_by_device_id(device_id.strip())
        if (
            workstation is None
            or workstation.archived_at is not None
            or workstation.installation_id != installation_id
            or workstation.status is WorkstationStatus.DISABLED
            or workstation.equipment_type is EquipmentType.XBOX
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Temporary lift is not permitted")
        if not await self.maintenance_lift_enabled(workstation):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Temporary lift is not permitted")
        if self._has_active_session is None or await self._has_active_session(workstation.id):
            raise ApplicationError(ErrorCode.CONFLICT, "Workstation is not idle")
        return self._clock.now() + datetime.timedelta(minutes=MAINTENANCE_LIFT_MINUTES)

    async def verify_maintenance_restore(self, device_id: str, installation_id: str | None) -> None:
        if not installation_id:
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Device enrollment is not active")
        workstation = await self._repository.get_by_device_id(device_id.strip())
        if (
            workstation is None
            or workstation.archived_at is not None
            or workstation.installation_id != installation_id
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Device enrollment is not active")

    async def download_wallpaper(
        self, principal: Principal, wallpaper_id: uuid.UUID
    ) -> tuple[Wallpaper, bytes]:
        if (
            principal.subject_type is not SubjectType.DEVICE
            or not principal.can("workstations.connect")
            or not principal.installation_id
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Device identity is not permitted")
        workstation = await self._repository.get_by_device_id(principal.subject_id)
        if (
            workstation is None
            or workstation.archived_at is not None
            or workstation.status is WorkstationStatus.DISABLED
            or workstation.equipment_type is not EquipmentType.PC
            or workstation.installation_id != principal.installation_id
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Device enrollment is not active")
        if self._groups is not None and workstation.group_id:
            result = await self._groups.get_wallpaper(
                workstation.group_id, wallpaper_id, device=workstation
            )
            if result is not None:
                return result
        raise ApplicationError(ErrorCode.NOT_FOUND, "Wallpaper not assigned to device")

    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        workstation = await self._repository.get(workstation_id)
        if workstation is None or workstation.archived_at is not None:
            return None
        return await self._with_group_theme(workstation)

    async def disable(self, workstation_id: uuid.UUID, reason: str) -> Workstation:
        workstation = await self._repository.get(workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        saved = await self._repository.save(workstation.disable(reason))
        await self._invalidate_cache()
        return saved

    async def update(
        self,
        workstation_id: uuid.UUID,
        name: str,
        group_id: str | None,
        position: int | None,
        mac_address: str | None = None,
        relay_settings: RelaySettings | None = None,
        relay_settings_provided: bool = False,
    ) -> Workstation:
        workstation = await self._repository.get(workstation_id)
        if workstation is None or workstation.archived_at is not None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        if workstation.equipment_type is EquipmentType.XBOX and mac_address:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Xbox cannot have a MAC address")
        normalized_name = name.strip()
        normalized_group = group_id.strip().lower() if group_id else None
        if not normalized_name:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Workstation name is required")
        try:
            normalized_mac = normalize_mac_address(mac_address) if mac_address else None
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        if normalized_mac != workstation.mac_address and workstation.installation_id:
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Workstation is already bound; use the explicit rebind flow",
            )
        if normalized_mac and normalized_mac != workstation.mac_address:
            assigned = await self._repository.get_by_mac_address(normalized_mac)
            if assigned is not None and assigned.id != workstation_id:
                raise ApplicationError(ErrorCode.CONFLICT, "MAC address is already assigned")
        if (
            normalized_group
            and self._groups
            and normalized_group not in LEGACY_WORKSTATION_GROUP_IDS
            and await self._groups.get(normalized_group) is None
        ):
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation group not found")
        try:
            updated = dataclasses.replace(
                workstation,
                name=normalized_name,
                group_id=normalized_group,
                position=position,
                mac_address=normalized_mac,
                relay_settings=relay_settings
                if relay_settings_provided
                else workstation.relay_settings,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        saved = await self._with_group_theme(await self._repository.save(updated))
        await self._invalidate_cache()
        return saved

    async def save_map_positions(self, positions: Mapping[uuid.UUID, MapPosition]) -> None:
        try:
            await self._repository.save_map_positions(positions)
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        await self._invalidate_cache()

    async def test_relay(self, workstation_id: uuid.UUID, on: bool) -> str:
        workstation = await self.get(workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        if (
            workstation.equipment_type is not EquipmentType.XBOX
            or workstation.relay_settings is None
        ):
            raise ApplicationError(ErrorCode.CONFLICT, "Save Xbox relay settings before testing")
        if self._relay is None:
            raise ApplicationError(ErrorCode.DEPENDENCY_UNAVAILABLE, "Relay control is unavailable")
        return await self._relay.set_state(workstation.relay_settings, on)

    async def enroll_by_mac(
        self,
        mac_addresses: typing.Sequence[str],
        installation_id: str,
    ) -> Workstation | None:
        normalized_installation_id = installation_id.strip()
        if not normalized_installation_id or len(normalized_installation_id) > 128:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Installation identity is required")
        normalized_macs: list[str] = []
        for mac in mac_addresses:
            try:
                normalized_macs.append(normalize_mac_address(mac))
            except ValueError:
                continue
        if not normalized_macs:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "At least one valid MAC is required")

        workstation = None
        for mac in dict.fromkeys(normalized_macs):
            workstation = await self._repository.get_by_mac_address(mac)
            if workstation is not None:
                break
        if workstation is None:
            return None
        if (
            workstation.installation_id
            and workstation.installation_id != normalized_installation_id
        ):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED,
                "Workstation is already bound to another installation",
            )
        if workstation.installation_id is None:
            workstation = await self._repository.save(
                dataclasses.replace(workstation, installation_id=normalized_installation_id)
            )
            await self._invalidate_cache()
        return await self._with_group_theme(workstation)

    async def enable(self, workstation_id: uuid.UUID) -> Workstation:
        workstation = await self._repository.get(workstation_id)
        if workstation is None or workstation.archived_at is not None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        saved = await self._with_group_theme(await self._repository.save(workstation.enable()))
        await self._invalidate_cache()
        return saved

    async def archive(self, workstation_id: uuid.UUID) -> None:
        workstation = await self._repository.get(workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        if workstation.archived_at is None:
            await self._repository.save(workstation.archive(self._clock.now()))
            await self._invalidate_cache()

    async def list(self) -> list[Workstation]:
        if self._cache is not None:
            cached = await self._cache.get()
            if cached is not None:
                now = self._clock.now()
                return [
                    workstation.status_at(now, self._stale_after, self._offline_after)
                    for workstation in cached
                ]
        now = self._clock.now()
        groups = (
            {group.id: group for group in await self._groups.list()}
            if self._groups is not None
            else {}
        )
        workstations: list[Workstation] = []
        for workstation in await self._repository.list():
            if workstation.archived_at is not None:
                continue
            prepared = workstation.status_at(now, self._stale_after, self._offline_after)
            if self._groups is not None and prepared.group_id:
                prepared = self._apply_group_theme(prepared, groups.get(prepared.group_id))
            workstations.append(prepared)
        if self._cache is not None:
            await self._cache.set(workstations, self._cache_ttl_seconds)
        return workstations

    async def list_occupancy_places(self, now: datetime.datetime) -> list[OccupancyPlace]:
        """Read current equipment and display names without using the operator snapshot cache."""
        groups = (
            {group.id: group.name for group in await self._groups.list()} if self._groups else {}
        )
        places = []
        for workstation in await self._repository.list():
            if workstation.archived_at is not None:
                continue
            group_id = effective_workstation_group_id(workstation.group_id)
            status = workstation.status_at(now, self._stale_after, self._offline_after).status
            places.append(
                OccupancyPlace(
                    id=workstation.id,
                    name=workstation.name,
                    zone=groups.get(group_id, "VIP-зона" if group_id == "vip" else "Обычный зал"),
                    equipment_type=workstation.equipment_type,
                    operational=status is WorkstationStatus.ONLINE,
                )
            )
        return places

    async def booking_pcs(
        self, now: datetime.datetime, workstation_id: uuid.UUID | None = None
    ) -> list[BookingPc]:
        """Read current bookable PCs, bypassing the operator cache."""
        rows = (
            await self._repository.list()
            if workstation_id is None
            else [await self._repository.get(workstation_id)]
        )
        return [
            BookingPc(row.id, row.name, effective_workstation_group_id(row.group_id))
            for row in rows
            if row is not None
            and row.archived_at is None
            and row.equipment_type is EquipmentType.PC
            and row.status_at(now, self._stale_after, self._offline_after).status
            is WorkstationStatus.ONLINE
        ]

    async def _invalidate_cache(self) -> None:
        if self._cache is not None:
            await self._cache.invalidate()

    async def _with_group_theme(self, workstation: Workstation) -> Workstation:
        if self._groups is None or not workstation.group_id:
            return workstation
        group = await self._groups.get(workstation.group_id)
        return self._apply_group_theme(workstation, group)

    @staticmethod
    def _apply_group_theme(workstation: Workstation, group: WorkstationGroup | None) -> Workstation:
        return dataclasses.replace(
            workstation,
            theme=group.theme if group else "standard",
            accent_color=group.accent_color if group else None,
            manager_password_verifier=group.manager_password_verifier if group else None,
            lockdown_policy=group.lockdown_policy if group else workstation.lockdown_policy,
            wallpaper=group.wallpaper if group else None,
            windows_restrictions=group.windows_restrictions if group else WindowsRestrictions(),
            maintenance_lift_enabled=group.maintenance_lift_enabled if group else False,
        )

    @staticmethod
    def _normalize_capabilities(capabilities: typing.Sequence[str]) -> tuple[str, ...]:
        return tuple(sorted({value.strip() for value in capabilities if value.strip()}))
