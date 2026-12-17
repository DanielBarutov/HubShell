import dataclasses
import datetime
import enum
import uuid
from collections.abc import Awaitable, Callable

from gameclub_backend.modules.clients.domain import BalanceOperation, BalanceOperationType
from gameclub_backend.modules.payment_methods.domain import PaymentPart
from gameclub_backend.modules.sessions.domain import Session, SessionStatus

SessionHistory = Callable[
    [uuid.UUID, datetime.datetime, datetime.datetime], Awaitable[list[Session]]
]


class HistoryKind(enum.StrEnum):
    TOP_UP = "top_up"
    DEBIT = "debit"
    MINUTES = "minutes"
    SESSION = "session"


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

    @property
    def position(self) -> HistoryPosition:
        return HistoryPosition(self.occurred_at, self.id)


def build_balance_history(
    operations: list[tuple[BalanceOperation, str | None]],
    kind: HistoryKind | None,
    session_id: uuid.UUID | None,
) -> list[HistoryEntry]:
    # shortcut: fold one client's bounded 31-day period in memory; move grouping to SQL
    # if measured ledger volume makes these reads slow.
    entries: list[HistoryEntry] = []
    minutes: dict[uuid.UUID, HistoryEntry] = {}
    for operation, source_key in operations:
        linked_session = _metered_session(operation, source_key)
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
