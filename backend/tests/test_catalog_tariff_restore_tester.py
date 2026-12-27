import asyncio
import datetime
import os
import uuid
from pathlib import Path

import httpx
import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.billing.application.service import BillingService
from gameclub_backend.modules.billing.domain import MeterStatus, SessionMeter
from gameclub_backend.modules.billing.infrastructure.memory import (
    InMemoryChargeRepository,
    InMemoryMeterRepository,
)
from gameclub_backend.modules.catalog.application.service import CatalogService
from gameclub_backend.modules.catalog.domain import TariffLifecycle
from gameclub_backend.modules.catalog.infrastructure.memory import InMemoryCatalogRepository
from gameclub_backend.modules.catalog.infrastructure.postgres import PostgresCatalogRepository
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.infrastructure.memory import InMemorySessionRepository
from gameclub_backend.modules.workstations.application.groups import WorkstationGroupService
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.groups_memory import (
    InMemoryWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)

MOMENT = datetime.datetime(2026, 8, 27, 12, tzinfo=datetime.UTC)


class _FixedClock:
    def __init__(self, current: datetime.datetime) -> None:
        self.current = current

    def now(self) -> datetime.datetime:
        return self.current


class _SynchronizedArchiveReadRepository(InMemoryCatalogRepository):
    """Задерживает оба чтения архивного тарифа, чтобы проверить атомарную запись."""

    def __init__(self) -> None:
        super().__init__()
        self._archived_readers = 0
        self._both_read = asyncio.Event()

    async def get_tariff(self, tariff_id: uuid.UUID):
        tariff = await super().get_tariff(tariff_id)
        if tariff is not None and tariff.lifecycle is TariffLifecycle.ARCHIVED:
            self._archived_readers += 1
            if self._archived_readers == 2:
                self._both_read.set()
            await self._both_read.wait()
        return tariff


async def _build_zone_billing_with_session(
    clock: _FixedClock,
    *,
    initial_rate: int,
    slug: str,
    discount_category: str | None = None,
    meter_repository: InMemoryMeterRepository | None = None,
):
    groups = InMemoryWorkstationGroupRepository()
    catalog = CatalogService(InMemoryCatalogRepository(), zones=groups, clock=clock)
    group_service = WorkstationGroupService(
        groups,
        clock=clock,
        zone_rate_synchronizer=catalog,
    )
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=initial_rate)
    initial_tariff = next(
        item for item in await catalog.list_tariffs() if item.tariff_key == "zone:vip:per_minute"
    )
    workstation_repository = InMemoryWorkstationRepository()
    workstation = await WorkstationService(workstation_repository).register(
        f"{slug}-device",
        f"{slug} PC",
        group_id="vip",
    )
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    client = await clients.create(
        f"ZoneFox{slug.title()}",
        discount_category=discount_category,
    )
    await clients.top_up(
        client.id,
        amount_cents=10_000,
        bonus_amount=0,
        reason="Zone rate billing test",
        actor_id="operator",
        idempotency_key=f"{slug}-deposit",
    )
    session_repository = InMemorySessionRepository()
    sessions = SessionService(
        session_repository,
        workstations=workstation_repository,
        clients=client_repository,
        clock=clock,
        tariffs=catalog,
    )
    session = await sessions.start(
        workstation.id,
        created_by="operator",
        client_id=client.id,
        tariff_id=initial_tariff.id,
        idempotency_key=f"{slug}-session",
    )
    billing = BillingService(
        InMemoryChargeRepository(),
        sessions=session_repository,
        workstations=workstation_repository,
        clients=clients,
        catalog=catalog,
        clock=clock,
        meter_repository=meter_repository or InMemoryMeterRepository(),
    )
    return catalog, group_service, session, sessions, billing, clients, client


@pytest.mark.unit
async def test_restore_archived_tariff_returns_hidden_draft_with_same_version() -> None:
    """
    Проверяет, что восстановление архивного тарифа переводит его в неактивный черновик
    с прежней версией, и что продажи и снимок каталога видят тариф только после повторной
    публикации.
    """
    service = CatalogService(InMemoryCatalogRepository())
    tariff = await service.create_tariff(
        name="Restorable hour",
        group_id="restore-zone",
        duration_minutes=60,
        price_cents=500,
        valid_from=MOMENT,
        valid_to=None,
    )
    archived = await service.archive_tariff(tariff.id)

    restored = await service.restore_tariff(tariff.id)

    assert restored.lifecycle is TariffLifecycle.DRAFT
    assert restored.active is False
    assert restored.version == archived.version

    with pytest.raises(ApplicationError) as quote_error:
        await service.quote(60, "restore-zone", MOMENT)
    assert quote_error.value.code is ErrorCode.NOT_FOUND
    with pytest.raises(ApplicationError) as quote_for_tariff_error:
        await service.quote_for_tariff(tariff.id, "restore-zone", MOMENT)
    assert quote_for_tariff_error.value.code is ErrorCode.NOT_FOUND
    assert [item.id for item in (await service.snapshot()).tariffs] == []

    published = await service.publish_tariff(tariff.id)

    assert published.lifecycle is TariffLifecycle.PUBLISHED
    assert published.active is True
    assert published.version == archived.version
    quote = await service.quote(60, "restore-zone", MOMENT)
    assert quote.tariff_id == tariff.id
    assert quote.price_cents == 500
    assert [item.id for item in (await service.snapshot()).tariffs] == [tariff.id]


@pytest.mark.unit
@pytest.mark.parametrize("lifecycle", [TariffLifecycle.DRAFT, TariffLifecycle.PUBLISHED])
async def test_restore_rejects_non_archived_tariff(lifecycle: TariffLifecycle) -> None:
    """
    Проверяет, что восстановление черновика или опубликованного тарифа
    отклоняется конфликтом без изменения состояния.
    """
    service = CatalogService(InMemoryCatalogRepository())
    tariff = await service.create_tariff(
        name="Not archived",
        group_id="restore-zone",
        duration_minutes=60,
        price_cents=500,
        valid_from=MOMENT,
        valid_to=None,
        lifecycle=lifecycle,
    )

    with pytest.raises(ApplicationError) as error:
        await service.restore_tariff(tariff.id)

    assert error.value.code is ErrorCode.CONFLICT
    stored = await service.get_tariff(tariff.id)
    assert stored is not None
    assert stored.lifecycle is lifecycle


