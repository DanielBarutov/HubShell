import datetime
import os
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.config import Settings
from gameclub_backend.presentation.http.app import create_app


@pytest.fixture
async def postgres_finance_facts() -> AsyncIterator[tuple[str, datetime.datetime, uuid.UUID]]:
    """Записывает финансовые факты для двух проверок чтения на чистой базе."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to test analytics against PostgreSQL")
    engine = create_async_engine(dsn)
    client_id, shift_id, mixed_sale, transfer_sale = (uuid.uuid4() for _ in range(4))
    now = datetime.datetime.now(datetime.UTC)
    data = {"client": client_id, "now": now, "shift": shift_id}
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO clients (id, nickname, balance_cents, balance_bonus, created_at, "
                    "updated_at) VALUES (:client, :name, 700, 0, :now, :now)"
                ),
                {**data, "name": f"Finance{client_id.hex}"},
            )
            await connection.execute(
                text("""
                    INSERT INTO balance_operations
                        (id, client_id, amount_cents, bonus_amount, reason, actor_id,
                         idempotency_key, created_at, operation_type, payment_parts)
                    VALUES
                        (:id, :client, :amount, 0, 'Analytics test', 'operator', :key, :now, :kind,
                         '[]')
                """),
                [
                    {**data, "id": item, "amount": amount, "kind": kind, "key": str(item)}
                    for item, amount, kind in [
                        (uuid.uuid4(), 1000, "top_up"),
                        (uuid.uuid4(), -300, "debit"),
                    ]
                ],
            )
            await connection.execute(
                text("""
                    INSERT INTO product_sales
                        (id, product_id, product_name, product_category, client_id, quantity,
                         unit_price_cents, unit_cost_price_cents, total_price_cents,
                         total_cost_price_cents, payment_method, cash_shift_id, status, sold_by,
                         idempotency_key, created_at, completed_at, next_attempt_at, payment_parts)
                    VALUES
                        (:mixed, :product, 'Tea', 'drinks', :client, 1, 500, 0, 500, 0, 'mixed',
                         :shift, 'completed', 'operator', :mixed_key, :now, :now, :now,
                             '[{"method": "cash", "amount_cents": 200},
                               {"method": "transfer", "amount_cents": 300}]'),
                        (:transfer, :product, 'Tea', 'drinks', :client, 1, 500, 0, 500, 0,
                         'transfer', NULL, 'completed', 'operator', :transfer_key, :now, :now,
                         :now, '[]')
                """),
                {
                    **data,
                    "product": uuid.uuid4(),
                    "mixed": mixed_sale,
                    "transfer": transfer_sale,
                    "mixed_key": str(mixed_sale),
                    "transfer_key": str(transfer_sale),
                },
            )
        yield dsn, now, client_id
    finally:
        async with engine.begin() as connection:
            for table in ("product_sales", "balance_operations"):
                await connection.execute(
                    text(f"DELETE FROM {table} WHERE client_id = :client"), data
                )
            await connection.execute(text("DELETE FROM clients WHERE id = :client"), data)
        await engine.dispose()


@dataclass
class ApiTestContext:
    """Контекст публичного HTTP API с реальным ASGI transport и операторским токеном."""

    application: FastAPI
    client: httpx.AsyncClient
    headers: dict[str, str]


@pytest.fixture
async def api_context() -> AsyncIterator[ApiTestContext]:
    """Предоставляет изолированный HTTP API контекст с авторизованным оператором."""
    application = create_app(
        Settings(
            jwt_secret="test-secret-with-at-least-32-bytes-long",
            dev_operator_username="operator",
            dev_operator_password="password",
        )
    )
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            token_response = await client.post(
                "/api/v1/auth/token",
                json={"username": "operator", "password": "password"},
            )
            token_response.raise_for_status()
            yield ApiTestContext(
                application=application,
                client=client,
                headers={"Authorization": f"Bearer {token_response.json()['access_token']}"},
            )


@pytest.fixture
def workstation_payload() -> Callable[[str], dict[str, Any]]:
    """Формирует стабильный HTTP DTO регистрации игрового места."""

    def factory(device_id: str = "contract-device-01") -> dict[str, Any]:
        return {
            "device_id": device_id,
            "name": "Contract PC",
            "group_id": None,
            "capabilities": ["sessions.v1", "commands.v1"],
        }

    return factory


@pytest.fixture
def reservation_payload() -> Callable[[str], dict[str, Any]]:
    """Формирует стабильный HTTP DTO гостевой брони для контрактного smoke-теста."""

    def factory(workstation_id: str) -> dict[str, Any]:
        start_at = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)
        return {
            "workstation_ids": [workstation_id],
            "client_id": None,
            "guest_id": None,
            "guest_name": "Contract Guest",
            "start_at": start_at.isoformat(),
            "end_at": (start_at + datetime.timedelta(hours=1)).isoformat(),
            "notes": "contract smoke",
            "tariff_id": None,
        }

    return factory


@pytest.fixture
def snapshot_contract() -> dict[str, Any]:
    """Описывает общие обязательные поля HTTP и gRPC snapshot DTO."""
    return {
        "schema_version": 1,
        "allowed_actions": ["stop"],
        "login_grant_remaining_minutes": 0,
    }
