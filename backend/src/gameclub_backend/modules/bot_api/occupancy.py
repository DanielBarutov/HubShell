import datetime
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.workstations.application.ports import OccupancyPlace


class PlaceStatus(StrEnum):
    FREE = "free"
    OCCUPIED = "occupied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Place:
    name: str
    zone: str
    equipment_type: EquipmentType
    status: PlaceStatus
    estimated_release_at: datetime.datetime | None


@dataclass
class Counts:
    free: int = 0
    occupied: int = 0
    unavailable: int = 0


@dataclass(frozen=True)
class OccupancySnapshot:
    as_of: datetime.datetime
    counts: dict[EquipmentType, Counts]
    places: list[Place]


class OccupancyReader:
    def __init__(
        self,
        places: Callable[[datetime.datetime], Awaitable[list[OccupancyPlace]]],
        occupied: Callable[
            [datetime.datetime], Awaitable[dict[uuid.UUID, datetime.datetime | None]]
        ],
        protected: Callable[[datetime.datetime], Awaitable[set[uuid.UUID]]],
        relay_pending: Callable[[], Awaitable[set[uuid.UUID]]],
        transfer_targets: Callable[[], Awaitable[set[uuid.UUID]]] | None,
    ) -> None:
        self._places = places
        self._occupied = occupied
        self._protected = protected
        self._relay_pending = relay_pending
        self._transfer_targets = transfer_targets

    async def read(self, as_of: datetime.datetime) -> OccupancySnapshot:
        # shortcut: live reads are not atomic; use one database snapshot if required.
        equipment = await self._places(as_of)
        occupied = await self._occupied(as_of)
        unavailable = await self._protected(as_of) | await self._relay_pending()
        if self._transfer_targets is not None:
            unavailable |= await self._transfer_targets()

        counts = {kind: Counts() for kind in EquipmentType}
        places = []
        for item in equipment:
            by_type = counts[item.equipment_type]
            if item.id in occupied:
                status = PlaceStatus.OCCUPIED
                by_type.occupied += 1
            elif not item.operational or item.id in unavailable:
                status = PlaceStatus.UNAVAILABLE
                by_type.unavailable += 1
            else:
                status = PlaceStatus.FREE
                by_type.free += 1
            places.append(
                Place(item.name, item.zone, item.equipment_type, status, occupied.get(item.id))
            )
        return OccupancySnapshot(as_of, counts, places)