@pytest.mark.unit
async def test_restore_rejects_already_restored_tariff() -> None:
    """
    Проверяет, что повторное восстановление уже восстановленного черновика
    отклоняется конфликтом.
    """
    service = CatalogService(InMemoryCatalogRepository())
    tariff = await service.create_tariff(
        name="Restored once",
        group_id="restore-zone",
        duration_minutes=60,
        price_cents=500,
        valid_from=MOMENT,
        valid_to=None,
    )
    await service.archive_tariff(tariff.id)
    await service.restore_tariff(tariff.id)

    with pytest.raises(ApplicationError) as error:
        await service.restore_tariff(tariff.id)

    assert error.value.code is ErrorCode.CONFLICT


@pytest.mark.unit
async def test_restore_rejects_missing_tariff() -> None:
    """
    Проверяет, что восстановление несуществующего тарифа возвращает ошибку отсутствия.
    """
    service = CatalogService(InMemoryCatalogRepository())

    with pytest.raises(ApplicationError) as error:
        await service.restore_tariff(uuid.uuid4())

    assert error.value.code is ErrorCode.NOT_FOUND


@pytest.mark.api
async def test_http_restore_archived_tariff_returns_draft_and_hides_snapshot(
    api_context,
) -> None:
    """
    Проверяет, что HTTP-восстановление архивного тарифа возвращает черновик с тем же номером
    версии, сбрасывает активность и исключает тариф из снимка каталога до новой публикации.
    """
    client: httpx.AsyncClient = api_context.client
    headers = api_context.headers
    created = await client.post(
        "/api/v1/catalog/tariffs",
        headers=headers,
        json={
            "name": "HTTP restorable hour",
            "group_id": "restore-zone",
            "duration_minutes": 60,
            "price_cents": 500,
            "valid_from": MOMENT.isoformat(),
        },
    )
    assert created.status_code == 201
    tariff = created.json()
    before = await client.get("/api/v1/catalog/snapshot", headers=headers)
    assert tariff["id"] in {item["id"] for item in before.json()["tariffs"]}

    archived = await client.post(
        f"/api/v1/catalog/tariffs/{tariff['id']}/archive",
        headers=headers,
    )
    assert archived.status_code == 200
    assert archived.json()["lifecycle"] == "archived"
    assert archived.json()["active"] is False

    restored = await client.post(
        f"/api/v1/catalog/tariffs/{tariff['id']}/restore",
        headers=headers,
    )

    assert restored.status_code == 200
    body = restored.json()
    assert body["id"] == tariff["id"]
    assert body["lifecycle"] == "draft"
    assert body["active"] is False
    assert body["version"] == archived.json()["version"]
    snapshot = await client.get("/api/v1/catalog/snapshot", headers=headers)
    assert tariff["id"] not in {item["id"] for item in snapshot.json()["tariffs"]}


@pytest.mark.api
async def test_http_restore_non_archived_tariff_returns_conflict(api_context) -> None:
    """
    Проверяет, что HTTP-восстановление опубликованного, чернового или уже восстановленного
    тарифа отклоняется статусом 409.
    """
    client: httpx.AsyncClient = api_context.client
    headers = api_context.headers
    created: list[str] = []
    for name, lifecycle in (("Published tariff", "published"), ("Draft tariff", "draft")):
        response = await client.post(
            "/api/v1/catalog/tariffs",
            headers=headers,
            json={
                "name": name,
                "group_id": "restore-zone",
                "duration_minutes": 60,
                "price_cents": 500,
                "valid_from": MOMENT.isoformat(),
                "lifecycle": lifecycle,
            },
        )
        assert response.status_code == 201
        created.append(response.json()["id"])

    for tariff_id in created:
        response = await client.post(
            f"/api/v1/catalog/tariffs/{tariff_id}/restore",
            headers=headers,
        )
        assert response.status_code == 409

    assert (
        await client.post(
            f"/api/v1/catalog/tariffs/{created[0]}/archive",
            headers=headers,
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/v1/catalog/tariffs/{created[0]}/restore",
            headers=headers,
        )
    ).status_code == 200
    repeated = await client.post(
        f"/api/v1/catalog/tariffs/{created[0]}/restore",
        headers=headers,
    )
    assert repeated.status_code == 409


@pytest.mark.api
async def test_http_restore_missing_tariff_returns_not_found(api_context) -> None:
    """
    Проверяет, что HTTP-восстановление несуществующего тарифа возвращает статус 404.
    """
    response = await api_context.client.post(
        f"/api/v1/catalog/tariffs/{uuid.uuid4()}/restore",
        headers=api_context.headers,
    )

    assert response.status_code == 404


