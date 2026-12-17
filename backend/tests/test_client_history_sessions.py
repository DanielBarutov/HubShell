import datetime
import os
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.clients.application.history import HistoryKind
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.domain import BalanceOperation
from gameclub_backend.modules.clients.infrastructure.postgres import (
    BalanceOperationModel,
    ClientModel,
    PostgresClientRepository,
)
from gameclub_backend.modules.sessions.domain import Session, SessionStatus
from gameclub_backend.modules.sessions.infrastructure.postgres import (
    PostgresSessionRepository,
    SessionModel,
)


@pytest.mark.integration
@pytest.mark.postgres
async def test_history_merges_period_sessions_with_wallet_on_one_cursor() -> None:
    """Проверяет общий курсор, переход через полночь и отсутствие суммы у сессии."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN for client session history")
    engine = create_async_engine(dsn)
    clients = PostgresClientRepository(lambda: engine)
    sessions = PostgresSessionRepository(lambda: engine)
    service = ClientService(clients)
    client = await service.create(f"History{uuid.uuid4().hex}")
    principal = Principal(
        "operator", SubjectType.OPERATOR, frozenset(), frozenset({"clients.manage"})
    )
    start = datetime.datetime(2026, 12, 17, 21, tzinfo=datetime.UTC)
    end = start + datetime.timedelta(days=1)
    before_midnight = start - datetime.timedelta(minutes=30)
    after_midnight = start + datetime.timedelta(minutes=30)
    rows = [
        Session(
            id=uuid.uuid4(),
            workstation_id=uuid.uuid4(),
            client_id=client.id,
            guest_name=None,
            status=SessionStatus.COMPLETED,
            started_at=before_midnight,
            ended_at=ended_at,
            source="operator",
            created_by="operator",
            created_at=before_midnight,
            tariff_id=uuid.uuid4(),
        )
        for ended_at in (start, after_midnight)
    ]
    try:
        for row in rows:
            await sessions.save(row)
        operation = BalanceOperation(
            uuid.uuid4(),
            client.id,
            20_000,
            0,
            "Пополнение",
            "operator",
            f"history:{client.id}",
            after_midnight,
        )
        await clients.add_operation(operation)
        options = {"read_sessions": sessions.read_client_session_history}
        first, cursor = await service.read_history(
            principal, client.id, start, end, None, None, None, 1, **options
        )
        assert [item.id for item in first] == [operation.id]
        assert cursor is not None
        second, cursor = await service.read_history(
            principal, client.id, start, end, None, None, cursor, 1, **options
        )
        assert cursor is None
        assert len(second) == 1
        item = second[0]
        assert item.kind is HistoryKind.SESSION
        assert item.amount_cents is None
        assert item.occurred_at == start
        assert (item.session_started_at, item.session_ended_at) == (before_midnight, after_midnight)
        assert (item.id, item.workstation_id, item.tariff_id) == (
            rows[1].id,
            rows[1].workstation_id,
            rows[1].tariff_id,
        )
    finally:
        async with engine.begin() as connection:
            for model in (SessionModel, BalanceOperationModel):
                await connection.execute(delete(model).where(model.client_id == client.id))
            await connection.execute(delete(ClientModel).where(ClientModel.id == client.id))
        await engine.dispose()
