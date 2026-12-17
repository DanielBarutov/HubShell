import asyncio
import datetime as dt
import os
import uuid

import jwt
import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from gameclub_backend.modules.auth.infrastructure.bot_jwt import BotAccessTokens
from gameclub_backend.modules.billing.infrastructure.memory import InMemoryChargeRepository
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.sessions.infrastructure.memory import InMemorySessionRepository
from gameclub_backend.modules.workstations.domain import WorkstationSessionMode
from test_bot_auth import (
    BOT,
    OTHER,
    PASSWORD,
    SIGNING,
    account,
    api,
    integration_settings,
    login,
    pair,
    settings,
)

ME = "/api/bot/v1/me"
ROUTES = ("balance", "visits")
START = dt.datetime(2025, 6, 1, 13, tzinfo=dt.timezone(dt.timedelta(hours=3)))


def credentials(token, bot=BOT):
    return {"X-Bot-Token": bot, "Authorization": f"Bearer {token}"}


def assert_status(response, status):
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


async def unexpected_read(*args, **kwargs):
    pytest.fail("Запрос дошёл до чтения недоступных данных кабинета")


@pytest.fixture
def local_config(tmp_path):
    return settings(postgres_dsn=None, redis_url=f"unix://{tmp_path / 'unused.sock'}")


@pytest.fixture
def allowed_quota(monkeypatch):
    async def allow(*args):
        return 0

    monkeypatch.setattr(Redis, "eval", allow)


def issue(config, client_id):
    return BotAccessTokens(config).issue(client_id, next(iter(config.bot_auth_tokens)))


@pytest.mark.api
async def test_account_requires_https_and_documents_both_credentials(local_config):
    """По HTTP кабинет закрыт, а OpenAPI требует обе учётки одновременно."""
    headers = {**credentials(issue(local_config, uuid.UUID(int=1))), "X-Forwarded-Proto": "https"}
    async with api(local_config, scheme="http") as (_, client):
        response = await client.get("/openapi.json")
        response.raise_for_status()
        schema = response.json()
        schemes = schema["components"]["securitySchemes"]
        assert schemes["BotAuthToken"]["name"] == "X-Bot-Token"
        assert schemes["BotClientAccess"]["scheme"] == "bearer"
        for route in ROUTES:
            path = f"{ME}/{route}"
            assert schema["paths"][path]["get"]["security"] == [
                {"BotAuthToken": [], "BotClientAccess": []}
            ]
            assert_status(await client.get(path, headers=headers), 403)


@pytest.mark.api
async def test_account_rejects_missing_or_invalid_credentials_before_reading(
    local_config, monkeypatch
):
    """Один токен, чужой бот, неверная подпись, срок или аудитория дают 401 без чтения."""
    valid = issue(local_config, uuid.UUID(int=1))
    claims = jwt.decode(valid, options={"verify_signature": False})
    expired = {**claims, "iat": 946_684_800, "exp": 946_685_100}
    cases = (
        {"X-Bot-Token": BOT},
        {"Authorization": f"Bearer {valid}"},
        credentials(valid, OTHER),
        credentials(jwt.encode(claims, "synthetic-different-signing-key-not-used-by-app")),
        credentials(jwt.encode(expired, SIGNING)),
        credentials(jwt.encode({**claims, "aud": "gameclub-clients"}, SIGNING)),
    )
    monkeypatch.setattr(Redis, "eval", unexpected_read)
    monkeypatch.setattr(InMemoryClientRepository, "get", unexpected_read)
    async with api(local_config) as (_, client):
        for route in ROUTES:
            for headers in cases:
                body = assert_status(await client.get(f"{ME}/{route}", headers=headers), 401)
                assert body.keys() == {"detail"}


@pytest.mark.api
@pytest.mark.usefixtures("allowed_quota")
async def test_account_rejects_uuid_override_and_invalid_pagination(local_config, monkeypatch):
    """Чужой UUID, неверный курсор и лимит вне диапазона отклоняются без чтения данных."""
    headers = credentials(issue(local_config, uuid.UUID(int=1)))
    monkeypatch.setattr(InMemoryClientRepository, "get", unexpected_read)
    async with api(local_config) as (_, client):
        for route, params in (
            ("balance", {"client_id": str(uuid.UUID(int=2))}),
            ("visits", {"client_id": str(uuid.UUID(int=2))}),
            ("visits", {"cursor": "not-a-visit-cursor"}),
            ("visits", {"limit": 0}),
            ("visits", {"limit": 101}),
        ):
            result = await client.get(f"{ME}/{route}", headers=headers, params=params)
            assert assert_status(result, 422) == {"detail": "Invalid query parameters"}


