"""Общий helper advisory-lock и проверка его режимов на PostgreSQL."""

from __future__ import annotations

import os
import secrets
from typing import cast

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.sql import Select

from gameclub_backend.infrastructure.postgres_locks import lock_advisory_xact
from gameclub_backend.observability import DB_QUERY_NAMES


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[object] = []

    async def execute(self, statement: object) -> None:
        self.statements.append(statement)


@pytest.fixture
def postgres_dsn() -> str:
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run advisory lock PostgreSQL tests")
    return dsn


@pytest.mark.unit
async def test_advisory_lock_statements_keep_mode_key_and_static_name() -> None:
    """Проверяет SQL, параметры, режим блокировки и статическое имя запроса."""
    session = _RecordingSession()
    fake = cast(AsyncSession, session)
    await lock_advisory_xact(fake, 42)
    await lock_advisory_xact(fake, 42, shared=True)
    await lock_advisory_xact(fake, "hash-key")
    await lock_advisory_xact(fake, "extended-key", extended=True)

    dialect = postgresql.dialect()
    compiled = []
    for statement in session.statements:
        assert isinstance(statement, Select)
        result = statement.compile(dialect=dialect)
        compiled.append((str(result), dict(result.params), statement.get_execution_options()))

    assert [sql for sql, _, _ in compiled] == [
        "SELECT pg_advisory_xact_lock(%(pg_advisory_xact_lock_2)s) AS pg_advisory_xact_lock_1",
        "SELECT pg_advisory_xact_lock_shared(%(pg_advisory_xact_lock_shared_2)s) "
        "AS pg_advisory_xact_lock_shared_1",
        "SELECT pg_advisory_xact_lock(hashtext(%(hashtext_1)s)) AS pg_advisory_xact_lock_1",
        "SELECT pg_advisory_xact_lock(hashtextextended(%(hashtextextended_1)s, "
        "%(hashtextextended_2)s)) AS pg_advisory_xact_lock_1",
    ]
    assert [list(params.values()) for _, params, _ in compiled] == [
        [42],
        [42],
        ["hash-key"],
        ["extended-key", 0],
    ]
    assert [options.get("gameclub_query_name") for _, _, options in compiled] == [
        "lock.advisory_xact",
        "lock.advisory_xact_shared",
        "lock.advisory_xact",
        "lock.advisory_xact",
    ]
    assert {"lock.advisory_xact", "lock.advisory_xact_shared"} <= DB_QUERY_NAMES


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.asyncio
async def test_advisory_lock_modes_postgres(postgres_dsn: str) -> None:
    """Проверяет повторный захват в одной транзакции и снятие блокировки при откате."""
    engine = create_async_engine(postgres_dsn, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    exclusive_key = secrets.randbelow(2**31) + 2**32
    shared_key = secrets.randbelow(2**31 - 1) + 1
    try:
        async with session_factory() as holder:
            await lock_advisory_xact(holder, exclusive_key)
            await lock_advisory_xact(holder, exclusive_key)
            async with session_factory() as contender:
                await contender.execute(text("SET LOCAL lock_timeout = '250ms'"))
                with pytest.raises(DBAPIError) as timeout:
                    await lock_advisory_xact(contender, exclusive_key)
                assert getattr(timeout.value.orig, "sqlstate", None) == "55P03"
                await contender.rollback()
            await holder.rollback()
        async with session_factory() as after_release:
            await after_release.execute(text("SET LOCAL lock_timeout = '250ms'"))
            await lock_advisory_xact(after_release, exclusive_key)
            await after_release.rollback()

        async with session_factory() as first, session_factory() as second:
            await first.execute(text("SET LOCAL lock_timeout = '250ms'"))
            await lock_advisory_xact(first, shared_key, shared=True)
            await second.execute(text("SET LOCAL lock_timeout = '250ms'"))
            await lock_advisory_xact(second, shared_key, shared=True)
            async with session_factory() as contender:
                await contender.execute(text("SET LOCAL lock_timeout = '250ms'"))
                with pytest.raises(DBAPIError) as timeout:
                    await lock_advisory_xact(contender, shared_key)
                assert getattr(timeout.value.orig, "sqlstate", None) == "55P03"
                await contender.rollback()
            await second.rollback()
            await first.rollback()
        async with session_factory() as after_release:
            await after_release.execute(text("SET LOCAL lock_timeout = '250ms'"))
            await lock_advisory_xact(after_release, shared_key)
            await after_release.rollback()
    finally:
        await engine.dispose()
