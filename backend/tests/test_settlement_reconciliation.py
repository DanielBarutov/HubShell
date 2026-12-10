import asyncio
import datetime
import os
import typing
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.catalog.application.service import CatalogService
from gameclub_backend.modules.catalog.infrastructure.memory import InMemoryCatalogRepository
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.direct_payments.application.service import GuestSessionPaymentService
from gameclub_backend.modules.direct_payments.domain import DirectPaymentStatus
from gameclub_backend.modules.direct_payments.infrastructure.memory import (
    InMemoryGuestSessionPaymentRepository,
)
from gameclub_backend.modules.direct_payments.infrastructure.postgres import (
    PostgresGuestSessionPaymentRepository,
)
from gameclub_backend.modules.sales.application.service import ProductSaleService
from gameclub_backend.modules.sales.infrastructure.memory import InMemoryProductSaleRepository


class ToggleCashSettlement:
    def __init__(self) -> None:
        self.fail = True
        self.calls: list[dict[str, object]] = []
        self.error: Exception = RuntimeError("cash acceptance is unknown")

    @typing.overload
    async def settle(
        self, shift_id: uuid.UUID, amount_cents: int, payment_idempotency_key: str, actor_id: str
    ) -> None: ...

    @typing.overload
    async def settle(
        self, shift_id: uuid.UUID, amount_cents: int, sale_idempotency_key: str, actor_id: str
    ) -> None: ...

    async def settle(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        call = {f"arg_{index}": value for index, value in enumerate(args)}
        call.update(kwargs)
        self.calls.append(call)
        if self.fail:
            raise self.error


class FixedClock:
    def __init__(self, current: datetime.datetime) -> None:
        self.current = current

    def now(self) -> datetime.datetime:
        return self.current


class TransientCashSettlement(ToggleCashSettlement):
    def __init__(self) -> None:
        super().__init__()
        self.error = ApplicationError(ErrorCode.DEPENDENCY_UNAVAILABLE, "cash shift is unavailable")


class RecordingAudit:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def record(self, event: AuditEvent) -> AuditEvent:
        self.events.append(event)
        return event

    async def list_recent(self, limit: int = 100) -> list[AuditEvent]:
        return self.events[-limit:]


async def test_guest_worker_rechecks_review_status_after_waiting() -> None:
    """Проверяет, что ожидающий повтор не обходит ручную сверку."""
    catalog = CatalogService(InMemoryCatalogRepository())
    tariff = await catalog.create_tariff(
        "Guest hour", "main", 60, 500, datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC), None
    )
    repository = InMemoryGuestSessionPaymentRepository()
    cash = TransientCashSettlement()
    service = GuestSessionPaymentService(repository, tariffs=catalog, cash=cash)
    with pytest.raises(ApplicationError):
        await service.confirm(
            uuid.uuid4(),
            tariff.id,
            1,
            "Гость",
            "operator",
            "guest-review-race",
            [{"method": "cash", "amount_cents": 500}],
            cash_shift_id=uuid.uuid4(),
        )
    pending = await repository.get_by_idempotency_key("guest-review-race")
    assert pending is not None
    async with service._reconciliation_lock:
        retry = asyncio.create_task(service.retry_pending(pending.id))
        await asyncio.sleep(0)
        await repository.save(pending.mark_needs_review("unknown result"))
    with pytest.raises(ApplicationError, match="supervisor review"):
        await retry
    assert len(cash.calls) == 1


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.parametrize("needs_review", [False, True])
async def test_guest_payment_late_failure_preserves_newer_status(needs_review: bool) -> None:
    """Проверяет, что запоздалая ошибка не отменяет подтверждение или ручную сверку."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to check guest settlement concurrency")
    engine = create_async_engine(dsn)
    key = f"guest-race-{uuid.uuid4()}"
    entered, release = asyncio.Event(), asyncio.Event()

    class LateFailureCash:
        async def settle(self, **kwargs) -> None:
            entered.set()
            await release.wait()
            raise ApplicationError(ErrorCode.DEPENDENCY_UNAVAILABLE, "late failure")

    catalog = CatalogService(InMemoryCatalogRepository())
    tariff = await catalog.create_tariff(
        "Guest hour",
        group_id="main",
        duration_minutes=60,
        price_cents=500,
        valid_from=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        valid_to=None,
    )
    repository = PostgresGuestSessionPaymentRepository(lambda: engine)
    checkout = GuestSessionPaymentService(repository, tariffs=catalog, cash=LateFailureCash())
    worker_cash = ToggleCashSettlement()
    worker_cash.fail = needs_review
    worker = GuestSessionPaymentService(
        PostgresGuestSessionPaymentRepository(lambda: engine), tariffs=catalog, cash=worker_cash
    )
    initial = asyncio.create_task(
        checkout.confirm(
            uuid.uuid4(),
            tariff.id,
            1,
            "Гость",
            "operator",
            key,
            [{"method": "cash", "amount_cents": 500}],
            cash_shift_id=uuid.uuid4(),
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        pending = await repository.get_by_idempotency_key(key)
        assert pending is not None
        if needs_review:
            with pytest.raises(RuntimeError, match="cash acceptance is unknown"):
                await worker.retry_pending(pending.id)
            saved = await repository.get(pending.id)
            assert saved is not None and saved.status is DirectPaymentStatus.NEEDS_REVIEW
        else:
            saved = await worker.retry_pending(pending.id)
            assert saved.status is DirectPaymentStatus.CONFIRMED
        release.set()
        with pytest.raises(ApplicationError, match="late failure"):
            await initial
        assert await repository.get(pending.id) == saved
    finally:
        release.set()
        await asyncio.gather(initial, return_exceptions=True)
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM guest_session_payments WHERE idempotency_key = :key"),
                {"key": key},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_guest_payment_review_requires_explicit_supervisor_retry() -> None:
    """
    Проверяет сценарий «test_guest_payment_review_requires_explicit_supervisor_retry» и
    подтверждает ожидаемый публичный результат согласно соответствующему бизнес-правилу.
    """
    catalog = CatalogService(InMemoryCatalogRepository())
    tariff = await catalog.create_tariff(
        "Guest hour",
        group_id="main",
        duration_minutes=60,
        price_cents=500,
        valid_from=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        valid_to=None,
        tariff_key="review-guest-hour",
    )
    cash = ToggleCashSettlement()
    repository = InMemoryGuestSessionPaymentRepository()
    service = GuestSessionPaymentService(repository, tariffs=catalog, cash=cash)
    payment_key = "guest-review-retry"

    with pytest.raises(RuntimeError, match="unknown"):
        await service.confirm(
            workstation_id=uuid.uuid4(),
            tariff_id=tariff.id,
            tariff_quantity=1,
            guest_name="Гость",
            actor_id="operator",
            idempotency_key=payment_key,
            cash_shift_id=uuid.uuid4(),
            payment_parts=[{"method": "cash", "amount_cents": 500}],
        )

    payment = await repository.get_by_idempotency_key(payment_key)
    assert payment is not None
    assert payment.status is DirectPaymentStatus.NEEDS_REVIEW
    with pytest.raises(ApplicationError) as automatic_retry:
        await service.retry_pending(payment.id)
    assert automatic_retry.value.code is ErrorCode.CONFLICT

    cash.fail = False
    retried = await service.retry_reconciliation(payment.id, "supervisor")
    assert retried.status is DirectPaymentStatus.CONFIRMED
    assert [call["payment_idempotency_key"] for call in cash.calls] == [payment_key, payment_key]


@pytest.mark.asyncio
async def test_sale_review_retry_reuses_original_cash_key_and_reserved_stock() -> None:
    """
    Проверяет сценарий «test_sale_review_retry_reuses_original_cash_key_and_reserved_stock» и
    подтверждает ожидаемый публичный результат согласно соответствующему бизнес-правилу.
    """
    catalog_repository = InMemoryCatalogRepository()
    catalog = CatalogService(catalog_repository)
    product = await catalog.create_product("Review drink", "drinks", 700, stock_quantity=2)
    cash = ToggleCashSettlement()
    sales_repository = InMemoryProductSaleRepository(catalog_repository)
    service = ProductSaleService(
        sales_repository,
        products=catalog,
        clients=ClientService(InMemoryClientRepository()),
        cash=cash,
    )

    with pytest.raises(RuntimeError, match="unknown"):
        await service.sell(
            product.id,
            quantity=1,
            client_id=None,
            payment_method="cash",
            cash_shift_id=uuid.uuid4(),
            sold_by="operator",
            idempotency_key="sale-review-retry",
        )

    review = (await service.list_sales())[0]
    assert review.status.value == "needs_review"
    reserved_product = await catalog.get_product(product.id)
    assert reserved_product is not None
    assert reserved_product.stock_quantity == 1
    cash.fail = False
    completed = await service.reconcile(review.id)
    assert completed.status.value == "completed"
    assert [call["sale_idempotency_key"] for call in cash.calls] == [
        "sale-review-retry:0",
        "sale-review-retry:0",
    ]
    completed_product = await catalog.get_product(product.id)
    assert completed_product is not None
    assert completed_product.stock_quantity == 1


@pytest.mark.asyncio
async def test_guest_transient_failure_has_durable_backoff_and_settlement_audit() -> None:
    """
    Проверяет сценарий «test_guest_transient_failure_has_durable_backoff_and_settlement_audit» и
    подтверждает ожидаемый публичный результат согласно соответствующему бизнес-правилу.
    """
    now = datetime.datetime(2026, 9, 2, 12, tzinfo=datetime.UTC)
    catalog = CatalogService(InMemoryCatalogRepository())
    tariff = await catalog.create_tariff(
        "Guest retry",
        group_id="main",
        duration_minutes=60,
        price_cents=500,
        valid_from=now,
        valid_to=None,
        tariff_key="guest-transient-retry",
    )
    cash = TransientCashSettlement()
    audit = RecordingAudit()
    repository = InMemoryGuestSessionPaymentRepository()
    service = GuestSessionPaymentService(
        repository,
        tariffs=catalog,
        cash=cash,
        clock=FixedClock(now),
        audit=audit,
    )

    with pytest.raises(ApplicationError) as failure:
        await service.confirm(
            workstation_id=uuid.uuid4(),
            tariff_id=tariff.id,
            tariff_quantity=1,
            guest_name="Гость",
            actor_id="operator",
            idempotency_key="guest-transient-retry",
            cash_shift_id=uuid.uuid4(),
            payment_parts=[{"method": "cash", "amount_cents": 500}],
        )

    assert failure.value.code is ErrorCode.DEPENDENCY_UNAVAILABLE
    payment = await repository.get_by_idempotency_key("guest-transient-retry")
    assert payment is not None
    assert payment.status is DirectPaymentStatus.PENDING
    assert payment.attempts == 1
    assert payment.next_attempt_at == now + datetime.timedelta(seconds=2)
    assert await repository.list_recoverable(now=now) == []
    assert len(await repository.list_recoverable(now=payment.next_attempt_at)) == 1
    assert audit.events[-1].outcome == "retryable"

    with pytest.raises(ApplicationError) as second_failure:
        await service.retry_pending(payment.id)
    assert second_failure.value.code is ErrorCode.DEPENDENCY_UNAVAILABLE
    payment = await repository.get(payment.id)
    assert payment is not None
    assert payment.attempts == 2
    assert payment.next_attempt_at == now + datetime.timedelta(seconds=4)


@pytest.mark.asyncio
async def test_guest_payment_can_use_manual_transfer_without_cash_shift() -> None:
    """
    Проверяет сценарий «test_guest_payment_can_use_manual_transfer_without_cash_shift» и
    подтверждает ожидаемый публичный результат согласно соответствующему бизнес-правилу.
    """
    catalog = CatalogService(InMemoryCatalogRepository())
    tariff = await catalog.create_tariff(
        "Guest transfer hour",
        group_id="main",
        duration_minutes=60,
        price_cents=500,
        valid_from=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        valid_to=None,
        tariff_key="guest-transfer-hour",
    )
    cash = ToggleCashSettlement()
    repository = InMemoryGuestSessionPaymentRepository()
    service = GuestSessionPaymentService(repository, tariffs=catalog, cash=cash)

    payment = await service.confirm(
        workstation_id=uuid.uuid4(),
        tariff_id=tariff.id,
        tariff_quantity=1,
        guest_name="Гость",
        actor_id="operator",
        idempotency_key="guest-transfer-001",
        cash_shift_id=None,
        payment_parts=[{"method": "transfer", "amount_cents": 500}],
    )

    assert payment.status is DirectPaymentStatus.CONFIRMED
    assert payment.cash_shift_id is None
    assert cash.calls == []


@pytest.mark.asyncio
async def test_product_transient_failure_has_durable_backoff_and_keeps_reserved_stock() -> None:
    """
    Проверяет сценарий
    «test_product_transient_failure_has_durable_backoff_and_keeps_reserved_stock» и подтверждает
    ожидаемый публичный результат согласно соответствующему бизнес-правилу.
    """
    now = datetime.datetime(2026, 9, 2, 12, tzinfo=datetime.UTC)
    catalog_repository = InMemoryCatalogRepository()
    catalog = CatalogService(catalog_repository)
    product = await catalog.create_product("Retry drink", "drinks", 700, stock_quantity=2)
    cash = TransientCashSettlement()
    audit = RecordingAudit()
    repository = InMemoryProductSaleRepository(catalog_repository)
    service = ProductSaleService(
        repository,
        products=catalog,
        clients=ClientService(InMemoryClientRepository()),
        cash=cash,
        clock=FixedClock(now),
        audit=audit,
    )

    with pytest.raises(ApplicationError) as failure:
        await service.sell(
            product.id,
            quantity=1,
            client_id=None,
            payment_method="cash",
            cash_shift_id=uuid.uuid4(),
            sold_by="operator",
            idempotency_key="sale-transient-retry",
        )

    assert failure.value.code is ErrorCode.DEPENDENCY_UNAVAILABLE
    sale = await repository.get_by_idempotency_key("sale-transient-retry")
    assert sale is not None
    assert sale.status.value == "pending"
    assert sale.attempts == 1
    assert sale.next_attempt_at == now + datetime.timedelta(seconds=2)
    assert await repository.list_recoverable(now=now) == []
    assert len(await repository.list_recoverable(now=sale.next_attempt_at)) == 1
    reserved_product = await catalog.get_product(product.id)
    assert reserved_product is not None
    assert reserved_product.stock_quantity == 1
    assert audit.events[-1].action == "product_sale.settlement"
    assert audit.events[-1].outcome == "retryable"
    assert audit.events[-1].request_id == "sale-transient-retry"