@pytest.mark.api
@pytest.mark.usefixtures("allowed_quota")
@pytest.mark.parametrize("state", ["blocked", "reset", "deleted"])
async def test_disabled_account_rejects_existing_access_without_reading_visits(
    local_config, monkeypatch, state
):
    """Блокировка, сброс пароля и удаление останавливают ранее выданный доступ до чтения визитов."""
    monkeypatch.setattr(InMemorySessionRepository, "list_completed_visits", unexpected_read)
    monkeypatch.setattr(InMemoryChargeRepository, "read_charge_amounts", unexpected_read)
    async with api(local_config) as (app, client):
        clients = app.state.clients
        player = await clients.register_portal("Cabinet player", "79991230011", PASSWORD)
        headers = credentials(issue(local_config, player.id))
        assert_status(await client.get(f"{ME}/balance", headers=headers), 200)
        if state == "blocked":
            await clients.delete(player.id)  # Продуктовое удаление оставляет блокировку.
        elif state == "reset":
            await clients.reset_password(player.id)
        else:
            await clients._repository.delete(player.id)  # Физически отсутствующая запись.
        for route in ROUTES:
            assert assert_status(await client.get(f"{ME}/{route}", headers=headers), 401) == {
                "detail": "Invalid bot access token"
            }


@pytest.mark.api
async def test_account_fails_closed_before_reading_when_redis_stalls(local_config, monkeypatch):
    """Зависание Redis приводит к 503 в ограниченный срок, до чтения кабинета."""
    entered = asyncio.Event()

    async def stalled_eval(*args):
        entered.set()
        await asyncio.Future()

    monkeypatch.setattr(Redis, "eval", stalled_eval)
    monkeypatch.setattr(InMemoryClientRepository, "get", unexpected_read)
    headers = credentials(issue(local_config, uuid.UUID(int=1)))
    async with api(local_config) as (_, client):
        for route in ROUTES:
            entered.clear()
            result = await asyncio.wait_for(client.get(f"{ME}/{route}", headers=headers), 3)
            assert entered.is_set()
            assert assert_status(result, 503) == {"detail": "Bot account temporarily unavailable"}


@pytest.fixture
async def postgres_account_api():
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    redis = os.getenv("GAMECLUB_TEST_REDIS_URL")
    if not dsn or not redis:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN and GAMECLUB_TEST_REDIS_URL for bot account")
    async with api(integration_settings(dsn, redis)) as (app, client):
        async with account(app) as first, account(app) as second:
            headers = []
            for player, bot in ((first, BOT), (second, OTHER)):
                token = pair(await login(client, player.nickname, bot=bot))["access_token"]
                headers.append(credentials(token, bot))
            yield app.state, client, (first.id, second.id), headers


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_balance_returns_own_signed_cents_and_utc_read_time(postgres_account_api):
    """Два бота видят баланс только своего клиента: знаковые копейки в RUB без бонусов."""
    state, client, ids, headers = postgres_account_api
    amounts = (-123, 456)
    async with state.resources.engine.begin() as conn:
        await conn.execute(
            text("UPDATE clients SET balance_cents = :amount, balance_bonus = 913 WHERE id = :id"),
            [{"id": player, "amount": amount} for player, amount in zip(ids, amounts, strict=True)],
        )
    for own, amount in zip(headers, amounts, strict=True):
        before = dt.datetime.now(dt.UTC)
        payload = assert_status(await client.get(f"{ME}/balance", headers=own), 200)
        after = dt.datetime.now(dt.UTC)
        as_of = dt.datetime.fromisoformat(payload.pop("as_of"))
        assert as_of.utcoffset() == dt.timedelta(0)
        assert before <= as_of <= after
        assert type(payload["balance_cents"]) is int
        assert payload == {"balance_cents": amount, "currency": "RUB"}


async def add_visit(conn, place, player, session, start=START, minutes=30, status="completed"):
    await conn.execute(
        text("""
            INSERT INTO gaming_sessions
                (id, workstation_id, client_id, status, started_at, ended_at, source, created_by,
                 created_at, tariff_quantity, login_grant_minutes)
            VALUES
                (:session, :place, :player, :status, :start, :end, 'operator', 'test', :start, 1, 0)
        """),
        {
            "session": session,
            "place": place,
            "player": player,
            "status": status,
            "start": start,
            "end": start + dt.timedelta(minutes=minutes) if minutes is not None else None,
        },
    )