@pytest.mark.api
async def test_http_restore_requires_catalog_manage_permission(api_context) -> None:
    """
    Проверяет, что восстановление архивного тарифа без права catalog.manage
    получает 403 и не меняет сохранённый жизненный цикл тарифа.
    """
    app, client, headers = (
        api_context.application,
        api_context.client,
        api_context.headers,
    )
    created = await client.post(
        "/api/v1/catalog/tariffs",
        headers=headers,
        json={
            "name": "Permission restore hour",
            "group_id": "restore-zone",
            "duration_minutes": 60,
            "price_cents": 500,
            "valid_from": MOMENT.isoformat(),
        },
    )
    assert created.status_code == 201
    tariff_id = created.json()["id"]
    archived = await client.post(
        f"/api/v1/catalog/tariffs/{tariff_id}/archive",
        headers=headers,
    )
    assert archived.status_code == 200

    token, _ = app.state.jwt_service.issue_access_token(
        Principal("operator-no-catalog", SubjectType.OPERATOR, frozenset(), frozenset())
    )
    denied = await client.post(
        f"/api/v1/catalog/tariffs/{tariff_id}/restore",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert denied.status_code == 403
    listed = await client.get("/api/v1/catalog/tariffs", headers=headers)
    stored = next(item for item in listed.json() if item["id"] == tariff_id)
    assert stored["lifecycle"] == "archived"


@pytest.mark.unit
async def test_zone_rate_change_hides_stale_restored_internal_tariff() -> None:
    """
    Проверяет, что после смены ставки зоны 100 -> 200 восстановленный и повторно
    опубликованный старый внутренний тариф со ставкой 100 игнорируется поиском и расчётом,
    синхронизация снова архивирует устаревшую версию, а обычные тарифы не затрагиваются.
    """
    clock = _FixedClock(MOMENT)
    groups = InMemoryWorkstationGroupRepository()
    catalog = CatalogService(
        InMemoryCatalogRepository(),
        zones=groups,
        clock=clock,
    )
    group_service = WorkstationGroupService(
        groups,
        clock=clock,
        zone_rate_synchronizer=catalog,
    )
    await group_service.save(
        "vip",
        "VIP-зона",
        "vip",
        per_minute_price_cents=100,
    )
    old_internal = next(
        item for item in await catalog.list_tariffs() if item.tariff_key == "zone:vip:per_minute"
    )
    assert old_internal.price_per_minute_cents == 100
    ordinary = await catalog.create_tariff(
        name="Обычный час",
        group_id="vip",
        duration_minutes=60,
        price_cents=500,
        valid_from=MOMENT,
        valid_to=None,
    )

    await group_service.save(
        "vip",
        "VIP-зона",
        "vip",
        per_minute_price_cents=200,
    )
    archived_old = await catalog.get_tariff(old_internal.id)
    assert archived_old is not None
    assert archived_old.lifecycle is TariffLifecycle.ARCHIVED
    current = next(
        item
        for item in await catalog.list_tariffs()
        if item.tariff_key == "zone:vip:per_minute" and item.price_per_minute_cents == 200
    )
    assert current.lifecycle is TariffLifecycle.PUBLISHED

    await catalog.restore_tariff(old_internal.id)
    republished_old = await catalog.publish_tariff(old_internal.id)
    assert republished_old.lifecycle is TariffLifecycle.PUBLISHED
    assert republished_old.price_per_minute_cents == 100

    found = await catalog.find_per_minute_tariff("vip", MOMENT)
    assert found is not None
    assert found.id == current.id
    assert found.price_per_minute_cents == 200
    quote = await catalog.quote(1, "vip", MOMENT)
    assert quote.tariff_id == current.id
    assert quote.price_cents == 200
    with pytest.raises(ApplicationError) as stale_quote_error:
        await catalog.quote_for_tariff(old_internal.id, "vip", MOMENT)
    assert stale_quote_error.value.code is ErrorCode.NOT_FOUND
    current_quote = await catalog.quote_for_tariff(current.id, "vip", MOMENT)
    assert current_quote.price_cents == 200
    ordinary_quote = await catalog.quote(60, "vip", MOMENT)
    assert ordinary_quote.tariff_id == ordinary.id
    assert ordinary_quote.price_cents == 500
    stored_ordinary = await catalog.get_tariff(ordinary.id)
    assert stored_ordinary is not None
    assert stored_ordinary.lifecycle is TariffLifecycle.PUBLISHED
    assert stored_ordinary.active is True

    await catalog.sync_per_minute_tariff("vip", "VIP-зона", 200, MOMENT)
    stale_after_sync = await catalog.get_tariff(old_internal.id)
    assert stale_after_sync is not None
    assert stale_after_sync.lifecycle is TariffLifecycle.ARCHIVED
    current_after_sync = await catalog.get_tariff(current.id)
    assert current_after_sync is not None
    assert current_after_sync.lifecycle is TariffLifecycle.PUBLISHED


@pytest.mark.unit
async def test_billing_uses_current_zone_rate_when_session_references_stale_tariff() -> None:
    """
    Проверяет, что активная сессия, привязанная к восстановленному старому внутреннему
    тарифу зоны, при метеринге и завершающем расчёте списывает по актуальной ставке 200,
    а не по устаревшей 100.
    """
    clock = _FixedClock(MOMENT)
    groups = InMemoryWorkstationGroupRepository()
    catalog = CatalogService(InMemoryCatalogRepository(), zones=groups, clock=clock)
    group_service = WorkstationGroupService(
        groups,
        clock=clock,
        zone_rate_synchronizer=catalog,
    )
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=100)
    old_internal = next(
        item for item in await catalog.list_tariffs() if item.tariff_key == "zone:vip:per_minute"
    )
    workstation_repository = InMemoryWorkstationRepository()
    workstation = await WorkstationService(workstation_repository).register(
        "stale-meter-device",
        "Stale meter PC",
        group_id="vip",
    )
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    client = await clients.create("StaleRateFox")
    await clients.top_up(
        client.id,
        amount_cents=10_000,
        bonus_amount=0,
        reason="Stale rate meter test",
        actor_id="operator",
        idempotency_key="stale-rate-meter-deposit",
    )
    session_repository = InMemorySessionRepository()
    sessions = SessionService(
        session_repository,
        workstations=workstation_repository,
        clients=client_repository,
        clock=clock,
        tariffs=catalog,
    )
    session = await sessions.start(
        workstation.id,
        created_by="operator",
        client_id=client.id,
        tariff_id=old_internal.id,
        idempotency_key="stale-rate-meter-session",
    )

    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=200)
    current = next(
        item
        for item in await catalog.list_tariffs()
        if item.tariff_key == "zone:vip:per_minute" and item.price_per_minute_cents == 200
    )
    await catalog.restore_tariff(old_internal.id)
    republished_old = await catalog.publish_tariff(old_internal.id)
    assert republished_old.price_per_minute_cents == 100

    meter_repository = InMemoryMeterRepository()
    billing = BillingService(
        InMemoryChargeRepository(),
        sessions=session_repository,
        workstations=workstation_repository,
        clients=clients,
        catalog=catalog,
        clock=clock,
        meter_repository=meter_repository,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    meter = await billing.meter_session(session.id)

    assert meter is not None
    assert meter.tariff_id == current.id
    assert meter.billed_minutes == 1
    assert meter.billed_cents == 200
    assert (await clients.get(client.id)).balance_cents == 9_800

    clock.current = session.started_at + datetime.timedelta(minutes=2)
    completed = await sessions.stop(session.id)
    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="stale-rate-meter-charge",
    )

    assert charge.tariff_id == current.id
    assert charge.amount_cents == 400
    assert charged_client.balance_cents == 9_600
    assert (await clients.get(client.id)).balance_cents == 9_600


