from __future__ import annotations

from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import Workstation
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)


class FakeWorkstationSnapshotCache:
    def __init__(self) -> None:
        self.value: list[Workstation] | None = None
        self.get_calls = 0
        self.set_calls = 0
        self.invalidate_calls = 0
        self.ttl_seconds: int | None = None

    async def get(self):
        self.get_calls += 1
        return self.value

    async def set(self, workstations, ttl_seconds: int) -> None:
        self.set_calls += 1
        self.ttl_seconds = ttl_seconds
        self.value = workstations

    async def invalidate(self) -> None:
        self.invalidate_calls += 1
        self.value = None


async def test_workstation_list_uses_cache_for_four_seconds() -> None:
    """Проверяет, что список мест использует короткий кэш для свежести статусов."""
    cache = FakeWorkstationSnapshotCache()
    service = WorkstationService(
        InMemoryWorkstationRepository(),
        cache=cache,
    )
    workstation = await service.register("device-01", "PC-01")

    first = await service.list()
    second = await service.list()

    assert [item.id for item in first] == [workstation.id]
    assert [item.id for item in second] == [workstation.id]
    assert cache.get_calls == 2
    assert cache.set_calls == 1
    assert cache.ttl_seconds == 4
    assert cache.invalidate_calls == 1


async def test_workstation_heartbeat_does_not_invalidate_list_cache() -> None:
    """Проверяет, что телеметрия устройства не сбрасывает кэш карты мест."""
    cache = FakeWorkstationSnapshotCache()
    service = WorkstationService(
        InMemoryWorkstationRepository(),
        cache=cache,
    )
    await service.register("device-01", "PC-01")
    await service.list()

    await service.heartbeat("device-01")
    await service.list()

    assert cache.invalidate_calls == 1
    assert cache.set_calls == 1
