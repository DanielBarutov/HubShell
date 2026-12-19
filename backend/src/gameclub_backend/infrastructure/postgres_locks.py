"""Общий вызов transaction-scoped advisory lock с ручным именем запроса."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_advisory_xact(
    session: AsyncSession,
    key: int | str,
    *,
    shared: bool = False,
    extended: bool = False,
) -> None:
    """Взять блокировку в текущей транзакции, сохранив функцию хеша и режим."""
    if isinstance(key, str):
        argument = func.hashtextextended(key, 0) if extended else func.hashtext(key)
    else:
        argument = key
    lock = func.pg_advisory_xact_lock_shared if shared else func.pg_advisory_xact_lock
    statement = select(lock(argument)).execution_options(
        gameclub_query_name="lock.advisory_xact_shared" if shared else "lock.advisory_xact"
    )
    await session.execute(statement)