@pytest.mark.unit
async def test_active_metering_rate_decrease_keeps_previous_charges() -> None:
    """
    Проверяет, что после трёх минут по 200 с уже списанными 600 копейками
    снижение ставки зоны до 100 добавляет на четвёртой минуте только 100 копеек,
    не пересчитывая прошлые минуты и не падая на уменьшении billed_cents.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        _sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=200, slug="decrease")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=3)
    first = await billing.meter_session(session.id)
    assert first is not None
    assert first.billed_minutes == 3
    assert first.billed_cents == 600
    assert (await clients.get(client.id)).balance_cents == 9_400

    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=100)
    current = next(
        item
        for item in await catalog.list_tariffs()
        if item.tariff_key == "zone:vip:per_minute"
        and item.price_per_minute_cents == 100
        and item.lifecycle is TariffLifecycle.PUBLISHED
    )
    await catalog.restore_tariff(old_id)
    await catalog.publish_tariff(old_id)
    clock.current = session.started_at + datetime.timedelta(minutes=4)
    meter = await billing.meter_session(session.id)

    assert meter is not None
    assert meter.tariff_id == current.id
    assert meter.billed_minutes == 4
    assert meter.billed_cents == 700
    assert (await clients.get(client.id)).balance_cents == 9_300


@pytest.mark.unit
async def test_active_metering_rate_increase_applies_only_to_new_minutes() -> None:
    """
    Проверяет, что после первой минуты по 100 рост ставки зоны до 200
    добавляет на второй минуте 200 копеек к уже списанным 100, итог 300,
    а итоговая SessionCharge сохраняет сумму 300 без повторного дебета и идемпотентна.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=100, slug="increase")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    first = await billing.meter_session(session.id)
    assert first is not None
    assert first.billed_minutes == 1
    assert first.billed_cents == 100
    assert (await clients.get(client.id)).balance_cents == 9_900

    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=200)
    current = next(
        item
        for item in await catalog.list_tariffs()
        if item.tariff_key == "zone:vip:per_minute"
        and item.price_per_minute_cents == 200
        and item.lifecycle is TariffLifecycle.PUBLISHED
    )
    await catalog.restore_tariff(old_id)
    await catalog.publish_tariff(old_id)
    clock.current = session.started_at + datetime.timedelta(minutes=2)
    meter = await billing.meter_session(session.id)

    assert meter is not None
    assert meter.tariff_id == current.id
    assert meter.billed_minutes == 2
    assert meter.billed_cents == 300
    assert (await clients.get(client.id)).balance_cents == 9_700

    completed = await sessions.stop(session.id)
    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="increase-rate-charge",
    )

    assert charge.amount_cents == 300
    assert charge.amount_before_discount_cents == 300
    assert charge.discount_amount_cents == 0
    assert charge.discount_percent_bps == 0
    assert charge.tariff_id == current.id
    assert charged_client.balance_cents == 9_700
    assert (await clients.get(client.id)).balance_cents == 9_700

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="increase-rate-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 300
    assert repeated.amount_before_discount_cents == 300
    assert repeated.discount_amount_cents == 0
    assert repeated_client.balance_cents == 9_700
    assert (await clients.get(client.id)).balance_cents == 9_700


@pytest.mark.unit
async def test_disabling_zone_rate_stops_active_metering_and_hides_restored_tariff() -> None:
    """
    Проверяет, что после отключения поминутной ставки зоны и повторной публикации
    старого внутреннего тарифа активная meter_session не начисляет новые минуты
    и не списывает баланс, а find_per_minute_tariff и quote_for_tariff считают тариф устаревшим.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        _sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=100, slug="disabled")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 100
    assert (await clients.get(client.id)).balance_cents == 9_900

    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=0)
    await catalog.restore_tariff(old_id)
    republished_old = await catalog.publish_tariff(old_id)
    assert republished_old.price_per_minute_cents == 100

    assert await catalog.find_per_minute_tariff("vip", clock.current) is None
    with pytest.raises(ApplicationError) as quote_error:
        await catalog.quote_for_tariff(old_id, "vip", clock.current)
    assert quote_error.value.code is ErrorCode.NOT_FOUND

    clock.current = session.started_at + datetime.timedelta(minutes=2)
    with pytest.raises(ApplicationError) as meter_error:
        await billing.meter_session(session.id)
    assert meter_error.value.code is ErrorCode.CONFLICT

    unchanged = await billing.get_meter(session.id)
    assert unchanged is not None
    assert unchanged.billed_minutes == 1
    assert unchanged.billed_cents == 100
    assert (await clients.get(client.id)).balance_cents == 9_900


@pytest.mark.unit
async def test_renaming_zone_after_rate_disabled_does_not_move_disable_moment() -> None:
    """
    Проверяет, что переименование зоны без изменения ставки после отключения поминутной
    ставки не сдвигает момент отключения: завершённая сессия сохраняет итог 100 коп.
    без нового дебета, исторические и пост-отключённые запросы видят прежнюю границу,
    а активная сессия после отключения и переименования не начисляет новые минуты.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=100, slug="rename")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_cents == 100
    completed = await sessions.stop(session.id)
    assert completed.ended_at == clock.current

    disabled_at = session.started_at + datetime.timedelta(minutes=2)
    clock.current = disabled_at
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=0)
    renamed_at = session.started_at + datetime.timedelta(minutes=3)
    clock.current = renamed_at
    renamed = await group_service.save(
        "vip",
        "VIP-зона переименована",
        "vip",
        per_minute_price_cents=0,
    )
    assert renamed.per_minute_price_cents == 0
    await catalog.restore_tariff(old_id)
    republished = await catalog.publish_tariff(old_id)
    assert republished.price_per_minute_cents == 100

    after_disable_before_rename = disabled_at + datetime.timedelta(seconds=30)
    assert await catalog.find_per_minute_tariff("vip", after_disable_before_rename) is None
    with pytest.raises(ApplicationError) as disabled_quote_error:
        await catalog.quote_for_tariff(old_id, "vip", after_disable_before_rename)
    assert disabled_quote_error.value.code is ErrorCode.NOT_FOUND
    historical = await catalog.find_per_minute_tariff("vip", completed.ended_at)
    assert historical is not None
    assert historical.id == old_id
    assert historical.price_per_minute_cents == 100

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="rename-disabled-charge",
    )

    assert charge.amount_cents == 100
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 0
    assert charged_client.balance_cents == 9_900
    assert (await clients.get(client.id)).balance_cents == 9_900

    active_session = await sessions.start(
        session.workstation_id,
        created_by="operator",
        client_id=client.id,
        tariff_id=old_id,
        idempotency_key="rename-disabled-active-session",
    )
    clock.current = renamed_at + datetime.timedelta(minutes=1)
    with pytest.raises(ApplicationError) as active_meter_error:
        await billing.meter_session(active_session.id)
    assert active_meter_error.value.code is ErrorCode.CONFLICT
    assert (await clients.get(client.id)).balance_cents == 9_900