async def save_zero_charge(conn, player, session):
    operation = uuid.uuid4()
    await conn.execute(
        text("""
            INSERT INTO balance_operations
                (id, client_id, amount_cents, bonus_amount, reason, actor_id, idempotency_key,
                 created_at, operation_type, payment_parts)
            VALUES (:operation, :player, 0, 0, 'Test', 'operator', :key, :start, 'debit', '[]')
        """),
        {"operation": operation, "player": player, "key": str(operation), "start": START},
    )
    await conn.execute(
        text("""
            INSERT INTO session_charges
                (id, session_id, client_id, balance_operation_id, tariff_id, duration_minutes,
                 amount_cents, amount_before_discount_cents, discount_amount_cents,
                 discount_percent_bps, charged_by, idempotency_key, created_at)
            VALUES (:id, :session, :player, :operation, :tariff, 10, 0, 300, 300, 10000,
                    'operator', :key, :start)
        """),
        {
            "id": uuid.uuid4(),
            "session": session,
            "player": player,
            "operation": operation,
            "tariff": uuid.uuid4(),
            "key": str(session),
            "start": START,
        },
    )


def visit_data(minutes, start=START, amount=None):
    return {
        "started_at": start,
        "ended_at": start + dt.timedelta(minutes=minutes),
        "amount_cents": amount,
        "zone": None,
    }


def visit_page(response):
    page = assert_status(response, 200)
    for visit in page["items"]:
        for field in ("started_at", "ended_at"):
            visit[field] = dt.datetime.fromisoformat(visit[field])
            assert visit[field].utcoffset() == dt.timedelta(0)
        assert visit["amount_cents"] is None or type(visit["amount_cents"]) is int
    return page


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_completed_visits_keep_cursor_order_when_a_new_visit_arrives(postgres_account_api):
    """Курсор не сдвигается при вставке; видны только свои визиты, нулевой расчёт не теряется."""
    state, client, (first, second), (own, other) = postgres_account_api
    engine = state.resources.engine
    group = await state.workstation_groups.save(uuid.uuid4().hex, "Текущая зона", "standard")
    place = await state.workstations.register(
        group.id, "Test PC", group_id=group.id, session_mode=WorkstationSessionMode.LOCAL_LEDGER
    )
    base = uuid.uuid4().int & ~0xFF
    low, high = uuid.UUID(int=base + 1), uuid.UUID(int=base + 2)
    later = START + dt.timedelta(days=1)
    try:
        async with engine.begin() as conn:
            await add_visit(conn, place.id, first, low, minutes=20)
            await add_visit(conn, place.id, first, high, minutes=10)
            await add_visit(conn, place.id, second, uuid.uuid4(), minutes=40)
            await add_visit(conn, place.id, first, uuid.uuid4(), later, minutes=50, status="active")
            await add_visit(conn, place.id, first, uuid.uuid4(), later, minutes=None)
            await save_zero_charge(conn, first, high)

        page = visit_page(await client.get(f"{ME}/visits", headers=own, params={"limit": 1}))
        assert page["items"] == [visit_data(10, amount=0)]
        cursor = page["next_cursor"]
        assert cursor

        async with engine.begin() as conn:
            await add_visit(conn, place.id, first, uuid.uuid4(), later)
        continued = await client.get(
            f"{ME}/visits", headers=own, params={"limit": 1, "cursor": cursor}
        )
        assert visit_page(continued) == {"items": [visit_data(20)], "next_cursor": None}

        fresh = await client.get(f"{ME}/visits", headers=own)
        assert visit_page(fresh) == {
            "items": [visit_data(30, later), visit_data(10, amount=0), visit_data(20)],
            "next_cursor": None,
        }
        theirs = await client.get(f"{ME}/visits", headers=other)
        assert visit_page(theirs) == {"items": [visit_data(40)], "next_cursor": None}
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM session_charges WHERE client_id = :id"), {"id": first}
            )
            await conn.execute(
                text("DELETE FROM balance_operations WHERE client_id = :id"), {"id": first}
            )
            await conn.execute(
                text("DELETE FROM gaming_sessions WHERE workstation_id = :id"), {"id": place.id}
            )
            await conn.execute(text("DELETE FROM workstations WHERE id = :id"), {"id": place.id})
        await state.workstation_groups.delete(group.id)
