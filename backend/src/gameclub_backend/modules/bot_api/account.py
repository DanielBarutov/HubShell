import datetime
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from gameclub_backend.modules.sessions.application.ports import CompletedVisit, VisitPosition


@dataclass(frozen=True)
class AccountBalance:
    balance_cents: int
    as_of: datetime.datetime
    currency: Literal["RUB"] = "RUB"


@dataclass(frozen=True)
class Visit:
    started_at: datetime.datetime
    ended_at: datetime.datetime
    amount_cents: int | None
    # shortcut: return null until Sessions owns a historical zone snapshot.
    zone: str | None = None


@dataclass(frozen=True)
class VisitsPage:
    items: list[Visit]
    next_cursor: str | None


def parse_visit_cursor(cursor: str) -> VisitPosition:
    timestamp, _, session_id = cursor.partition("|")
    started_at = datetime.datetime.fromisoformat(timestamp)
    parsed_id = uuid.UUID(session_id)
    if started_at.tzinfo is None or _visit_cursor(started_at, parsed_id) != cursor:
        raise ValueError("Invalid visit cursor")
    return started_at, parsed_id


def _visit_cursor(started_at: datetime.datetime, session_id: uuid.UUID) -> str:
    return f"{started_at.astimezone(datetime.UTC).isoformat()}|{session_id}"


class AccountReader:
    def __init__(
        self,
        read_balance: Callable[[uuid.UUID], Awaitable[int | None]],
        enabled: Callable[[uuid.UUID], Awaitable[bool]],
        completed_visits: Callable[
            [uuid.UUID, VisitPosition | None, int], Awaitable[list[CompletedVisit]]
        ],
        charge_amounts: Callable[
            [uuid.UUID, tuple[uuid.UUID, ...]], Awaitable[dict[uuid.UUID, int]]
        ],
    ) -> None:
        self._read_balance = read_balance
        self._enabled = enabled
        self._completed_visits = completed_visits
        self._charge_amounts = charge_amounts

    async def balance(self, client_id: uuid.UUID) -> AccountBalance | None:
        amount = await self._read_balance(client_id)
        if amount is None:
            return None
        return AccountBalance(amount, datetime.datetime.now(datetime.UTC))

    async def visits(
        self, client_id: uuid.UUID, before: VisitPosition | None, limit: int
    ) -> VisitsPage | None:
        if not await self._enabled(client_id):
            return None

        rows = await self._completed_visits(client_id, before, limit + 1)
        page = rows[:limit]
        if not page:
            return VisitsPage([], None)
        amounts = await self._charge_amounts(client_id, tuple(row.id for row in page))
        next_cursor = _visit_cursor(page[-1].started_at, page[-1].id) if len(rows) > limit else None
        return VisitsPage(
            items=[
                Visit(
                    row.started_at.astimezone(datetime.UTC),
                    row.ended_at.astimezone(datetime.UTC),
                    amounts.get(row.id),
                )
                for row in page
            ],
            next_cursor=next_cursor,
        )