@pytest.mark.unit
async def test_completed_after_rate_disabled_settles_meter_and_charges_without_debit() -> None:
    """
    Проверяет, что сессия, остановленная после отключения поминутной ставки зоны,
    завершается без новых начислений: meter переводится в settled с прежними 100 коп.,
    а charge_session создаёт SessionCharge на 100 коп. без 409 и повторного дебета.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=100, slug="disabled-completed")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 100
    assert (await clients.get(client.id)).balance_cents == 9_900

    clock.current = session.started_at + datetime.timedelta(minutes=2)
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=0)
    await catalog.restore_tariff(old_id)
    await catalog.publish_tariff(old_id)
    clock.current = session.started_at + datetime.timedelta(minutes=3)
    completed = await sessions.stop(session.id)
    assert completed.ended_at == clock.current

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-completed-charge",
    )

    assert charge.amount_cents == 100
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 0
    assert charged_client.balance_cents == 9_900
    assert (await clients.get(client.id)).balance_cents == 9_900
    settled = await billing.get_meter(completed.id)
    assert settled.status is MeterStatus.SETTLED
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 100
    assert settled.billed_before_discount_cents == 100
    assert settled.billed_discount_cents == 0

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-completed-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 100
    assert repeated_client.balance_cents == 9_900
    assert (await clients.get(client.id)).balance_cents == 9_900


@pytest.mark.unit
async def test_free_discount_completed_after_rate_disabled_settles_without_debit() -> None:
    """
    Проверяет, что завершённая после отключения ставки сессия со скидкой 100%
    (net 0) всё равно закрывается без 409: meter переводится в settled, SessionCharge
    получает amount_cents=0, amount_before_discount_cents=100, discount_amount_cents=100,
    discount_percent_bps=10000, а баланс не меняется и повторный charge_session идемпотентен.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=100,
        slug="disabled-free",
        discount_category="free",
    )
    old_id = session.tariff_id
    assert old_id is not None
    await catalog.create_discount_rule(
        category="free",
        percent_bps=10_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 0
    assert metered.billed_before_discount_cents == 100
    assert metered.billed_discount_cents == 100
    assert metered.discount_percent_bps == 10_000
    assert metered.discount_category == "free"
    assert (await clients.get(client.id)).balance_cents == 10_000

    clock.current = session.started_at + datetime.timedelta(minutes=2)
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=0)
    await catalog.restore_tariff(old_id)
    await catalog.publish_tariff(old_id)
    clock.current = session.started_at + datetime.timedelta(minutes=3)
    completed = await sessions.stop(session.id)

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-free-charge",
    )

    assert charge.amount_cents == 0
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 100
    assert charge.discount_percent_bps == 10_000
    assert charge.discount_category == "free"
    assert charged_client.balance_cents == 10_000
    assert (await clients.get(client.id)).balance_cents == 10_000
    settled = await billing.get_meter(completed.id)
    assert settled.status is MeterStatus.SETTLED
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 0
    assert settled.billed_before_discount_cents == 100
    assert settled.billed_discount_cents == 100
    assert settled.discount_percent_bps == 10_000
    assert settled.discount_category == "free"

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-free-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 0
    assert repeated.amount_before_discount_cents == 100
    assert repeated.discount_amount_cents == 100
    assert repeated.discount_percent_bps == 10_000
    assert repeated_client.balance_cents == 10_000
    assert (await clients.get(client.id)).balance_cents == 10_000


@pytest.mark.unit
async def test_client_category_change_without_new_minutes_keeps_meter_discount() -> None:
    """
    Проверяет, что после 1 минуты по 100 коп. со скидкой 50% смена категории клиента
    без новых минут не меняет накопленные gross/discount/bps/category у meter
    и итоговый charge_session сохраняет 50/100/50 с bps 5000 и категорией half.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        _group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=100,
        slug="category-change",
        discount_category="half",
    )
    await catalog.create_discount_rule(
        category="half",
        percent_bps=5_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 50
    assert metered.billed_before_discount_cents == 100
    assert metered.billed_discount_cents == 50
    assert metered.discount_percent_bps == 5_000
    assert metered.discount_category == "half"
    assert (await clients.get(client.id)).balance_cents == 9_950

    await clients.update(
        client_id=client.id,
        nickname=client.nickname,
        phone=client.phone,
        discount_category=None,
    )
    assert (await clients.get(client.id)).discount_category is None
    repeated_tick = await billing.meter_session(session.id)
    assert repeated_tick is not None
    assert repeated_tick.billed_minutes == 1
    assert repeated_tick.billed_cents == 50
    assert repeated_tick.billed_before_discount_cents == 100
    assert repeated_tick.billed_discount_cents == 50
    assert repeated_tick.discount_percent_bps == 5_000
    assert repeated_tick.discount_category == "half"
    assert (await clients.get(client.id)).balance_cents == 9_950

    completed = await sessions.stop(session.id)
    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="category-change-charge",
    )

    assert charge.amount_cents == 50
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 50
    assert charge.discount_percent_bps == 5_000
    assert charge.discount_category == "half"
    assert charged_client.balance_cents == 9_950
    assert (await clients.get(client.id)).balance_cents == 9_950

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="category-change-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 50
    assert repeated.amount_before_discount_cents == 100
    assert repeated.discount_amount_cents == 50
    assert repeated.discount_percent_bps == 5_000
    assert repeated.discount_category == "half"
    assert repeated_client.balance_cents == 9_950
    assert (await clients.get(client.id)).balance_cents == 9_950


@pytest.mark.unit
async def test_assigning_discount_category_without_new_minutes_keeps_meter_discount() -> None:
    """
    Проверяет, что назначение клиенту категории скидки 50% после уже начисленной
    минуты без скидки (100/0/100, bps 0, категория None) без новых минут не меняет
    meter и итоговый charge_session сохраняет 100/100/0, bps 0 и category None.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        _group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=100,
        slug="category-assigned",
        discount_category=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 100
    assert metered.billed_before_discount_cents == 100
    assert metered.billed_discount_cents == 0
    assert metered.discount_percent_bps == 0
    assert metered.discount_category is None
    assert (await clients.get(client.id)).balance_cents == 9_900

    await catalog.create_discount_rule(
        category="half",
        percent_bps=5_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    await clients.update(
        client_id=client.id,
        nickname=client.nickname,
        phone=client.phone,
        discount_category="half",
    )
    assert (await clients.get(client.id)).discount_category == "half"

    completed = await sessions.stop(session.id)
    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="category-assigned-charge",
    )

    assert charge.amount_cents == 100
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 0
    assert charge.discount_percent_bps == 0
    assert charge.discount_category is None
    assert charged_client.balance_cents == 9_900
    assert (await clients.get(client.id)).balance_cents == 9_900
    settled = await billing.get_meter(completed.id)
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 100
    assert settled.billed_before_discount_cents == 100
    assert settled.billed_discount_cents == 0
    assert settled.discount_percent_bps == 0
    assert settled.discount_category is None

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="category-assigned-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 100
    assert repeated.amount_before_discount_cents == 100
    assert repeated.discount_amount_cents == 0
    assert repeated.discount_percent_bps == 0
    assert repeated.discount_category is None
    assert repeated_client.balance_cents == 9_900
    assert (await clients.get(client.id)).balance_cents == 9_900


