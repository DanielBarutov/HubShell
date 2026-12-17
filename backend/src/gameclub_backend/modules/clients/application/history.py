import dataclasses
import datetime
import enum
import uuid
from collections.abc import Awaitable, Callable

from gameclub_backend.modules.clients.domain import BalanceOperation, BalanceOperationType
from gameclub_backend.modules.entitlements.domain import Entitlement
from gameclub_backend.modules.payment_methods.domain import PaymentPart
from gameclub_backend.modules.sales.domain import ProductSale
from gameclub_backend.modules.sessions.domain import Session, SessionStatus

SessionHistory = Callable[
    [uuid.UUID, datetime.datetime, datetime.datetime], Awaitable[list[Session]]
]
ProductSaleHistory = Callable[
    [uuid.UUID, datetime.datetime, datetime.datetime], Awaitable[list[ProductSale]]
]
PackageHistory = Callable[
    [uuid.UUID, datetime.datetime, datetime.datetime], Awaitable[list[Entitlement]]
]
MinuteSessionHistory = Callable[[uuid.UUID, list[uuid.UUID]], Awaitable[dict[uuid.UUID, uuid.UUID]]]


class HistoryKind(enum.StrEnum):
    TOP_UP = "top_up"
    DEBIT = "debit"
    MINUTES = "minutes"
    SESSION = "session"
    PRODUCT_SALE = "product_sale"
    PACKAGE_PURCHASE = "package_purchase"


@dataclasses.dataclass(frozen=True)
class HistoryPosition:
    occurred_at: datetime.datetime
    id: uuid.UUID


@dataclasses.dataclass(frozen=True)
class HistoryEntry:
    id: uuid.UUID
    occurred_at: datetime.datetime
    kind: HistoryKind
    amount_cents: int | None
    session_id: uuid.UUID | None
    operation_count: int
    reason: str | None
    actor_id: str | None
    payment_parts: tuple[PaymentPart, ...] = ()
    session_started_at: datetime.datetime | None = None
    session_ended_at: datetime.datetime | None = None
    session_status: SessionStatus | None = None
    workstation_id: uuid.UUID | None = None
    tariff_id: uuid.UUID | None = None
    product_name: str | None = None
    quantity: int | None = None
    duration_minutes: int | None = None
    bonus_amount_cents: int | None = None

    @property
    def position(self) -> HistoryPosition:
        return HistoryPosition(self.occurred_at, self.id)


def build_balance_history(
    operations: list[tuple[BalanceOperation, str | None]],
    kind: HistoryKind | None,
    session_id: uuid.UUID | None,
    purchase_debits: dict[str, int],
    legacy_minute_sessions: dict[uuid.UUID, uuid.UUID],
) -> list[HistoryEntry]:
    # shortcut: fold one client's bounded 31-day period in memory; move grouping to SQL
    # if measured ledger volume makes these reads slow.
    entries: list[HistoryEntry] = []
    minutes: dict[uuid.UUID, HistoryEntry] = {}
    for operation, source_key in operations:
        if (
            operation.operation_type is BalanceOperationType.DEBIT
            and purchase_debits.get(operation.idempotency_key) == -operation.amount_cents
        ):
            continue
        linked_session = _metered_session(operation, source_key) or legacy_minute_sessions.get(
            operation.id
        )
        item_kind = HistoryKind.MINUTES if linked_session else HistoryKind(operation.operation_type)
        if kind is not None and kind != item_kind:
            continue
        if session_id is not None and (
            item_kind != HistoryKind.MINUTES or session_id != linked_session
        ):
            continue

        entry = HistoryEntry(
            id=operation.id,
            occurred_at=operation.created_at,
            kind=item_kind,
            amount_cents=operation.amount_cents,
            session_id=linked_session,
            operation_count=1,
            reason=operation.reason,
            actor_id=operation.actor_id,
            payment_parts=operation.payment_parts,
        )
        if item_kind != HistoryKind.MINUTES or session_id is not None or linked_session is None:
            entries.append(entry)
            continue
        previous = minutes.get(linked_session)
        first = (
            min((entry, previous), key=lambda row: (row.occurred_at, row.id)) if previous else entry
        )
        minutes[linked_session] = dataclasses.replace(
            first,
            operation_count=1 + (previous.operation_count if previous else 0),
            amount_cents=operation.amount_cents + ((previous.amount_cents or 0) if previous else 0),
            reason=None,
            actor_id=None,
            payment_parts=(),
        )

    entries.extend(minutes.values())
    return entries


