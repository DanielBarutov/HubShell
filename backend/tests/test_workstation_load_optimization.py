from __future__ import annotations

import dataclasses
import datetime
import uuid
from collections.abc import Collection, Mapping
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.billing.domain import MeterStatus, SessionMeter
from gameclub_backend.modules.billing.infrastructure.memory import InMemoryMeterRepository
from gameclub_backend.modules.catalog.domain import BillingMode, Tariff, TariffAudience
from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.direct_payments.domain import (
    DirectPaymentStatus,
    GuestSessionPayment,
)
from gameclub_backend.modules.direct_payments.infrastructure.memory import (
    InMemoryGuestSessionPaymentRepository,
)
from gameclub_backend.modules.entitlements.domain import Entitlement, EntitlementStatus
from gameclub_backend.modules.entitlements.infrastructure.memory import (
    InMemoryEntitlementRepository,
)
from gameclub_backend.modules.payment_methods.domain import PaymentPart
from gameclub_backend.modules.reservations.application.service import ReservationService
from gameclub_backend.modules.reservations.infrastructure.memory import (
    InMemoryReservationRepository,
)
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.domain import Session, SessionStatus
from gameclub_backend.modules.sessions.infrastructure.memory import (
    InMemorySessionRepository,
)
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import (
    Workstation,
    WorkstationGroup,
    WorkstationSessionMode,
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.infrastructure.groups_memory import (
    InMemoryWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.modules.workstations.presentation.http import create_router
from gameclub_backend.presentation.http.auth import get_current_principal


class MutableClock:
    def __init__(self, current: datetime.datetime) -> None:
        self.current = current

    def now(self) -> datetime.datetime:
        return self.current


class RecordingSnapshotCache:
    def __init__(self) -> None:
        self.value: list[Workstation] | None = None
        self.get_calls = 0
        self.set_calls = 0
        self.invalidate_calls = 0
        self.ttl_seconds: int | None = None

    async def get(self) -> list[Workstation] | None:
        self.get_calls += 1
        return self.value

    async def set(self, workstations: list[Workstation], ttl_seconds: int) -> None:
        self.set_calls += 1
        self.ttl_seconds = ttl_seconds
        self.value = workstations

    async def invalidate(self) -> None:
        self.invalidate_calls += 1
        self.value = None


class CountingWorkstationRepository(InMemoryWorkstationRepository):
    def __init__(self) -> None:
        super().__init__()
        self.get_calls = 0
        self.list_calls = 0
        self.get_by_device_id_calls = 0
        self.record_heartbeat_calls = 0
        self.save_calls = 0

    def reset(self) -> None:
        self.get_calls = 0
        self.list_calls = 0
        self.get_by_device_id_calls = 0
        self.record_heartbeat_calls = 0
        self.save_calls = 0

    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        self.get_calls += 1
        return await super().get(workstation_id)

    async def list(self) -> list[Workstation]:
        self.list_calls += 1
        return await super().list()

    async def get_by_device_id(self, device_id: str) -> Workstation | None:
        self.get_by_device_id_calls += 1
        return await super().get_by_device_id(device_id)

    async def record_heartbeat(
        self,
        device_id: str,
        now: datetime.datetime,
        client_version: str | None,
        capabilities: tuple[str, ...],
        *,
        installation_id: str | None = None,
        windows_restrictions_report: Any = None,
    ) -> Workstation | None:
        self.record_heartbeat_calls += 1
        return await super().record_heartbeat(
            device_id,
            now,
            client_version,
            capabilities,
            installation_id=installation_id,
            windows_restrictions_report=windows_restrictions_report,
        )

    async def save(self, workstation: Workstation) -> Workstation:
        self.save_calls += 1
        return await super().save(workstation)


class CountingGroupRepository(InMemoryWorkstationGroupRepository):
    def __init__(self) -> None:
        super().__init__()
        self.get_calls = 0
        self.list_calls = 0

    def reset(self) -> None:
        self.get_calls = 0
        self.list_calls = 0

    async def get(self, group_id: str) -> WorkstationGroup | None:
        self.get_calls += 1
        return await super().get(group_id)

    async def list(self) -> list[WorkstationGroup]:
        self.list_calls += 1
        return await super().list()


class CountingClientLookup:
    def __init__(self, repository: InMemoryClientRepository) -> None:
        self._repository = repository
        self.get_calls = 0
        self.get_many_calls = 0
        self.get_many_ids: set[uuid.UUID] = set()

    def reset(self) -> None:
        self.get_calls = 0
        self.get_many_calls = 0
        self.get_many_ids = set()

    async def get(self, client_id: uuid.UUID) -> Client | None:
        self.get_calls += 1
        return await self._repository.get(client_id)

    async def get_many(self, client_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Client]:
        self.get_many_calls += 1
        self.get_many_ids = set(client_ids)
        return await self._repository.get_many(client_ids)


class CountingEntitlementLookup:
    def __init__(self, repository: InMemoryEntitlementRepository) -> None:
        self._repository = repository
        self.get_calls = 0
        self.get_active_calls = 0
        self.list_for_client_calls = 0
        self.list_for_clients_calls = 0
        self.list_for_clients_ids: set[uuid.UUID] = set()

    def reset(self) -> None:
        self.get_calls = 0
        self.get_active_calls = 0
        self.list_for_client_calls = 0
        self.list_for_clients_calls = 0
        self.list_for_clients_ids = set()

    async def get(self, entitlement_id: uuid.UUID) -> Entitlement | None:
        self.get_calls += 1
        return await self._repository.get(entitlement_id)

    async def get_active_for_client(self, client_id: uuid.UUID) -> Entitlement | None:
        self.get_active_calls += 1
        return await self._repository.get_active_for_client(client_id)

    async def list_for_client(self, client_id: uuid.UUID) -> list[Entitlement]:
        self.list_for_client_calls += 1
        return await self._repository.list_for_client(client_id)

    async def list_for_clients(
        self, client_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[Entitlement]]:
        self.list_for_clients_calls += 1
        self.list_for_clients_ids = set(client_ids)
        return await self._repository.list_for_clients(client_ids)


class CountingMeterLookup:
    def __init__(self, repository: InMemoryMeterRepository) -> None:
        self._repository = repository
        self.get_calls = 0
        self.get_many_calls = 0
        self.get_many_ids: set[uuid.UUID] = set()

    def reset(self) -> None:
        self.get_calls = 0
        self.get_many_calls = 0
        self.get_many_ids = set()

    async def get(self, session_id: uuid.UUID) -> SessionMeter | None:
        self.get_calls += 1
        return await self._repository.get(session_id)

    async def get_many(self, session_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, SessionMeter]:
        self.get_many_calls += 1
        self.get_many_ids = set(session_ids)
        return await self._repository.get_many(session_ids)


class CountingGuestPaymentLookup:
    def __init__(self, repository: InMemoryGuestSessionPaymentRepository) -> None:
        self._repository = repository
        self.get_calls = 0
        self.get_many_calls = 0
        self.get_many_ids: set[uuid.UUID] = set()
        self.list_for_session_calls = 0
        self.list_for_sessions_calls = 0
        self.list_for_sessions_ids: set[uuid.UUID] = set()

    def reset(self) -> None:
        self.get_calls = 0
        self.get_many_calls = 0
        self.get_many_ids = set()
        self.list_for_session_calls = 0
        self.list_for_sessions_calls = 0
        self.list_for_sessions_ids = set()

    async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
        self.get_calls += 1
        return await self._repository.get(payment_id)

    async def get_many(
        self, payment_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, GuestSessionPayment]:
        self.get_many_calls += 1
        self.get_many_ids = set(payment_ids)
        return await self._repository.get_many(payment_ids)

    async def list_for_session(self, session_id: uuid.UUID) -> list[GuestSessionPayment]:
        self.list_for_session_calls += 1
        return await self._repository.list_for_session(session_id)

    async def list_for_sessions(
        self, session_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[GuestSessionPayment]]:
        self.list_for_sessions_calls += 1
        self.list_for_sessions_ids = set(session_ids)
        return await self._repository.list_for_sessions(session_ids)


class CountingTariffLookup:
    def __init__(
        self,
        tariffs_by_id: Mapping[uuid.UUID, Tariff],
        per_minute_by_group: Mapping[str, Tariff],
    ) -> None:
        self._tariffs_by_id = dict(tariffs_by_id)
        self._per_minute_by_group = dict(per_minute_by_group)
        self.get_tariff_calls = 0
        self.requested_tariff_ids: list[uuid.UUID] = []
        self.find_per_minute_calls = 0
        self.find_per_minute_args: list[tuple[str | None, datetime.datetime]] = []

    def reset(self) -> None:
        self.get_tariff_calls = 0
        self.requested_tariff_ids = []
        self.find_per_minute_calls = 0
        self.find_per_minute_args = []

    async def get_tariff(self, tariff_id: uuid.UUID) -> Tariff | None:
        self.get_tariff_calls += 1
        self.requested_tariff_ids.append(tariff_id)
        return self._tariffs_by_id.get(tariff_id)

    async def find_per_minute_tariff(
        self, group_id: str | None, moment: datetime.datetime
    ) -> Tariff | None:
        self.find_per_minute_calls += 1
        self.find_per_minute_args.append((group_id, moment))
        return self._per_minute_by_group.get(group_id or "main")


async def test_list_reuses_cache_and_loads_groups_once_for_all_workstations() -> None:
    """
    Проверяет, что список мест обслуживается кэшем, а конфигурация групп загружается
    один раз на заполнение кэша и применяется к местам разных зон.
    """
    repository = CountingWorkstationRepository()
    groups = CountingGroupRepository()
    cache = RecordingSnapshotCache()
    await groups.save(
        WorkstationGroup(id="main", name="Main", theme="neon", accent_color="#00ff00")
    )
    await groups.set_maintenance_lift("main", True)
    await groups.save(
        WorkstationGroup(id="vip", name="VIP zone", theme="vip", accent_color="#ff0000")
    )
    service = WorkstationService(
        repository,
        groups=groups,
        cache=cache,
    )
    first = await service.register("load-group-device-1", "PC-01", group_id="main")
    second = await service.register("load-group-device-2", "PC-02", group_id="main")
    third = await service.register("load-group-device-3", "PC-03", group_id="vip")
    repository.reset()
    groups.reset()
    cache.get_calls = 0
    cache.set_calls = 0
    cache.invalidate_calls = 0

    listed = await service.list()
    cached = await service.list()

    assert repository.list_calls == 1
    assert groups.list_calls == 1
    assert groups.get_calls == 0
    assert cache.get_calls == 2
    assert cache.set_calls == 1
    assert cache.ttl_seconds == 4
    by_id = {item.id: item for item in listed}
    assert by_id[first.id].theme == "neon"
    assert by_id[first.id].accent_color == "#00ff00"
    assert by_id[first.id].maintenance_lift_enabled is True
    assert by_id[second.id].theme == "neon"
    assert by_id[third.id].theme == "vip"
    assert by_id[third.id].accent_color == "#ff0000"
    assert by_id[third.id].maintenance_lift_enabled is False
    assert [item.id for item in cached] == [item.id for item in listed]


async def test_cached_list_recomputes_status_from_current_time() -> None:
    """
    Проверяет, что при чтении из кэша статус места пересчитывается по времени:
    online переходит в stale, затем в offline без повторного обращения к журналу.
    """
    start = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)
    clock = MutableClock(start)
    repository = CountingWorkstationRepository()
    cache = RecordingSnapshotCache()
    service = WorkstationService(
        repository,
        clock=clock,
        stale_after_seconds=45,
        offline_after_seconds=120,
        cache=cache,
    )
    workstation = await service.register("status-load-device", "Status PC")
    await service.heartbeat("status-load-device")

    online = await service.list()
    clock.current += datetime.timedelta(seconds=50)
    stale = await service.list()
    clock.current += datetime.timedelta(seconds=70)
    offline = await service.list()

    assert [item.id for item in online] == [workstation.id]
    assert [item.status for item in online] == [WorkstationStatus.ONLINE]
    assert [item.status for item in stale] == [WorkstationStatus.STALE]
    assert [item.status for item in offline] == [WorkstationStatus.OFFLINE]
    assert repository.list_calls == 1
    assert cache.set_calls == 1
    assert cache.get_calls == 3
    assert cache.invalidate_calls == 1


async def test_explicit_workstation_mutation_invalidates_cached_list() -> None:
    """
    Проверяет, что изменение или отключение места сбрасывает кэш списка
    и следующее чтение возвращает актуальные данные из хранилища.
    """
    repository = CountingWorkstationRepository()
    cache = RecordingSnapshotCache()
    service = WorkstationService(repository, cache=cache)
    workstation = await service.register("mutation-load-device", "Original")
    assert cache.invalidate_calls == 1
    await service.list()
    assert repository.list_calls == 1
    assert cache.set_calls == 1

    await service.update(workstation.id, "Renamed", None, None)

    assert cache.invalidate_calls == 2
    reloaded = await service.list()
    assert repository.list_calls == 2
    assert cache.set_calls == 2
    assert reloaded[0].name == "Renamed"

    await service.disable(workstation.id, "Load test")

    assert cache.invalidate_calls == 3
    disabled = await service.list()
    assert repository.list_calls == 3
    assert cache.set_calls == 3
    assert disabled[0].status is WorkstationStatus.DISABLED


async def test_successful_heartbeat_updates_repository_without_invalidating_cache() -> None:
    """
    Проверяет, что успешный heartbeat один раз обновляет журнал, не ищет место
    повторно, не сбрасывает кэш списка и возвращает место с темой и льготой группы.
    """
    start = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)
    clock = MutableClock(start)
    repository = CountingWorkstationRepository()
    groups = CountingGroupRepository()
    cache = RecordingSnapshotCache()
    await groups.save(
        WorkstationGroup(id="main", name="Main", theme="neon", accent_color="#00ff00")
    )
    await groups.set_maintenance_lift("main", True)
    service = WorkstationService(repository, clock=clock, groups=groups, cache=cache)
    workstation = await service.register("heartbeat-load-device", "Heartbeat PC", group_id="main")
    assert cache.invalidate_calls == 1
    repository.reset()

    first = await service.heartbeat("heartbeat-load-device", client_version="1.0.0")
    assert first.status is WorkstationStatus.ONLINE
    assert first.theme == "neon"
    assert first.maintenance_lift_enabled is True
    assert repository.record_heartbeat_calls == 1
    assert repository.get_by_device_id_calls == 0
    assert cache.invalidate_calls == 1
    await service.list()
    assert repository.list_calls == 1
    assert cache.set_calls == 1

    clock.current += datetime.timedelta(seconds=1)
    refreshed = await service.heartbeat(
        "heartbeat-load-device",
        client_version="2.0.0",
        capabilities=["sessions.v1", "sessions.v1"],
    )

    assert refreshed.client_version == "2.0.0"
    assert refreshed.capabilities == ("sessions.v1",)
    assert refreshed.last_seen_at == clock.current
    assert refreshed.accent_color == "#00ff00"
    assert repository.record_heartbeat_calls == 2
    assert repository.get_by_device_id_calls == 0
    assert cache.invalidate_calls == 1
    stored = await repository.get_by_device_id("heartbeat-load-device")
    assert stored is not None
    assert stored.client_version == "2.0.0"
    assert stored.last_seen_at == clock.current
    assert stored.status is WorkstationStatus.ONLINE

    cached = await service.list()

    assert repository.list_calls == 1
    assert cache.get_calls == 2
    assert cache.set_calls == 1
    assert cache.invalidate_calls == 1
    assert [item.id for item in cached] == [workstation.id]


