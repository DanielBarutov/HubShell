"""Проверяет PostgreSQL DDL-предикаты и значения по умолчанию моделей."""

from __future__ import annotations

import datetime
import uuid
from contextlib import asynccontextmanager
from typing import cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlalchemy.sql.base import Executable

from gameclub_backend.infrastructure.database import EngineProvider
from gameclub_backend.modules.cash_shifts.infrastructure.postgres import CashShiftModel
from gameclub_backend.modules.entitlements.infrastructure.postgres import EntitlementModel
from gameclub_backend.modules.eventing_v2.infrastructure.bonus_budget_postgres import (
    V2BonusBudgetModel,
)
from gameclub_backend.modules.reservations.application.bot_bookings import BookingActor
from gameclub_backend.modules.reservations.application.night_requests import NightRequest
from gameclub_backend.modules.reservations.infrastructure import postgres as reservations_postgres
from gameclub_backend.modules.sales.infrastructure.postgres import ProductSaleModel
from gameclub_backend.modules.workstations.application.ports import BookingPc

pytestmark = pytest.mark.unit
DIALECT = postgresql.dialect()


def _index_ddl(model: type, name: str) -> str:
    index = next(index for index in model.__table__.indexes if index.name == name)
    return str(CreateIndex(index).compile(dialect=DIALECT))


def test_cash_shift_open_register_index_uses_open_predicate() -> None:
    """Проверяет частичный уникальный индекс открытой кассы по предикату status = 'open'."""
    assert _index_ddl(CashShiftModel, "uq_cash_shifts_open_register_id") == (
        "CREATE UNIQUE INDEX uq_cash_shifts_open_register_id "
        "ON cash_shifts (register_id) WHERE status = 'open'"
    )


def test_bonus_budget_active_index_uses_active_predicate() -> None:
    """Проверяет частичный уникальный индекс активного бюджета по предикату active."""
    assert _index_ddl(V2BonusBudgetModel, "uq_v2_bonus_budget_active") == (
        "CREATE UNIQUE INDEX uq_v2_bonus_budget_active "
        "ON v2_bonus_budgets (session_id) WHERE active"
    )


@pytest.mark.parametrize("model", [EntitlementModel, ProductSaleModel])
def test_payment_parts_server_default_preserves_jsonb_empty_array(model: type) -> None:
    """Проверяет, что server_default payment_parts компилируется в '[]'::jsonb."""
    ddl = str(CreateTable(model.__table__).compile(dialect=DIALECT))
    assert "payment_parts JSONB DEFAULT '[]'::jsonb NOT NULL" in ddl


@pytest.mark.asyncio
async def test_night_request_conflict_predicate_is_literal_pending(monkeypatch) -> None:
    """Проверяет, что ON CONFLICT ночной заявки использует предикат status = 'pending'."""
    captured: list[Executable] = []

    class _Session:
        async def scalar(self, statement: Executable) -> uuid.UUID:
            captured.append(statement)
            return uuid.uuid4()

    @asynccontextmanager
    async def _open_session(_provider: object):
        yield _Session()

    @asynccontextmanager
    async def _begin_session(_session: object):
        yield

    monkeypatch.setattr(reservations_postgres, "open_session", _open_session)
    monkeypatch.setattr(reservations_postgres, "begin_session", _begin_session)
    repository = reservations_postgres.PostgresReservationRepository(cast(EngineProvider, None))
    now = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    request = NightRequest(
        id=uuid.uuid4(),
        owner=BookingActor(uuid.uuid4(), "bot"),
        pc=BookingPc(uuid.uuid4(), "PC-1", "zone"),
        start=now,
        end=now + datetime.timedelta(hours=1),
        created_at=now,
    )

    assert await repository.add_night_request(request) is True
    sql = str(captured[0].compile(dialect=DIALECT))
    assert (
        "ON CONFLICT (client_id, workstation_id, start_at) "
        "WHERE status = 'pending' DO NOTHING "
        "RETURNING reservation_night_requests.id"
    ) in sql