def describe_product_sales(
    sales: list[ProductSale],
) -> tuple[list[HistoryEntry], dict[str, int]]:
    entries: list[HistoryEntry] = []
    debits: dict[str, int] = {}
    for sale in sales:
        if sale.completed_at is None:
            continue
        parts = sale.payment_parts
        if not parts and sale.total_price_cents > 0:
            parts = (PaymentPart(sale.payment_method.value, sale.total_price_cents),)
        for index, part in enumerate(parts):
            if part.method == "balance":
                # The Sales settlement uses this key for the matching wallet debit.
                debits[f"product-sale-balance:{sale.idempotency_key}:{index}"] = part.amount_cents
        entries.append(
            HistoryEntry(
                id=sale.id,
                occurred_at=sale.completed_at,
                kind=HistoryKind.PRODUCT_SALE,
                amount_cents=-sale.total_price_cents,
                session_id=sale.bonus_session_id,
                operation_count=1,
                reason=None,
                actor_id=sale.sold_by,
                payment_parts=parts,
                product_name=sale.product_name,
                quantity=sale.quantity,
            )
        )
    return entries, debits


def describe_session(session: Session, start_at: datetime.datetime) -> HistoryEntry:
    return HistoryEntry(
        id=session.id,
        occurred_at=max(start_at, session.started_at),
        kind=HistoryKind.SESSION,
        amount_cents=None,
        session_id=session.id,
        operation_count=0,
        reason=None,
        actor_id=session.created_by,
        session_started_at=session.started_at,
        session_ended_at=session.ended_at,
        session_status=session.status,
        workstation_id=session.workstation_id,
        tariff_id=session.tariff_id,
    )


def describe_package_purchases(
    packages: list[Entitlement],
) -> tuple[list[HistoryEntry], dict[str, int]]:
    entries: list[HistoryEntry] = []
    debits: dict[str, int] = {}
    for package in packages:
        for index, part in enumerate(package.payment_parts):
            if part.method == "balance":
                key = f"entitlement-purchase:{package.idempotency_key}:{index}"
                debits[key] = part.amount_cents
        entries.append(
            HistoryEntry(
                id=package.id,
                occurred_at=package.purchased_at,
                kind=HistoryKind.PACKAGE_PURCHASE,
                amount_cents=-(package.price_cents - package.bonus_amount_cents),
                session_id=package.bonus_session_id,
                operation_count=1,
                reason=package.purchase_reason,
                actor_id=package.purchase_actor_id,
                payment_parts=package.payment_parts,
                tariff_id=package.tariff_id,
                duration_minutes=package.duration_minutes,
                bonus_amount_cents=package.bonus_amount_cents,
            )
        )
    return entries, debits


def page_history(
    entries: list[HistoryEntry], before: HistoryPosition | None, limit: int
) -> tuple[list[HistoryEntry], HistoryPosition | None]:
    if before is not None:
        entries = [
            item
            for item in entries
            if (item.occurred_at, item.id) < (before.occurred_at, before.id)
        ]
    entries.sort(key=lambda item: (item.occurred_at, item.id), reverse=True)
    return entries[:limit], entries[limit - 1].position if len(entries) > limit else None


def _metered_session(operation: BalanceOperation, source_key: str | None) -> uuid.UUID | None:
    if operation.operation_type != BalanceOperationType.DEBIT:
        return None
    prefix, _, suffix = operation.idempotency_key.partition(":")
    if prefix == "v2-per-minute-debit" and source_key and source_key.startswith("minutes:"):
        value = source_key.removeprefix("minutes:")
    elif prefix == "session-meter":
        # Legacy billing stored the session in the debit key.
        value, _, count = suffix.partition(":")
        if not count.isascii() or not count.isdecimal():
            return None
    else:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


async def read_legacy_minute_sessions(
    client_id: uuid.UUID,
    operations: list[tuple[BalanceOperation, str | None]],
    read_minute_sessions: MinuteSessionHistory,
) -> dict[uuid.UUID, uuid.UUID]:
    debit_ids: dict[uuid.UUID, uuid.UUID] = {}
    for operation, source_key in operations:
        if operation.operation_type != BalanceOperationType.DEBIT:
            continue
        prefix, _, suffix = operation.idempotency_key.partition(":")
        if prefix != "v2-per-minute-debit" or _metered_session(operation, source_key) is not None:
            continue
        try:
            operation_id = uuid.UUID(suffix)
        except ValueError:
            continue
        if uuid.uuid5(operation_id, "v2-per-minute-balance-operation") == operation.id:
            debit_ids[operation_id] = operation.id
    if not debit_ids:
        return {}
    sessions = await read_minute_sessions(client_id, list(debit_ids))
    return {debit_ids[operation_id]: session_id for operation_id, session_id in sessions.items()}