async def test_heartbeat_rejects_disabled_workstation_with_conflict() -> None:
    """
    Проверяет, что heartbeat отключённого места не включается обратно
    и завершается конфликтом с понятной причиной.
    """
    repository = CountingWorkstationRepository()
    service = WorkstationService(repository)
    workstation = await service.register("disabled-heartbeat-device", "Disabled PC")
    await service.disable(workstation.id, "Maintenance")

    with pytest.raises(ApplicationError) as error:
        await service.heartbeat("disabled-heartbeat-device")

    assert error.value.code is ErrorCode.CONFLICT
    assert error.value.message == "Workstation is disabled"


async def test_heartbeat_returns_not_found_for_missing_archived_or_mismatched_device() -> None:
    """
    Проверяет, что heartbeat неизвестного, архивного или привязанного к другой
    установке места возвращает NOT_FOUND.
    """
    start = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)
    clock = MutableClock(start)
    repository = CountingWorkstationRepository()
    service = WorkstationService(repository, clock=clock)

    with pytest.raises(ApplicationError) as missing_error:
        await service.heartbeat("missing-heartbeat-device")
    assert missing_error.value.code is ErrorCode.NOT_FOUND

    archived = await service.register("archived-heartbeat-device", "Archived PC")
    await service.archive(archived.id)
    with pytest.raises(ApplicationError) as archived_error:
        await service.heartbeat("archived-heartbeat-device")
    assert archived_error.value.code is ErrorCode.NOT_FOUND

    await service.register(None, "MAC PC", mac_address="AA:BB:CC:DD:EE:FF")
    await service.enroll_by_mac(["AA:BB:CC:DD:EE:FF"], "install-A")
    matched = await service.heartbeat(
        "mac-aabbccddeeff",
        installation_id="install-A",
    )
    assert matched.status is WorkstationStatus.ONLINE
    with pytest.raises(ApplicationError) as mismatch_error:
        await service.heartbeat(
            "mac-aabbccddeeff",
            installation_id="install-B",
        )
    assert mismatch_error.value.code is ErrorCode.NOT_FOUND