@pytest.mark.unit
async def test_package_with_free_per_minute_charge_keeps_discount_fields() -> None:
    """
    Проверяет, что пакетная сессия с поминутной минутой на 100% скидке
    не обнуляется как package_only: charge_session сохраняет gross 100,
    discount 100, net 0 и bps 10000 без повторного дебета,
    а повторный charge_session идемпотентен.
    """
    clock = _FixedClock(MOMENT)
    meter_repository = InMemoryMeterRepository()
    (
        catalog,
        _group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=100,
        slug="package-free",
        discount_category="free",
        meter_repository=meter_repository,
    )
    old_id = session.tariff_id
    assert old_id is not None
    await catalog.create_discount_rule(
        category="free",
        percent_bps=10_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=2)
    completed = await sessions.stop(session.id)
    await meter_repository.save(
        SessionMeter(
            session_id=session.id,
            client_id=client.id,
            tariff_id=old_id,
            billed_minutes=1,
            billed_cents=0,
            billed_before_discount_cents=100,
            billed_discount_cents=100,
            discount_percent_bps=10_000,
            discount_category="free",
            package_minutes=1,
            status=MeterStatus.RUNNING,
            last_operation_id=None,
            created_at=session.started_at,
            updated_at=completed.ended_at or clock.current,
        )
    )

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="package-free-charge",
    )

    assert charge.amount_cents == 0
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 100
    assert charge.discount_percent_bps == 10_000
    assert charge.discount_category == "free"
    assert charged_client.balance_cents == 10_000
    assert (await clients.get(client.id)).balance_cents == 10_000
    settled = await billing.get_meter(completed.id)
    assert settled.status is MeterStatus.SETTLED
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 0
    assert settled.billed_before_discount_cents == 100
    assert settled.billed_discount_cents == 100
    assert settled.discount_percent_bps == 10_000
    assert settled.discount_category == "free"

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="package-free-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 0
    assert repeated.amount_before_discount_cents == 100
    assert repeated.discount_amount_cents == 100
    assert repeated.discount_percent_bps == 10_000
    assert repeated_client.balance_cents == 10_000
    assert (await clients.get(client.id)).balance_cents == 10_000


@pytest.mark.unit
async def test_half_discount_completed_with_archived_tariff() -> None:
    """
    Проверяет, что при недоступном архивном тарифе и скидке 50% завершённая сессия
    закрывается по данным meter: amount_cents=50, amount_before_discount_cents=100,
    discount_amount_cents=50, discount_percent_bps=5000, без повторного дебета
    и с идемпотентным повторным charge_session.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=100,
        slug="disabled-half",
        discount_category="half",
    )
    old_id = session.tariff_id
    assert old_id is not None
    await catalog.create_discount_rule(
        category="half",
        percent_bps=5_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 50
    assert metered.billed_before_discount_cents == 100
    assert metered.billed_discount_cents == 50
    assert metered.discount_percent_bps == 5_000
    assert metered.discount_category == "half"
    assert (await clients.get(client.id)).balance_cents == 9_950

    clock.current = session.started_at + datetime.timedelta(minutes=2)
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=0)
    archived_old = await catalog.get_tariff(old_id)
    assert archived_old is not None
    assert archived_old.lifecycle is TariffLifecycle.ARCHIVED
    clock.current = session.started_at + datetime.timedelta(minutes=3)
    completed = await sessions.stop(session.id)

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-half-charge",
    )

    assert charge.amount_cents == 50
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 50
    assert charge.discount_percent_bps == 5_000
    assert charge.discount_category == "half"
    assert charged_client.balance_cents == 9_950
    assert (await clients.get(client.id)).balance_cents == 9_950
    settled = await billing.get_meter(completed.id)
    assert settled.status is MeterStatus.SETTLED
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 50
    assert settled.billed_before_discount_cents == 100
    assert settled.billed_discount_cents == 50
    assert settled.discount_percent_bps == 5_000
    assert settled.discount_category == "half"

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-half-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 50
    assert repeated.amount_before_discount_cents == 100
    assert repeated.discount_amount_cents == 50
    assert repeated.discount_percent_bps == 5_000
    assert repeated_client.balance_cents == 9_950
    assert (await clients.get(client.id)).balance_cents == 9_950


@pytest.mark.unit
async def test_completed_session_before_zone_rate_disabled_uses_historical_rate() -> None:
    """
    Проверяет, что завершённая до отключения поминутной ставки зоны сессия
    по-прежнему рассчитывается по исторической ставке 100, даже после повторной
    публикации старого внутреннего тарифа и отключения ставки.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=100, slug="disabled-history")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_cents == 100
    completed = await sessions.stop(session.id)
    assert completed.ended_at is not None

    clock.current = session.started_at + datetime.timedelta(minutes=3)
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=0)
    await catalog.restore_tariff(old_id)
    await catalog.publish_tariff(old_id)

    historical = await catalog.find_per_minute_tariff("vip", completed.ended_at)
    assert historical is not None
    assert historical.id == old_id
    assert historical.price_per_minute_cents == 100
    historical_quote = await catalog.quote_for_tariff(old_id, "vip", completed.ended_at)
    assert historical_quote.price_cents == 100
    assert await catalog.find_per_minute_tariff("vip", clock.current) is None

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="disabled-history-charge",
    )

    assert charge.tariff_id == old_id
    assert charge.amount_cents == 100
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 0
    assert charged_client.balance_cents == 9_900
    assert (await clients.get(client.id)).balance_cents == 9_900


