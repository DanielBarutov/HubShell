from __future__ import annotations

import dataclasses
import datetime
import uuid
from collections.abc import Mapping

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.workstations.domain import (
    MapPosition,
    Workstation,
    WorkstationStatus,
    validate_map_layout,
)
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictionsReport


class InMemoryWorkstationRepository:
    def __init__(self) -> None:
        self._items: dict[uuid.UUID, Workstation] = {}

    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        return self._items.get(workstation_id)

    async def get_by_device_id(self, device_id: str) -> Workstation | None:
        return next(
            (item for item in self._items.values() if item.device_id == device_id),
            None,
        )

    async def get_by_mac_address(self, mac_address: str) -> Workstation | None:
        return next(
            (item for item in self._items.values() if item.mac_address == mac_address),
            None,
        )

    async def list(self) -> list[Workstation]:
        return sorted(
            self._items.values(),
            key=lambda item: (item.position is None, item.position or 0),
        )

    async def list_including_archived(self) -> list[Workstation]:
        return await self.list()

    async def save(self, workstation: Workstation) -> Workstation:
        previous = self._items.get(workstation.id)
        if previous is not None:
            workstation = dataclasses.replace(
                workstation,
                map_position=previous.map_position,
                windows_restrictions_report=(
                    previous.windows_restrictions_report
                    if previous.installation_id == workstation.installation_id
                    and previous.device_id == workstation.device_id
                    else None
                ),
            )
        self._items[workstation.id] = workstation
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
        current = next(
            (item for item in self._items.values() if item.device_id == device_id),
            None,
        )
        if current is None:
            return None
        if current.equipment_type is EquipmentType.XBOX:
            return current
        if current.archived_at is not None or (
            installation_id is not None and current.installation_id != installation_id
        ):
            return None
        if current.status is WorkstationStatus.DISABLED:
            return current
        updated = current.heartbeat(now, client_version, capabilities)
        if windows_restrictions_report is not None:
            updated = dataclasses.replace(
                updated, windows_restrictions_report=windows_restrictions_report
            )
        self._items[current.id] = updated
        return updated

    async def save_map_positions(self, positions: Mapping[uuid.UUID, MapPosition]) -> None:
        active = {item.id: item for item in self._items.values() if item.archived_at is None}
        if positions.keys() - active.keys():
            raise ApplicationError(ErrorCode.NOT_FOUND, "Место больше недоступно")
        final = (positions.get(item.id, item.map_position) for item in active.values())
        validate_map_layout(position for position in final if position is not None)
        for workstation_id, position in positions.items():
            self._items[workstation_id] = dataclasses.replace(
                active[workstation_id], map_position=position
            )

    async def delete(self, workstation_id: uuid.UUID) -> None:
        self._items.pop(workstation_id, None)