async def test_heartbeat_rejects_xbox_workstation_with_conflict() -> None:
    """
    Проверяет, что heartbeat не может обновить Xbox-место и сообщает конфликт
    «Xbox has no PC heartbeat».
    """
    xbox = Workstation(
        id=uuid.uuid4(),
        device_id=None,
        name="Xbox",
        equipment_type=EquipmentType.XBOX,
        session_mode=WorkstationSessionMode.SERVER_OWNED,
        status=WorkstationStatus.ONLINE,
    )

    class XboxRepository:
        async def record_heartbeat(self, *args: Any, **kwargs: Any) -> Workstation:
            return xbox

    service = WorkstationService(XboxRepository())  # type: ignore[arg-type]

    with pytest.raises(ApplicationError) as error:
        await service.heartbeat("xbox-device")

    assert error.value.code is ErrorCode.CONFLICT
    assert error.value.message == "Xbox has no PC heartbeat"


async def _snapshot_world() -> SimpleNamespace:
    base_time = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)
    clock = MutableClock(base_time)
    workstation_repository = CountingWorkstationRepository()
    workstation_service = WorkstationService(workstation_repository)
    workstations = [
        await workstation_service.register(
            f"snapshot-load-device-{index}", f"Snapshot PC {index}", group_id="main"
        )
        for index in (1, 2, 3)
    ]
    workstation_repository.reset()

    client_repository = InMemoryClientRepository()
    first_client = Client(
        id=uuid.uuid4(),
        nickname="SnapshotFoxOne",
        phone=None,
        discount_category=None,
        balance_cents=5000,
        balance_bonus=0,
        created_at=base_time,
        updated_at=base_time,
    )
    second_client = Client(
        id=uuid.uuid4(),
        nickname="SnapshotFoxTwo",
        phone=None,
        discount_category=None,
        balance_cents=3000,
        balance_bonus=0,
        created_at=base_time,
        updated_at=base_time,
    )
    await client_repository.save(first_client)
    await client_repository.save(second_client)

    client_tariff = Tariff(
        id=uuid.uuid4(),
        name="Client block",
        group_id="main",
        duration_minutes=60,
        price_cents=30000,
        valid_from=base_time - datetime.timedelta(days=1),
        valid_to=None,
        active=True,
        tariff_key="snapshot-client-block",
        billing_mode=BillingMode.BLOCK,
        audience=TariffAudience.REGISTERED,
    )
    guest_tariff = Tariff(
        id=uuid.uuid4(),
        name="Guest block",
        group_id="main",
        duration_minutes=30,
        price_cents=10000,
        valid_from=base_time - datetime.timedelta(days=1),
        valid_to=None,
        active=True,
        tariff_key="snapshot-guest-block",
        billing_mode=BillingMode.BLOCK,
        audience=TariffAudience.GUEST,
    )
    per_minute_tariff = Tariff(
        id=uuid.uuid4(),
        name="Main per minute",
        group_id="main",
        duration_minutes=1,
        price_cents=100,
        valid_from=base_time - datetime.timedelta(days=1),
        valid_to=None,
        active=True,
        tariff_key="snapshot-main-minute",
        billing_mode=BillingMode.PER_MINUTE,
        price_per_minute_cents=100,
        audience=TariffAudience.REGISTERED,
    )

    entitlement_repository = InMemoryEntitlementRepository()
    await entitlement_repository.create(
        Entitlement(
            id=uuid.uuid4(),
            client_id=first_client.id,
            tariff_id=client_tariff.id,
            zone_id="main",
            duration_minutes=60,
            remaining_minutes=45,
            price_cents=10000,
            queue_position=1,
            status=EntitlementStatus.ACTIVE,
            idempotency_key="snapshot-entitlement-1",
            purchased_at=base_time,
        )
    )

    guest_session_id = uuid.uuid4()
    primary_payment = GuestSessionPayment(
        id=uuid.uuid4(),
        workstation_id=workstations[2].id,
        tariff_id=guest_tariff.id,
        tariff_quantity=1,
        guest_id=None,
        guest_name="Гость",
        total_price_cents=10000,
        payment_parts=(PaymentPart("transfer", 10000),),
        cash_shift_id=None,
        status=DirectPaymentStatus.CONFIRMED,
        idempotency_key="snapshot-guest-primary",
        created_at=base_time,
        session_id=None,
    )
    additional_payment = GuestSessionPayment(
        id=uuid.uuid4(),
        workstation_id=workstations[2].id,
        tariff_id=guest_tariff.id,
        tariff_quantity=1,
        guest_id=None,
        guest_name="Гость",
        total_price_cents=10000,
        payment_parts=(PaymentPart("transfer", 10000),),
        cash_shift_id=None,
        status=DirectPaymentStatus.CONFIRMED,
        idempotency_key="snapshot-guest-additional",
        created_at=base_time + datetime.timedelta(seconds=1),
        session_id=guest_session_id,
    )
    payment_repository = InMemoryGuestSessionPaymentRepository()
    await payment_repository.save(primary_payment)
    await payment_repository.save(additional_payment)

    first_session = Session(
        id=uuid.uuid4(),
        workstation_id=workstations[0].id,
        client_id=first_client.id,
        guest_name=None,
        status=SessionStatus.ACTIVE,
        started_at=base_time,
        ended_at=None,
        source="operator",
        created_by="operator",
        created_at=base_time,
        tariff_id=client_tariff.id,
        tariff_quantity=1,
    )
    second_session = Session(
        id=uuid.uuid4(),
        workstation_id=workstations[1].id,
        client_id=second_client.id,
        guest_name=None,
        status=SessionStatus.ACTIVE,
        started_at=base_time,
        ended_at=None,
        source="operator",
        created_by="operator",
        created_at=base_time,
        tariff_id=client_tariff.id,
        tariff_quantity=1,
    )
    guest_session = Session(
        id=guest_session_id,
        workstation_id=workstations[2].id,
        client_id=None,
        guest_name="Гость",
        status=SessionStatus.ACTIVE,
        started_at=base_time,
        ended_at=None,
        source="guest_local_ledger",
        created_by="operator",
        created_at=base_time,
        tariff_id=guest_tariff.id,
        tariff_quantity=1,
        guest_payment_id=primary_payment.id,
    )
    session_repository = InMemorySessionRepository()
    for session in (first_session, second_session, guest_session):
        await session_repository.save(session)

    meter_repository = InMemoryMeterRepository()
    await meter_repository.ensure(
        SessionMeter(
            session_id=first_session.id,
            client_id=first_client.id,
            tariff_id=client_tariff.id,
            billed_minutes=5,
            billed_cents=500,
            status=MeterStatus.RUNNING,
            last_operation_id=None,
            created_at=base_time,
            updated_at=base_time,
        )
    )

    clients = CountingClientLookup(client_repository)
    entitlements = CountingEntitlementLookup(entitlement_repository)
    meters = CountingMeterLookup(meter_repository)
    guest_payments = CountingGuestPaymentLookup(payment_repository)
    tariffs = CountingTariffLookup(
        {client_tariff.id: client_tariff, guest_tariff.id: guest_tariff},
        {"main": per_minute_tariff},
    )
    session_service = SessionService(
        session_repository,
        workstations=workstation_repository,
        clients=clients,
        clock=clock,
        entitlements=entitlements,
        meters=meters,
        guest_payments=guest_payments,
        tariffs=tariffs,
    )
    return SimpleNamespace(
        base_time=base_time,
        workstations=workstations,
        workstation_repository=workstation_repository,
        first_client=first_client,
        second_client=second_client,
        first_session=first_session,
        second_session=second_session,
        guest_session=guest_session,
        primary_payment=primary_payment,
        client_tariff=client_tariff,
        guest_tariff=guest_tariff,
        clients=clients,
        entitlements=entitlements,
        meters=meters,
        guest_payments=guest_payments,
        tariffs=tariffs,
        session_service=session_service,
    )


