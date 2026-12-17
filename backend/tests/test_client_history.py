import dataclasses
import datetime
import os
import uuid
from functools import partial

import pytest
from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.clients.application.bonus import BonusEarningCommand
from gameclub_backend.modules.clients.application.history import HistoryKind
from gameclub_backend.modules.clients.application.service import ClientService, UtcClock
from gameclub_backend.modules.clients.bonus import BonusPolicy, BonusSource
from gameclub_backend.modules.clients.domain import BalanceOperation, BalanceOperationType
from gameclub_backend.modules.clients.infrastructure.bonus_postgres import (
    BonusDebitModel,
    BonusEarningModel,
    BonusReceiptModel,
    BonusSessionModel,
)
from gameclub_backend.modules.clients.infrastructure.postgres import (
    BalanceOperationModel,
    ClientModel,
    PostgresClientRepository,
)
from gameclub_backend.modules.eventing_v2.domain import V2Event, V2EventType
from gameclub_backend.modules.eventing_v2.infrastructure.reconciliation_postgres import (
    V2ConfirmedClientFactModel,
    read_confirmed_minute_sessions,
)

START = datetime.datetime(2026, 12, 17, 21, tzinfo=datetime.UTC)
END = START + datetime.timedelta(days=1)
OPERATOR = Principal("operator", SubjectType.OPERATOR, frozenset(), frozenset({"clients.manage"}))


@pytest.mark.api
async def test_history_returns_confirmed_product_purchase_and_payment_parts(api_context) -> None:
    """Проверяет, что в карточку приходит покупка товара с разбивкой оплаты."""
    app = api_context.application
    clients = app.state.clients
    client = await clients.create("PurchaseFox")
    product = await app.state.catalog.create_product("Чай", "drinks", 300, stock_quantity=2)
    await clients.top_up(client.id, 1_000, 0, "Пополнение", "operator", "purchase-deposit")
    sale = await app.state.sales.sell(
        product.id,
        quantity=1,
        client_id=client.id,
        payment_method="balance",
        cash_shift_id=None,
        sold_by="operator",
        idempotency_key="history-product-sale",
    )
    query = {
        "start_at": (sale.created_at - datetime.timedelta(minutes=1)).isoformat(),
        "end_at": (sale.created_at + datetime.timedelta(minutes=1)).isoformat(),
    }
    path = f"/api/v1/clients/{client.id}/history"
    response = await api_context.client.get(
        path, params={**query, "kind": "product_sale"}, headers=api_context.headers
    )
    assert response.status_code == 200
    (item,) = response.json()["items"]
    assert item["id"] == str(sale.id)
    assert (item["product_name"], item["quantity"], item["amount_cents"]) == ("Чай", 1, -300)
    assert item["payment_parts"] == [{"method": "balance", "amount_cents": 300, "reference": None}]
    response = await api_context.client.get(
        path, params={**query, "kind": "debit"}, headers=api_context.headers
    )
    assert response.status_code == 200
    assert response.json()["items"] == []


@pytest.mark.api
async def test_history_pages_filtered_legacy_minutes_and_checks_permissions(
    api_context, monkeypatch
) -> None:
    """Проверяет границы суток, порядок при равном времени, раскрытие и права оператора."""
    app = api_context.application
    clients = app.state.clients
    client = await clients.create("HistoryFox")
    session_id = uuid.uuid4()
    monkeypatch.setattr(UtcClock, "now", lambda self: START)
    await clients.top_up(client.id, 20_000, 0, "Пополнение", "operator", "history-top-up")
    await clients.debit(client.id, 200, "Минута", "operator", f"session-meter:{session_id}:1")
    await clients.debit(client.id, 100, "Списание без связи", "operator", "history-loose-debit")
    monkeypatch.setattr(UtcClock, "now", lambda self: END)
    await clients.debit(
        client.id, 900, "Следующие сутки", "operator", f"session-meter:{session_id}:2"
    )
    path = f"/api/v1/clients/{client.id}/history"
    params = {"start_at": START.isoformat(), "end_at": END.isoformat(), "limit": 1}
    first = await api_context.client.get(path, params=params, headers=api_context.headers)
    assert first.status_code == 200
    cursor = first.json()["next_cursor"]
    second = await api_context.client.get(
        path,
        params={**params, "before_at": cursor["occurred_at"], "before_id": cursor["id"]},
        headers=api_context.headers,
    )
    assert second.status_code == 200
    assert first.json()["items"][0]["id"] > second.json()["items"][0]["id"]

    details = await api_context.client.get(
        path, params={**params, "session_id": str(session_id)}, headers=api_context.headers
    )
    assert details.status_code == 200
    assert [item["amount_cents"] for item in details.json()["items"]] == [-200]
    assert details.json()["next_cursor"] is None

    invalid = await api_context.client.get(
        path, params={**params, "before_id": cursor["id"]}, headers=api_context.headers
    )
    assert invalid.status_code == 400
    token, _ = app.state.jwt_service.issue_access_token(
        Principal("viewer", SubjectType.OPERATOR, frozenset(), frozenset({"analytics.read"}))
    )
    denied = await api_context.client.get(
        path, params=params, headers={"Authorization": f"Bearer {token}"}
    )
    assert denied.status_code == 403


