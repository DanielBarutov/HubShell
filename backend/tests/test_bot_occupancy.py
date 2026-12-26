import asyncio
import datetime as dt
import json
import os
import subprocess
import sys
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from gameclub_backend.config import Settings
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.infrastructure.rate_limit import FixedWindowRateLimit
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.bot_api import http as bot_http
from gameclub_backend.modules.bot_api.occupancy import OccupancyReader
from gameclub_backend.modules.workstations.domain import WorkstationSessionMode
from gameclub_backend.presentation.http.app import create_app

PATH = "/api/bot/v1/occupancy"
BOT = "hsbot_" + "A" * 43
OTHER_BOT = "hsbot_" + "B" * 43
BOOTSTRAP = "hsbot_" + "C" * 43
JWT_SECRET = "test-secret-with-at-least-32-bytes-long"
NOW = dt.datetime(2026, 12, 16, 12, tzinfo=dt.UTC)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def running_app(*, peer="192.0.2.1", **settings):
    app = create_app(Settings(_env_file=None, **settings))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(peer, 12345)), base_url="http://test"
        ) as client,
    ):
        yield app, client


@pytest.mark.api
async def test_bot_occupancy_empty_env_values_keep_the_api_closed(monkeypatch):
    """Пустые значения из Compose считаются незаданными и не ломают запуск."""
    for name in (
        "GAMECLUB_BOT_OCCUPANCY_TOKENS",
        "GAMECLUB_BOT_AUTH_TOKENS",
        "GAMECLUB_BOT_AUTH_JWT_SECRET",
        "GAMECLUB_BOT_MAX_STAFF_TOKEN",
        "GAMECLUB_BOT_MAX_STAFF_CHAT_ID",
        "GAMECLUB_BOT_MAX_STAFF_USER_IDS",
    ):
        monkeypatch.setenv(name, "")
    settings = Settings(_env_file=None)
    assert settings.bot_occupancy_tokens == {}
    assert settings.bot_auth_tokens == {}
    assert settings.bot_auth_jwt_secret is None
    assert settings.bot_max_staff_token is None
    assert settings.bot_max_staff_chat_id is None
    assert settings.bot_max_staff_user_ids == frozenset()
    async with running_app() as (_, client):
        assert (await client.get(PATH, headers=bearer(BOT))).status_code == 401


@pytest.mark.api
async def test_bot_occupancy_requires_its_own_configured_bearer(monkeypatch):
    """Без отдельной учётки снимок закрыт; токен бота работает без входа клиента."""
    monkeypatch.delenv("GAMECLUB_BOT_OCCUPANCY_TOKENS", raising=False)
    async with running_app() as (_, client):
        assert (await client.get(PATH, headers=bearer(BOT))).status_code == 401

    monkeypatch.setenv("GAMECLUB_BOT_OCCUPANCY_TOKENS", json.dumps({"telegram:test": BOT}))
    async with running_app(jwt_secret=JWT_SECRET, device_bootstrap_token=BOOTSTRAP) as (
        app,
        client,
    ):
        jwt = JwtTokenService(app.state.settings)
        operator, device, player = (
            jwt.issue_access_token(Principal(kind, kind, frozenset(), frozenset({"*"})))[0]
            for kind in (SubjectType.OPERATOR, SubjectType.DEVICE, SubjectType.CLIENT)
        )
        for headers in (
            {},
            bearer(OTHER_BOT),
            bearer(BOOTSTRAP),
            bearer(operator),
            bearer(device),
            bearer(player),
        ):
            rejected = await client.get(PATH, headers=headers)
            assert rejected.status_code == 401
            assert rejected.headers["WWW-Authenticate"] == "Bearer"

        assert (await client.get(PATH, headers=bearer(BOT))).status_code == 200
        assert (await client.get("/api/v1/workstations", headers=bearer(BOT))).status_code == 401