def _reset_snapshot_counters(world: SimpleNamespace) -> None:
    world.workstation_repository.reset()
    world.clients.reset()
    world.entitlements.reset()
    world.meters.reset()
    world.guest_payments.reset()
    world.tariffs.reset()


async def test_batch_workstation_snapshots_match_single_snapshots_and_batch_lookups() -> None:
    """
    Проверяет, что пакетные снимки активных сессий совпадают с одиночными снимками
    для клиентских и гостевой сессий, а обращения к зависимостям объединены в пакеты
    и не выполняются повторно на каждую сессию.
    """
    world = await _snapshot_world()
    sessions = (world.first_session, world.second_session, world.guest_session)

    singles = {
        session.id: await world.session_service.snapshot(session.id, now=world.base_time)
        for session in sessions
    }
    _reset_snapshot_counters(world)
    batch = await world.session_service.snapshots_for_workstations(
        {workstation.id: workstation for workstation in world.workstations},
        now=world.base_time,
    )

    assert set(batch) == {workstation.id for workstation in world.workstations}
    for session in sessions:
        assert batch[session.workstation_id] == singles[session.id]

    assert world.workstation_repository.get_calls == 0
    assert world.clients.get_calls == 0
    assert world.clients.get_many_calls == 1
    assert world.clients.get_many_ids == {world.first_client.id, world.second_client.id}
    assert world.entitlements.get_calls == 0
    assert world.entitlements.get_active_calls == 0
    assert world.entitlements.list_for_client_calls == 0
    assert world.entitlements.list_for_clients_calls == 1
    assert world.entitlements.list_for_clients_ids == {
        world.first_client.id,
        world.second_client.id,
    }
    assert world.meters.get_calls == 0
    assert world.meters.get_many_calls == 1
    assert world.meters.get_many_ids == {session.id for session in sessions}
    assert world.guest_payments.get_calls == 0
    assert world.guest_payments.list_for_session_calls == 0
    assert world.guest_payments.get_many_calls == 1
    assert world.guest_payments.get_many_ids == {world.primary_payment.id}
    assert world.guest_payments.list_for_sessions_calls == 1
    assert world.guest_payments.list_for_sessions_ids == {world.guest_session.id}
    assert world.tariffs.get_tariff_calls == 2
    assert set(world.tariffs.requested_tariff_ids) == {
        world.client_tariff.id,
        world.guest_tariff.id,
    }
    assert world.tariffs.find_per_minute_calls == 1
    assert world.tariffs.find_per_minute_args == [("main", world.base_time)]