@pytest.mark.integration
@pytest.mark.postgres
async def test_postgres_history_keeps_top_up_visible_after_25_v2_debits() -> None:
    """Проверяет свёртку старых и новых минут, не скрывая списание без подтверждённой связи."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN for client history")
    engine = create_async_engine(dsn)
    repository = PostgresClientRepository(lambda: engine)
    service = ClientService(repository)
    client = await service.create(f"History{uuid.uuid4().hex}")
    session_id = uuid.uuid4()

    def operation(amount: int, key: str, offset: int) -> BalanceOperation:
        return BalanceOperation(
            id=uuid.uuid4(),
            client_id=client.id,
            amount_cents=amount,
            bonus_amount=0,
            reason="History fixture",
            actor_id="operator",
            idempotency_key=key,
            created_at=START + datetime.timedelta(minutes=offset),
            operation_type=BalanceOperationType.TOP_UP
            if amount > 0
            else BalanceOperationType.DEBIT,
        )

    try:
        client, _ = await repository.apply_balance_operation(
            client, operation(20_000, f"top-up:{client.id}", 0)
        )
        for offset in range(1, 26):
            receipt = uuid.uuid4()
            debit = operation(-100, f"v2-per-minute-debit:{receipt}", offset)
            if offset == 1:
                debit = dataclasses.replace(
                    debit, id=uuid.uuid5(receipt, "v2-per-minute-balance-operation")
                )
            client, _ = await repository.apply_balance_operation(client, debit)
            if offset == 1:
                event = V2Event.create(
                    operation_id=receipt,
                    event_type=V2EventType.PER_MINUTE_DEBIT,
                    producer_id="workstation:history",
                    client_id=client.id,
                    session_id=session_id,
                    device_id="history",
                    sequence=1,
                    occurred_at=debit.created_at,
                    payload={"amount_cents": 100},
                )
                async with engine.begin() as connection:
                    await connection.execute(
                        insert(V2ConfirmedClientFactModel),
                        V2ConfirmedClientFactModel.values_from_event(event, debit.created_at),
                    )
                continue
            await repository.confirm_bonus_earning(
                BonusEarningCommand(
                    receipt_id=receipt,
                    client_id=client.id,
                    source_key=f"minutes:{session_id}",
                    source=BonusSource.GAME,
                    policy=BonusPolicy(enabled=False),
                    debit_operation_ids=(debit.id,),
                    session_id=session_id,
                    actor_id="operator",
                ),
                debit.created_at,
            )
        unknown = uuid.uuid4()
        orphan = dataclasses.replace(
            operation(-99, f"v2-per-minute-debit:{unknown}", 26),
            id=uuid.uuid5(unknown, "v2-per-minute-balance-operation"),
        )
        await repository.apply_balance_operation(client, orphan)
        read_minutes = partial(read_confirmed_minute_sessions, lambda: engine)
        entries, cursor = await service.read_history(
            OPERATOR,
            client.id,
            START,
            END,
            None,
            None,
            None,
            3,
            read_minute_sessions=read_minutes,
        )
        assert cursor is None
        assert [(row.kind, row.amount_cents, row.operation_count) for row in entries] == [
            (HistoryKind.DEBIT, -99, 1),
            (HistoryKind.MINUTES, -2_500, 25),
            (HistoryKind.TOP_UP, 20_000, 1),
        ]
        details, _ = await service.read_history(
            OPERATOR,
            client.id,
            START,
            END,
            HistoryKind.MINUTES,
            session_id,
            None,
            50,
            read_minute_sessions=read_minutes,
        )
        assert len(details) == 25
        assert sum(item.amount_cents for item in details) == entries[1].amount_cents
    finally:
        async with engine.begin() as connection:
            for model in (
                V2ConfirmedClientFactModel,
                BonusReceiptModel,
                BonusEarningModel,
                BonusDebitModel,
                BonusSessionModel,
                BalanceOperationModel,
            ):
                await connection.execute(delete(model).where(model.client_id == client.id))
            await connection.execute(delete(ClientModel).where(ClientModel.id == client.id))
        await engine.dispose()