@pytest.mark.parametrize(
    "tokens",
    [
        pytest.param({"telegram:test": BOT, "vk:test": BOT}, id="duplicate-token"),
        pytest.param({"telegram:test": BOOTSTRAP}, id="device-bootstrap-token"),
        pytest.param({"telegram:test": "short"}, id="invalid-token-format"),
        pytest.param({"unknown:test": BOT}, id="unknown-platform"),
    ],
)
def test_bot_occupancy_refuses_invalid_configuration(monkeypatch, tokens):
    """Некорректная или неоднозначная конфигурация учёток не запускает API."""
    monkeypatch.setenv("GAMECLUB_BOT_OCCUPANCY_TOKENS", json.dumps(tokens))
    with pytest.raises(ValueError, match="GAMECLUB_BOT_OCCUPANCY_TOKENS"):
        create_app(Settings(_env_file=None, device_bootstrap_token=BOOTSTRAP))


@pytest.mark.parametrize(
    "raw_value",
    [
        pytest.param('{"telegram:test":"{token}"', id="malformed-json"),
        pytest.param('["{token}"]', id="not-an-object"),
        pytest.param('{"telegram:test":["{token}"]}', id="non-string-token"),
    ],
)
def test_bot_occupancy_startup_does_not_log_invalid_token_input(tmp_path, raw_value):
    """Запуск с неверным JSON или формой учёток прерывается без вывода значения."""
    project_source = Path(__file__).resolve().parents[1] / "src"
    value = raw_value.replace("{token}", BOT)
    result = subprocess.run(
        [sys.executable, "-c", "import gameclub_backend.presentation.http.app"],
        cwd=tmp_path,
        env={"PYTHONPATH": str(project_source), "GAMECLUB_BOT_OCCUPANCY_TOKENS": value},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    diagnostic = result.stdout + result.stderr
    assert result.returncode != 0
    assert "GAMECLUB_BOT_OCCUPANCY_TOKENS" in diagnostic
    assert BOT not in diagnostic


@pytest.mark.api
@pytest.mark.parametrize("configured_redis", [False, True], ids=["absent", "unreachable"])
async def test_bot_occupancy_fails_closed_without_a_working_quota(configured_redis, tmp_path):
    """Вне dev запрос с верным токеном получает 503, если лимит нельзя проверить."""
    url = f"unix://{tmp_path / 'absent.sock'}" if configured_redis else None
    async with running_app(
        environment="test", redis_url=url, bot_occupancy_tokens={"telegram:test": BOT}
    ) as (_, client):
        result = await client.get(PATH, headers=bearer(BOT))
        assert result.status_code == 503
        assert "places" not in result.json()


@pytest.mark.api
async def test_bot_occupancy_times_out_without_reading_when_limiter_hangs(monkeypatch, tmp_path):
    """Зависший лимитер приводит к 503 в ограниченный срок, до чтения занятости."""
    entered = asyncio.Event()
    never_ready = asyncio.Event()

    async def stalled_reserve(self, subject):
        entered.set()
        await never_ready.wait()

    async def unexpected_read(self, as_of):
        pytest.fail("Занятость прочитана без подтверждения лимита")

    monkeypatch.setattr(FixedWindowRateLimit, "reserve", stalled_reserve)
    monkeypatch.setattr(OccupancyReader, "read", unexpected_read)
    async with running_app(
        environment="test",
        redis_url=f"unix://{tmp_path / 'unused.sock'}",
        bot_occupancy_tokens={"telegram:test": BOT},
    ) as (_, client):
        # Запас сверх серверной секунды нужен только для планировщика CI.
        result = await asyncio.wait_for(client.get(PATH, headers=bearer(BOT)), timeout=3)
        assert entered.is_set()
        assert result.status_code == 503


@pytest.mark.integration
@pytest.mark.redis
async def test_bot_quota_is_shared_across_apps_and_isolated_between_accounts():
    """Запросы бота с разных IP расходуют общую квоту; другая учётка не получает 429."""
    url = os.getenv("GAMECLUB_TEST_REDIS_URL")
    if not url:
        pytest.skip("Set GAMECLUB_TEST_REDIS_URL for a shared occupancy quota")
    run = uuid.uuid4().hex
    settings = {
        "environment": "test",
        "redis_url": url,
        "bot_occupancy_tokens": {f"telegram:{run}-a": BOT, f"telegram:{run}-b": OTHER_BOT},
    }
    async with (
        running_app(**settings) as (_, first),
        running_app(peer="192.0.2.2", **settings) as (_, second),
    ):
        for i in range(60):
            instance = first if i % 2 == 0 else second
            assert (await instance.get(PATH, headers=bearer(BOT))).status_code == 200
        too_many = await second.get(PATH, headers=bearer(BOT))
        assert too_many.status_code == 429
        assert 1 <= int(too_many.headers["Retry-After"]) <= 60
        assert (await first.get(PATH, headers=bearer(OTHER_BOT))).status_code == 200


@pytest.fixture(
    params=[
        pytest.param("memory", marks=pytest.mark.api),
        pytest.param("postgres", marks=[pytest.mark.integration, pytest.mark.postgres]),
    ]
)
async def occupancy(request, monkeypatch):
    """Фиксирует время и удаляет только записи этого теста из PostgreSQL."""
    dsn = None
    if request.param == "postgres":
        dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN for real occupancy adapters")

    clock = SimpleNamespace(now=lambda tz=dt.UTC: clock.current.astimezone(tz), current=NOW)
    monkeypatch.setattr(bot_http, "datetime", SimpleNamespace(datetime=clock, UTC=dt.UTC))
    async with running_app(postgres_dsn=dsn, bot_occupancy_tokens={"telegram:test": BOT}) as (
        app,
        client,
    ):
        for service in (
            app.state.workstations,
            app.state.reservations,
            app.state.sessions,
            app.state.guest_payments,
            app.state.xbox,
        ):
            monkeypatch.setattr(service, "_clock", clock)
        prefix = f"bot-test-{uuid.uuid4().hex[:12]}"
        try:
            yield app.state, client, clock, prefix
        finally:
            if dsn:
                await clear_test_occupancy(app.state.resources.engine, prefix)


async def clear_test_occupancy(engine, prefix):
    async with engine.begin() as connection:
        places = "SELECT id FROM workstations WHERE name LIKE :prefix"
        for statement in (
            "DELETE FROM audit_events WHERE request_id LIKE :prefix",
            "DELETE FROM audit_events WHERE request_id IN ("
            "SELECT 'xbox-stop:' || id FROM gaming_sessions WHERE workstation_id IN "
            f"({places}))",
            f"DELETE FROM guest_session_payments WHERE workstation_id IN ({places})",
            f"DELETE FROM gaming_sessions WHERE workstation_id IN ({places})",
            "DELETE FROM reservations WHERE created_by LIKE :prefix",
            "DELETE FROM tariffs WHERE name LIKE :prefix",
            "DELETE FROM workstations WHERE name LIKE :prefix",
        ):
            await connection.execute(text(statement), {"prefix": prefix + "%"})


async def read_occupancy(client, at):
    result = await client.get(PATH, headers=bearer(BOT))
    assert result.status_code == 200, result.text
    assert result.headers["Cache-Control"] == "no-store"
    payload = result.json()
    assert payload.keys() == {"as_of", "counts", "places"}
    assert dt.datetime.fromisoformat(payload["as_of"]) == at
    assert payload["counts"].keys() == {"pc", "xbox"}
    for equipment, counts in payload["counts"].items():
        by_status = Counter(
            place["status"] for place in payload["places"] if place["equipment_type"] == equipment
        )
        assert counts == {
            status: by_status[status] for status in ("free", "occupied", "unavailable")
        }
    for place in payload["places"]:
        assert place.keys() == {"name", "zone", "equipment_type", "status", "estimated_release_at"}
        assert place["equipment_type"] in {"pc", "xbox"}
        assert place["status"] in {"free", "occupied", "unavailable"}
        if place["status"] != "occupied":
            assert place["estimated_release_at"] is None
    return {place["name"]: place for place in payload["places"]}


async def test_occupancy_keeps_offline_session_and_protects_pc_from_exactly_50_minutes(occupancy):
    """Потеря связи не освобождает сессию; защита брони начинается ровно за 50 минут."""
    services, client, clock, prefix = occupancy
    desks = services.workstations

    async def pc(label, group_id=None):
        return await desks.register(
            f"{prefix}-device-{label}",
            f"{prefix} {label}",
            group_id=group_id,
            session_mode=WorkstationSessionMode.LOCAL_LEDGER,
        )

    playing = await pc("active")
    offline = await pc("offline")
    archived = await pc("archived")
    reserved = await pc("reserved", "vip")
    for station in (playing, offline, reserved):
        await desks.heartbeat(station.device_id, client_version="bot-test-private-version")
    await desks.archive(archived.id)

    await services.sessions.start(
        playing.id, created_by=prefix, guest_name="Private player", source="guest_local_ledger"
    )
    starts = NOW + dt.timedelta(minutes=53)
    await services.reservations.create(
        [reserved.id],
        starts,
        starts + dt.timedelta(hours=1),
        created_by=prefix,
        guest_name="Private reservation",
    )
    clock.current = NOW + dt.timedelta(minutes=3) - dt.timedelta.resolution
    await desks.heartbeat(reserved.device_id)

    before = await read_occupancy(client, clock.current)
    assert before[reserved.name]["status"] == "free"
    clock.current += dt.timedelta.resolution
    places = await read_occupancy(client, clock.current)
    assert archived.name not in places
    assert places[offline.name]["status"] == "unavailable"
    assert places[reserved.name]["status"] == "unavailable"
    assert places[reserved.name]["zone"] == "VIP-зона"
    occupied = places[playing.name]
    assert occupied["equipment_type"] == "pc"
    assert occupied["status"] == "occupied"
    assert occupied["estimated_release_at"] is None


async def test_occupancy_shows_xbox_extension_and_drops_stale_release_time(occupancy):
    """Xbox без heartbeat свободен; продление меняет срок, истечение убирает его."""
    services, client, clock, prefix = occupancy
    xbox = await services.workstations.register(
        None, f"{prefix} Xbox", equipment_type=EquipmentType.XBOX
    )
    tariff = await services.catalog.create_tariff(
        f"{prefix} Xbox hour",
        group_id=None,
        duration_minutes=60,
        price_cents=10000,
        valid_from=NOW - dt.timedelta(days=1),
        valid_to=None,
        equipment_type=EquipmentType.XBOX,
    )

    async def place():
        return (await read_occupancy(client, clock.current))[xbox.name]

    free = await place()
    assert free["equipment_type"] == "xbox"
    assert free["status"] == "free"
    sale = {
        "workstation_id": xbox.id,
        "tariff_id": tariff.id,
        "actor_id": "operator",
        "payment_parts": [{"method": "transfer", "amount_cents": 10000}],
    }
    await services.xbox.sell(**sale, idempotency_key=f"{prefix}-sale")
    initial = await place()
    assert initial["status"] == "occupied"
    assert dt.datetime.fromisoformat(initial["estimated_release_at"]) == NOW + dt.timedelta(hours=1)
    (session,) = await services.sessions.list(workstation_id=xbox.id, active_only=True)
    await services.xbox.sell(**sale, session_id=session.id, idempotency_key=f"{prefix}-extension")
    deadline = NOW + dt.timedelta(hours=2)
    extended = await place()
    assert extended["status"] == "occupied"
    assert dt.datetime.fromisoformat(extended["estimated_release_at"]) == deadline

    clock.current = deadline
    stale = await place()
    assert stale["status"] == "occupied"
    assert stale["estimated_release_at"] is None
    await services.xbox.expire()
    assert (await place())["status"] == "free"