async def test_workstations_http_list_uses_batch_session_snapshots() -> None:
    """
    Проверяет, что HTTP-список мест запрашивает снимки сессий одним пакетным
    вызовом для всех мест и не строит снимки по одной сессии.
    """
    repository = InMemoryWorkstationRepository()
    service = WorkstationService(repository)
    first = await service.register("http-load-device-1", "HTTP PC 1")
    second = await service.register("http-load-device-2", "HTTP PC 2")

    class RecordingSessionService:
        def __init__(self) -> None:
            self.batch_calls: list[dict[uuid.UUID, Workstation]] = []
            self.single_calls = 0

        async def snapshots_for_workstations(
            self, workstations_by_id: Mapping[uuid.UUID, Workstation], now: Any = None
        ) -> dict[uuid.UUID, Any]:
            del now
            self.batch_calls.append(dict(workstations_by_id))
            return {}

        async def list(self, *args: Any, **kwargs: Any) -> list[Any]:
            raise AssertionError("HTTP-список не должен читать сессии по одной")

        async def snapshot(self, *args: Any, **kwargs: Any) -> Any:
            self.single_calls += 1
            raise AssertionError("HTTP-список не должен строить снимки по одной сессии")

    session_service = RecordingSessionService()
    app = FastAPI()
    app.include_router(create_router(service, session_service=session_service))
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject_id="operator",
        subject_type=SubjectType.OPERATOR,
        roles=frozenset(),
        permissions=frozenset({"workstations.manage"}),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/workstations")

    assert response.status_code == 200
    response_ids = {item["id"] for item in response.json()}
    assert response_ids == {str(first.id), str(second.id)}
    assert session_service.single_calls == 0
    assert len(session_service.batch_calls) == 1
    assert set(session_service.batch_calls[0]) == {first.id, second.id}
    assert session_service.batch_calls[0][first.id].id == first.id


async def test_check_entry_reuses_provided_workstation_without_lookup() -> None:
    """
    Проверяет, что проверка входа использует переданное место без повторного
    обращения к хранилищу, а без переданного места по-прежнему загружает его сама.
    """
    now = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)
    repository = CountingWorkstationRepository()
    service = WorkstationService(repository)
    workstation = await service.register("entry-load-device", "Entry PC", group_id="main")
    repository.reset()
    reservations = ReservationService(
        InMemoryReservationRepository(),
        workstations=repository,
        clients=InMemoryClientRepository(),
    )

    provided = await reservations.check_entry(workstation.id, now=now, workstation=workstation)
    disabled_copy = dataclasses.replace(workstation, status=WorkstationStatus.DISABLED)
    provided_disabled = await reservations.check_entry(
        workstation.id, now=now, workstation=disabled_copy
    )

    assert provided.allowed is True
    assert provided.reason == "allowed"
    assert provided_disabled.allowed is False
    assert provided_disabled.reason == "workstation_disabled"
    assert repository.get_calls == 0

    looked_up = await reservations.check_entry(workstation.id, now=now)

    assert looked_up.allowed is True
    assert looked_up.reason == "allowed"
    assert repository.get_calls == 1
