from __future__ import annotations

import datetime
import typing
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.workstations.domain import (
    MapPosition,
    Wallpaper,
    Workstation,
    WorkstationGroup,
    WorkstationSessionMode,
)
from gameclub_backend.modules.workstations.domain_commands import WorkstationCommand
from gameclub_backend.modules.workstations.domain_relay import RelaySettings
from gameclub_backend.modules.workstations.domain_windows import (
    WindowsRestrictions,
    WindowsRestrictionsReport,
)


@dataclass(frozen=True)
class DeviceWorkstation:
    id: uuid.UUID
    session_mode: WorkstationSessionMode
    group_id: str | None


@dataclass(frozen=True)
class OccupancyPlace:
    id: uuid.UUID
    name: str
    zone: str
    equipment_type: EquipmentType
    operational: bool


@dataclass(frozen=True)
class BookingPc:
    id: uuid.UUID
    name: str
    zone_id: str


class RelayControl(typing.Protocol):
    async def set_state(self, settings: RelaySettings, on: bool) -> str:
        """Set and verify the relay output; raise if its state is not confirmed."""


class WorkstationGroupRepository(typing.Protocol):
    async def get(self, group_id: str) -> WorkstationGroup | None:
        """Return one configured workstation group."""

    async def list(self) -> list[WorkstationGroup]:
        """Return configured workstation groups."""

    async def save(
        self, group: WorkstationGroup, *, update_accent_color: bool = True
    ) -> WorkstationGroup:
        """Persist a workstation group."""

    async def delete(self, group_id: str) -> None:
        """Delete a workstation group configuration."""

    async def set_windows_restrictions(
        self, group_id: str, restrictions: WindowsRestrictions
    ) -> WorkstationGroup | None:
        """Replace only the Windows restrictions for an existing zone."""

    async def set_maintenance_lift(
        self, group_id: str, enabled: bool
    ) -> WorkstationGroup | None:
        """Grant or revoke the temporary maintenance lift for an existing zone."""

    async def set_wallpaper(
        self, group_id: str, wallpaper: Wallpaper | None, content: bytes | None
    ) -> bool:
        """Replace or clear the current assignment; return false if the zone is missing."""

    async def get_wallpaper(
        self, group_id: str, wallpaper_id: uuid.UUID, *, device: Workstation | None = None
    ) -> tuple[Wallpaper, bytes] | None:
        """Read the current assignment, optionally checking current device membership."""


class ZoneRateSynchronizer(typing.Protocol):
    async def sync_per_minute_tariff(
        self,
        group_id: str,
        group_name: str,
        price_per_minute_cents: int,
        moment: datetime.datetime,
    ) -> None:
        """Synchronize the internal metered tariff snapshot for a zone."""


class WorkstationRepository(typing.Protocol):
    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        """Return a workstation by ID."""

    async def get_by_device_id(self, device_id: str) -> Workstation | None:
        """Return a workstation by stable device identity."""

    async def get_by_mac_address(self, mac_address: str) -> Workstation | None:
        """Return a workstation assigned to a canonical MAC address."""

    async def list(self) -> list[Workstation]:
        """Return all workstations."""

    async def list_including_archived(self) -> list[Workstation]:
        """Read every PC identity so deployment cannot miss an archived active session."""

    async def save(self, workstation: Workstation) -> Workstation:
        """Persist a workstation."""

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
        """Update telemetry by device identity; return current rows that were not updated."""

    async def save_map_positions(self, positions: Mapping[uuid.UUID, MapPosition]) -> None:
        """Validate and atomically update coordinates of active places."""

    async def delete(self, workstation_id: uuid.UUID) -> None:
        """Delete a workstation from active configuration."""


class WorkstationSnapshotCache(typing.Protocol):
    async def get(self) -> list[Workstation] | None:
        """Return a cached workstation snapshot, if it is still available."""

    async def set(self, workstations: list[Workstation], ttl_seconds: int) -> None:
        """Store a workstation snapshot for a bounded amount of time."""

    async def invalidate(self) -> None:
        """Remove the snapshot after a workstation mutation."""


class ActiveWorkstationSessionReader(typing.Protocol):
    async def get_active_for_workstation(self, workstation_id: uuid.UUID) -> typing.Any | None:
        """Return an active session when a workstation mode cannot be changed."""


class WorkstationCommandRepository(typing.Protocol):
    async def get(self, command_id: uuid.UUID) -> WorkstationCommand | None:
        """Return a command by ID."""

    async def get_by_idempotency_key(self, idempotency_key: str) -> WorkstationCommand | None:
        """Return a command by its idempotency key."""

    async def list_pending(self, workstation_id: uuid.UUID) -> list[WorkstationCommand]:
        """Return commands that still need acknowledgement."""

    async def expire_queued_before(self, now: datetime.datetime) -> None:
        """Mark queued commands past their expiry as expired."""

    async def expire(self, command_id: uuid.UUID, now: datetime.datetime) -> WorkstationCommand:
        """Mark one queued command as expired."""

    async def save(self, command: WorkstationCommand) -> WorkstationCommand:
        """Persist a command or return an idempotent existing command."""

    async def acknowledge(
        self,
        command_id: uuid.UUID,
        success: bool,
        message: str | None,
        now: datetime.datetime,
    ) -> WorkstationCommand:
        """Persist an acknowledgement idempotently."""


class CommandNotifier(typing.Protocol):
    async def notify(self, device_id: str) -> None:
        """Wake a connected device stream."""

    async def wait(self, device_id: str, timeout_seconds: float = 15.0) -> None:
        """Wait until a command may be available for a device."""


class Clock(typing.Protocol):
    def now(self) -> datetime.datetime:
        """Return an aware UTC datetime."""


class WorkstationDeploymentFreeze(typing.Protocol):
    async def freeze(self, deployment_id: uuid.UUID) -> None:
        """Freeze PC membership and identity until this deployment completes."""

    async def unfreeze(self, deployment_id: uuid.UUID) -> None:
        """Release only the matching deployment's membership freeze."""