@pytest.mark.unit
async def test_completed_charge_with_discount_keeps_gross_and_net_consistent() -> None:
    """
    Проверяет, что при ставке 101 коп. и скидке 50% метр и итоговая SessionCharge
    сохраняют точные gross 101, discount 50, net 51, без повторного дебета
    при повторном charge_session.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        _group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=101,
        slug="discount",
        discount_category="discounted",
    )
    await catalog.create_discount_rule(
        category="discounted",
        percent_bps=5_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 1
    assert metered.billed_cents == 51
    assert metered.billed_before_discount_cents == 101
    assert metered.billed_discount_cents == 50
    assert (await clients.get(client.id)).balance_cents == 9_949
    completed = await sessions.stop(session.id)

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="discounted-charge",
    )

    assert charge.amount_cents == 51
    assert charge.amount_before_discount_cents == 101
    assert charge.discount_amount_cents == 50
    assert charge.discount_percent_bps == 5_000
    assert charge.amount_before_discount_cents - charge.discount_amount_cents == charge.amount_cents
    assert charge.discount_amount_cents == (
        charge.amount_before_discount_cents * charge.discount_percent_bps // 10_000
    )
    assert charged_client.balance_cents == 9_949
    assert (await clients.get(client.id)).balance_cents == 9_949

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="discounted-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 51
    assert repeated.amount_before_discount_cents == 101
    assert repeated.discount_amount_cents == 50
    assert repeated_client.balance_cents == 9_949
    assert (await clients.get(client.id)).balance_cents == 9_949


@pytest.mark.unit
async def test_legacy_meter_restores_gross_and_discount_on_completed_charge() -> None:
    """
    Проверяет, что legacy-meter с нулевыми gross/discount полями после миграции
    восстанавливает 101/50 из предыдущего расчёта при ставке 101 и скидке 50%,
    а charge_session создаёт SessionCharge 51/101/50 без повторного дебета.
    """
    clock = _FixedClock(MOMENT)
    meter_repository = InMemoryMeterRepository()
    (
        catalog,
        _group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=101,
        slug="legacy-discount",
        discount_category="discounted",
        meter_repository=meter_repository,
    )
    old_id = session.tariff_id
    assert old_id is not None
    await catalog.create_discount_rule(
        category="discounted",
        percent_bps=5_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    completed = await sessions.stop(session.id)
    _, debit_operation = await clients.debit(
        client_id=client.id,
        amount_cents=51,
        reason="Legacy meter pre-migration debit",
        actor_id="operator",
        idempotency_key="legacy-discount-debit",
    )
    assert (await clients.get(client.id)).balance_cents == 9_949
    await meter_repository.save(
        SessionMeter(
            session_id=session.id,
            client_id=client.id,
            tariff_id=old_id,
            billed_minutes=1,
            billed_cents=51,
            billed_before_discount_cents=0,
            billed_discount_cents=0,
            status=MeterStatus.RUNNING,
            last_operation_id=debit_operation.id,
            created_at=session.started_at,
            updated_at=completed.ended_at or clock.current,
        )
    )

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="legacy-discount-charge",
    )

    assert charge.amount_cents == 51
    assert charge.amount_before_discount_cents == 101
    assert charge.discount_amount_cents == 50
    assert charge.discount_percent_bps == 5_000
    assert charged_client.balance_cents == 9_949
    assert (await clients.get(client.id)).balance_cents == 9_949
    settled = await billing.get_meter(completed.id)
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 51
    assert settled.billed_before_discount_cents == 101
    assert settled.billed_discount_cents == 50

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="legacy-discount-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 51
    assert repeated.amount_before_discount_cents == 101
    assert repeated.discount_amount_cents == 50
    assert repeated_client.balance_cents == 9_949
    assert (await clients.get(client.id)).balance_cents == 9_949


@pytest.mark.unit
async def test_legacy_meter_with_free_discount_restores_gross_and_discount() -> None:
    """
    Проверяет, что legacy-meter со 100%-скидкой и нулевыми gross/discount/bps/category
    (billed_minutes=1, billed_cents=0) восстанавливает 100/100/0, bps 10000 и категорию free,
    а charge_session создаёт запись amount_cents=0 без изменения баланса и идемпотентен.
    """
    clock = _FixedClock(MOMENT)
    meter_repository = InMemoryMeterRepository()
    (
        catalog,
        _group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(
        clock,
        initial_rate=100,
        slug="legacy-free",
        discount_category="free",
        meter_repository=meter_repository,
    )
    old_id = session.tariff_id
    assert old_id is not None
    await catalog.create_discount_rule(
        category="free",
        percent_bps=10_000,
        priority=0,
        valid_from=MOMENT,
        valid_to=None,
    )
    clock.current = session.started_at + datetime.timedelta(minutes=1)
    completed = await sessions.stop(session.id)
    await meter_repository.save(
        SessionMeter(
            session_id=session.id,
            client_id=client.id,
            tariff_id=old_id,
            billed_minutes=1,
            billed_cents=0,
            billed_before_discount_cents=0,
            billed_discount_cents=0,
            discount_percent_bps=0,
            discount_category=None,
            status=MeterStatus.RUNNING,
            last_operation_id=None,
            created_at=session.started_at,
            updated_at=completed.ended_at or clock.current,
        )
    )

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="legacy-free-charge",
    )

    assert charge.amount_cents == 0
    assert charge.amount_before_discount_cents == 100
    assert charge.discount_amount_cents == 100
    assert charge.discount_percent_bps == 10_000
    assert charge.discount_category == "free"
    assert charged_client.balance_cents == 10_000
    assert (await clients.get(client.id)).balance_cents == 10_000
    settled = await billing.get_meter(completed.id)
    assert settled.status is MeterStatus.SETTLED
    assert settled.billed_minutes == 1
    assert settled.billed_cents == 0
    assert settled.billed_before_discount_cents == 100
    assert settled.billed_discount_cents == 100
    assert settled.discount_percent_bps == 10_000
    assert settled.discount_category == "free"

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="legacy-free-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 0
    assert repeated.amount_before_discount_cents == 100
    assert repeated.discount_amount_cents == 100
    assert repeated.discount_percent_bps == 10_000
    assert repeated.discount_category == "free"
    assert repeated_client.balance_cents == 10_000
    assert (await clients.get(client.id)).balance_cents == 10_000


@pytest.mark.unit
async def test_completed_session_charge_uses_tariff_at_ended_at_and_is_idempotent() -> None:
    """
    Проверяет, что смена ставки зоны после ended_at и повторная публикация старого
    тарифа 100 не мешают charge_session: итог 200 копеек, повторного дебета нет,
    а повторный charge_session возвращает ту же запись и не меняет баланс.
    """
    clock = _FixedClock(MOMENT)
    (
        catalog,
        group_service,
        session,
        sessions,
        billing,
        clients,
        client,
    ) = await _build_zone_billing_with_session(clock, initial_rate=100, slug="completed")
    old_id = session.tariff_id
    assert old_id is not None
    clock.current = session.started_at + datetime.timedelta(minutes=2)
    metered = await billing.meter_session(session.id)
    assert metered is not None
    assert metered.billed_minutes == 2
    assert metered.billed_cents == 200
    assert (await clients.get(client.id)).balance_cents == 9_800

    completed = await sessions.stop(session.id)
    assert completed.ended_at is not None
    clock.current = session.started_at + datetime.timedelta(minutes=5)
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=200)
    current = next(
        item
        for item in await catalog.list_tariffs()
        if item.tariff_key == "zone:vip:per_minute"
        and item.price_per_minute_cents == 200
        and item.lifecycle is TariffLifecycle.PUBLISHED
    )
    assert current.valid_from > completed.ended_at
    await catalog.restore_tariff(old_id)
    republished_old = await catalog.publish_tariff(old_id)
    assert republished_old.price_per_minute_cents == 100

    charge, charged_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="completed-stale-rate-charge",
    )

    assert charge.amount_cents == 200
    assert charge.tariff_id == old_id
    assert charged_client.balance_cents == 9_800
    assert (await clients.get(client.id)).balance_cents == 9_800

    repeated, repeated_client = await billing.charge_session(
        completed.id,
        charged_by="operator",
        idempotency_key="completed-stale-rate-charge-repeated",
    )

    assert repeated.id == charge.id
    assert repeated.amount_cents == 200
    assert repeated_client.balance_cents == 9_800
    assert (await clients.get(client.id)).balance_cents == 9_800


@pytest.mark.unit
async def test_sync_per_minute_tariff_preserves_restored_draft_and_allows_publish() -> None:
    """
    Проверяет, что переименование зоны без изменения ставки и последующая смена ставки
    не архивируют восстановленный черновик внутреннего тарифа, а обычный publish работает.
    """
    clock = _FixedClock(MOMENT)
    groups = InMemoryWorkstationGroupRepository()
    catalog = CatalogService(InMemoryCatalogRepository(), zones=groups, clock=clock)
    group_service = WorkstationGroupService(
        groups,
        clock=clock,
        zone_rate_synchronizer=catalog,
    )
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=100)
    old_internal = next(
        item for item in await catalog.list_tariffs() if item.tariff_key == "zone:vip:per_minute"
    )
    await group_service.save("vip", "VIP-зона", "vip", per_minute_price_cents=200)
    restored = await catalog.restore_tariff(old_internal.id)
    assert restored.lifecycle is TariffLifecycle.DRAFT

    await group_service.save("vip", "VIP-зона обновлена", "vip", per_minute_price_cents=200)
    after_rename = await catalog.get_tariff(old_internal.id)
    assert after_rename is not None
    assert after_rename.lifecycle is TariffLifecycle.DRAFT

    await group_service.save("vip", "VIP-зона обновлена", "vip", per_minute_price_cents=300)
    after_rate_change = await catalog.get_tariff(old_internal.id)
    assert after_rate_change is not None
    assert after_rate_change.lifecycle is TariffLifecycle.DRAFT

    published = await catalog.publish_tariff(old_internal.id)
    assert published.lifecycle is TariffLifecycle.PUBLISHED
    assert published.active is True
    assert published.price_per_minute_cents == 100


@pytest.mark.unit
@pytest.mark.concurrency
async def test_concurrent_restore_succeeds_once_and_returns_conflict() -> None:
    """
    Проверяет, что два одновременных восстановления одного архивного тарифа
    дают один успешный черновик и один конфликт, а сохранённый тариф остаётся черновиком.
    """
    repository = _SynchronizedArchiveReadRepository()
    service = CatalogService(repository)
    tariff = await service.create_tariff(
        name="Concurrent restore hour",
        group_id="restore-zone",
        duration_minutes=60,
        price_cents=500,
        valid_from=MOMENT,
        valid_to=None,
    )
    await service.archive_tariff(tariff.id)

    results = await asyncio.gather(
        service.restore_tariff(tariff.id),
        service.restore_tariff(tariff.id),
        return_exceptions=True,
    )

    restored = [item for item in results if not isinstance(item, BaseException)]
    conflicts = [
        item
        for item in results
        if isinstance(item, ApplicationError) and item.code is ErrorCode.CONFLICT
    ]
    assert len(restored) == 1
    assert len(conflicts) == 1
    assert len(restored) + len(conflicts) == len(results)
    assert restored[0].lifecycle is TariffLifecycle.DRAFT
    stored = await service.get_tariff(tariff.id)
    assert stored is not None
    assert stored.lifecycle is TariffLifecycle.DRAFT
    assert stored.active is False
    assert stored.version == tariff.version


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.concurrency
async def test_postgres_concurrent_restore_succeeds_once_and_returns_conflict() -> None:
    """
    Проверяет, что на PostgreSQL два одновременных восстановления одного архивного
    тарифа дают один успех и один конфликт благодаря блокировке строки и проверке lifecycle.
    """
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run PostgreSQL integration tests")
    engine = create_async_engine(dsn, pool_pre_ping=True)
    tariff_id = None
    try:
        repository = PostgresCatalogRepository(lambda: engine)
        service = CatalogService(repository)
        tariff = await service.create_tariff(
            name=f"Restore race {uuid.uuid4().hex[:12]}",
            group_id="restore-zone",
            duration_minutes=60,
            price_cents=500,
            valid_from=MOMENT,
            valid_to=None,
            tariff_key=f"restore-race-{uuid.uuid4().hex}",
        )
        tariff_id = tariff.id
        await service.archive_tariff(tariff.id)

        results = await asyncio.gather(
            service.restore_tariff(tariff.id),
            service.restore_tariff(tariff.id),
            return_exceptions=True,
        )

        restored = [item for item in results if not isinstance(item, BaseException)]
        conflicts = [
            item
            for item in results
            if isinstance(item, ApplicationError) and item.code is ErrorCode.CONFLICT
        ]
        assert len(restored) == 1
        assert len(conflicts) == 1
        stored = await service.get_tariff(tariff.id)
        assert stored is not None
        assert stored.lifecycle is TariffLifecycle.DRAFT
    finally:
        if tariff_id is not None:
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM tariffs WHERE id = :tariff_id"),
                    {"tariff_id": tariff_id},
                )
        await engine.dispose()


@pytest.mark.unit
def test_rate_timestamp_and_meter_amounts_migration_is_single_head() -> None:
    """
    Проверяет статически, что миграция метки изменения ставки зоны и полей gross/discount
    у метра является единственной головой Alembic и добавляет ожидаемые колонки.
    """
    alembic_dir = Path(__file__).resolve().parents[1] / "alembic"
    scripts = ScriptDirectory(str(alembic_dir))

    assert scripts.get_heads() == ["20261227_0102"]
    revision = scripts.get_revision("20261227_0102")
    assert revision is not None
    assert revision.down_revision == "20261223_0101"
    source = Path(revision.path).read_text()
    assert '"per_minute_rate_updated_at"' in source
    assert '"billed_before_discount_cents"' in source
    assert '"billed_discount_cents"' in source
    assert '"discount_percent_bps"' in source
    assert '"discount_category"' in source
