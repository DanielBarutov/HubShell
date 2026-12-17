import asyncio
import datetime as dt
import json
import logging
import os
import shutil
import subprocess
import sys
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import httpx
import jwt
import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError
from sqlalchemy import text

from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.infrastructure.bot_jwt import BotAccessTokens
from gameclub_backend.modules.auth.infrastructure.jwt import InvalidTokenError
from gameclub_backend.modules.clients.infrastructure.postgres import PostgresClientRepository
from gameclub_backend.presentation.http.app import create_app

AUTH = "/api/bot/v1/auth"
BOT = "hsbot_auth_" + "A" * 43
OTHER = "hsbot_auth_" + "B" * 43
OCCUPANCY = "hsbot_" + "C" * 43
SIGNING = "synthetic-bot-signing-key-only-for-tests"
PASSWORD = "synthetic-client-password"
OPERATOR_PASSWORD = "synthetic-operator-password"


def settings(**overrides):
    return Settings(
        _env_file=None,
        jwt_secret="synthetic-operator-jwt-key-only-for-tests",
        dev_operator_username="operator",
        dev_operator_password=OPERATOR_PASSWORD,
        bot_auth_tokens={"telegram:auth-test": BOT, "vk:auth-test": OTHER},
        bot_auth_jwt_secret=SIGNING,
        bot_occupancy_tokens={"telegram:auth-test": OCCUPANCY},
        **overrides,
    )


@asynccontextmanager
async def api(config, *, scheme="https", peer="192.0.2.1"):
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url=f"{scheme}://test",
            transport=httpx.ASGITransport(app=app, client=(peer, 12345)),
            trust_env=False,
        ) as client,
    ):
        yield app, client


async def login(client, identifier, *, password=PASSWORD, bot=BOT):
    return await client.post(
        f"{AUTH}/login",
        headers={"X-Bot-Token": bot},
        json={"identifier": identifier, "password": password},
    )


async def session(client, action, token, *, bot=BOT):
    return await client.post(
        f"{AUTH}/{action}", headers={"X-Bot-Token": bot}, json={"refresh_token": token}
    )


def pair(response):
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    payload = response.json()
    assert payload["expires_in"] == 300
    assert payload["token_type"] == "Bearer"
    assert payload["access_token"] and payload["refresh_token"]
    return payload


@pytest.mark.api
async def test_auth_requires_https_scheme_on_every_route():
    """По HTTP все три операции закрыты, даже если в запросе указан заголовок прокси."""
    async with api(settings(), scheme="http") as (_, client):
        for action in ("login", "refresh", "logout"):
            result = await client.post(
                f"{AUTH}/{action}", headers={"X-Forwarded-Proto": "https", "X-Bot-Token": BOT}
            )
            assert result.status_code == 403
            assert result.headers["Cache-Control"] == "no-store"


@pytest.mark.api
async def test_login_accepts_only_the_dedicated_bot_header():
    """Отсутствие сервисного заголовка, Bearer и учётка занятости дают одинаковый отказ."""
    async with api(settings()) as (_, client):
        operator_response = await client.post(
            "/api/v1/auth/token", json={"username": "operator", "password": OPERATOR_PASSWORD}
        )
        assert operator_response.status_code == 200
        operator = operator_response.json()["access_token"]
        for headers in (
            {},
            {"Authorization": f"Bearer {BOT}"},
            {"Authorization": f"Bearer {operator}"},
            {"X-Bot-Token": OCCUPANCY},
            {"X-Bot-Token": operator},
        ):
            result = await client.post(
                f"{AUTH}/login",
                headers=headers,
                json={"identifier": "Player", "password": PASSWORD},
            )
            assert result.status_code == 401
            assert result.json() == {"detail": "Invalid bot credentials"}


@pytest.mark.api
@pytest.mark.parametrize("redis_failure", ["not-configured", "no-listener", "timeout"])
async def test_login_fails_closed_when_redis_cannot_admit_request(
    redis_failure, tmp_path, monkeypatch, caplog
):
    """Без Redis, при отказе и при зависании лимитера вход не выдаёт токены или секреты."""
    entered = asyncio.Event()

    async def stalled_eval(*args):
        entered.set()
        await asyncio.Future()

    if redis_failure == "timeout":
        monkeypatch.setattr(Redis, "eval", stalled_eval)
    url = None if redis_failure == "not-configured" else f"unix://{tmp_path / 'unused.sock'}"
    with caplog.at_level(logging.INFO):
        async with api(settings(redis_url=url)) as (app, client):
            account = await app.state.clients.register_portal(
                "Auth Player", "79991230000", PASSWORD
            )
            result = await asyncio.wait_for(login(client, account.nickname), 3)

    if redis_failure == "timeout":
        assert entered.is_set()
    assert result.status_code == 503
    assert result.json() == {"detail": "Bot authentication temporarily unavailable"}
    assert result.headers["Cache-Control"] == "no-store"
    for secret in (PASSWORD, BOT, SIGNING):
        assert secret not in result.text
        assert secret not in caplog.text


@pytest.mark.api
async def test_invalid_bodies_do_not_reflect_credentials(caplog, tmp_path):
    """Синтаксически неверный JSON и неверный DTO не отражают пароль или токен."""
    async with api(settings(redis_url=f"unix://{tmp_path / 'unused.sock'}")) as (_, client):
        with caplog.at_level(logging.INFO):
            for action, content, secret in (
                ("login", f'{{"password":"{PASSWORD}"', PASSWORD),
                ("refresh", json.dumps({"refresh_token": PASSWORD}), PASSWORD),
            ):
                result = await client.post(
                    f"{AUTH}/{action}",
                    headers={"X-Bot-Token": BOT, "Content-Type": "application/json"},
                    content=content,
                )
                assert result.status_code == 422
                assert result.json() == {"detail": "Invalid request body"}
                assert result.headers["Cache-Control"] == "no-store"
                for value in (secret, BOT):
                    assert value not in result.text
                    assert value not in caplog.text


@pytest.mark.parametrize(
    ("name", "value", "secret"),
    [
        ("GAMECLUB_BOT_AUTH_TOKENS", f'{{"telegram:test":"{BOT}"', BOT),
        ("GAMECLUB_BOT_AUTH_TOKENS", json.dumps({"twitter:test": BOT}), BOT),
        ("GAMECLUB_BOT_AUTH_JWT_SECRET", "synthetic-too-short-key", "synthetic-too-short-key"),
    ],
)
def test_invalid_config_stops_startup_without_printing_secret(tmp_path, name, value, secret):
    """Ошибка конфигурации прерывает запуск, не отобразив секрет в stdout или stderr."""
    env = {
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "GAMECLUB_BOT_AUTH_TOKENS": json.dumps({"telegram:test": BOT}),
        "GAMECLUB_BOT_AUTH_JWT_SECRET": SIGNING,
        name: value,
    }
    result = subprocess.run(
        [sys.executable, "-c", "import gameclub_backend.presentation.http.app"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode != 0
    assert name in result.stderr
    assert secret not in result.stdout + result.stderr


@pytest.fixture
def postgres_dsn():
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to an isolated migrated PostgreSQL")
    return dsn


@pytest.fixture
def shared_settings(postgres_dsn):
    url = os.getenv("GAMECLUB_TEST_REDIS_URL")
    if not url:
        pytest.skip("Set GAMECLUB_TEST_REDIS_URL to an isolated Redis")
    return integration_settings(postgres_dsn, url)


def integration_settings(dsn, url):
    run = uuid.uuid4().hex
    return Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=dsn,
        redis_url=url,
        bot_auth_tokens={f"telegram:{run}": BOT, f"vk:{run}": OTHER},
        bot_auth_jwt_secret=SIGNING,
    )


@asynccontextmanager
async def account(app):
    suffix = uuid.uuid4()
    client = await app.state.clients.register_portal(
        f"Auth {suffix.hex[:12]}", f"79{suffix.int % 1_000_000_000:09d}", PASSWORD
    )
    try:
        yield client
    finally:
        async with app.state.resources.engine.begin() as conn:
            await conn.execute(text("DELETE FROM clients WHERE id = :id"), {"id": client.id})


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_existing_account_login_and_uniform_rejections(shared_settings, caplog):
    """Ник и телефон дают токен того же клиента; четыре причины отказа внешне одинаковы."""
    async with api(shared_settings) as (app, client), account(app) as player:
        with caplog.at_level(logging.INFO):
            by_nick = pair(await login(client, player.nickname))
            by_phone = pair(await login(client, f"+{player.phone}"))
            signer = BotAccessTokens(shared_settings)
            bot, other = shared_settings.bot_auth_tokens
            for payload in (by_nick, by_phone):
                access = payload["access_token"]
                claims = jwt.decode(
                    access,
                    SIGNING,
                    algorithms=["HS256"],
                    audience="gameclub-bot-api",
                    issuer=shared_settings.jwt_issuer,
                )
                assert claims["sub"] == str(player.id)
                assert claims["subject_type"] == "bot_client"
                assert claims["bot_id"] == bot
                assert claims["exp"] - claims["iat"] == 300
                assert signer.validate(access, bot) == player.id
                with pytest.raises(InvalidTokenError):
                    signer.validate(access, other)

            unknown = await login(client, "Unknown auth test account")
            wrong = await login(client, player.nickname, password="synthetic-wrong-password")
            await app.state.clients.reset_password(player.id)
            reset = await login(client, player.nickname)
            reset_blank = await login(client, player.nickname, password="")
            windows_reset = await app.state.clients.authenticate_portal(player.nickname, "")
            assert windows_reset.id == player.id
            await app.state.clients.set_portal_password(player.id, PASSWORD)
            await app.state.clients.delete(player.id)
            blocked = await login(client, player.nickname)

        for response in (unknown, wrong, reset, reset_blank, blocked):
            assert response.status_code == 401
            assert response.json() == {"detail": "Invalid client credentials"}
            assert response.headers["Cache-Control"] == "no-store"
        for payload in (by_nick, by_phone):
            assert payload["access_token"] not in caplog.text
            assert payload["refresh_token"] not in caplog.text
        for secret in (PASSWORD, BOT, SIGNING, player.phone):
            assert secret not in caplog.text


def test_access_token_expires_at_exactly_five_minutes(monkeypatch):
    """Access принимается за секунду до конца пяти минут и отклоняется ровно на границе."""
    config = settings()
    signer = BotAccessTokens(config)
    bot = next(iter(config.bot_auth_tokens))
    player = uuid.UUID(int=1)
    issued = dt.datetime(2026, 12, 16, 12, tzinfo=dt.UTC)
    clock = issued

    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz)

    monkeypatch.setattr(dt, "datetime", FrozenDateTime)
    access = signer.issue(player, bot)
    monkeypatch.setattr(jwt.api_jwt, "datetime", FrozenDateTime)
    clock = issued + dt.timedelta(seconds=299)
    assert signer.validate(access, bot) == player
    clock = issued + dt.timedelta(seconds=300)
    with pytest.raises(InvalidTokenError):
        signer.validate(access, bot)


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_refresh_rotates_once_across_apps_and_keeps_absolute_ttl(
    shared_settings, monkeypatch
):
    """При одновременном refresh выигрывает один запрос, исходный срок не сдвигается."""
    async with (
        api(shared_settings) as (app, first),
        api(shared_settings, peer="192.0.2.2") as (_, second),
        account(app) as player,
    ):
        redis = app.state.resources.redis
        sec, micro = await redis.time()
        before = sec * 1000 + micro // 1000
        original = pair(await login(first, player.nickname))["refresh_token"]
        sec, micro = await redis.time()
        after = sec * 1000 + micro // 1000
        bot = next(iter(shared_settings.bot_auth_tokens))
        (key,) = [key async for key in redis.scan_iter(match=f"gameclub:bot:refresh:{bot}:*")]
        deadline = await redis.pexpiretime(key)
        assert before + 2_592_000_000 <= deadline <= after + 2_592_000_000
        assert original not in key
        assert original.split(".")[1] not in await redis.get(key)
        assert (await session(second, "refresh", original, bot=OTHER)).status_code == 401
        assert (await session(second, "logout", original, bot=OTHER)).status_code == 204

        both_identified = asyncio.Barrier(2)
        repo_get = PostgresClientRepository.get

        async def synchronized_get(self, client_id):
            record = await repo_get(self, client_id)
            if client_id == player.id:
                await both_identified.wait()
            return record

        with monkeypatch.context() as patch:
            # Оба запроса должны прочитать текущую сессию до попытки ротации.
            patch.setattr(PostgresClientRepository, "get", synchronized_get)
            results = await asyncio.wait_for(
                asyncio.gather(
                    session(first, "refresh", original), session(second, "refresh", original)
                ),
                timeout=5,
            )

        winner, loser = sorted(results, key=lambda response: response.status_code)
        assert loser.status_code == 401
        replacement = pair(winner)["refresh_token"]
        assert replacement != original
        assert await redis.pexpiretime(key) == deadline
        assert (await session(first, "refresh", original)).status_code == 401
        latest = pair(await session(second, "refresh", replacement))["refresh_token"]
        assert await redis.pexpiretime(key) == deadline
        assert await redis.pexpireat(key, 1)
        assert (await session(first, "refresh", latest)).status_code == 401


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.parametrize("disable", ["reset_password", "delete"])
async def test_refresh_checks_current_account_state(shared_settings, disable):
    """Блокировка или сброс пароля делает ранее выданный refresh непригодным."""
    async with api(shared_settings) as (app, client), account(app) as player:
        original = pair(await login(client, player.nickname))["refresh_token"]
        await getattr(app.state.clients, disable)(player.id)
        result = await session(client, "refresh", original)
        assert result.status_code == 401
        assert result.json() == {"detail": "Invalid refresh token"}


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_bots_share_each_quota_across_apps_but_not_with_other_bots(shared_settings):
    """Два инстанса делят лимиты входа и сессии, вторая учётка сохраняет обе квоты."""
    async with (
        api(shared_settings) as (app, first),
        api(shared_settings, peer="192.0.2.2") as (_, second),
        account(app) as player,
    ):
        token = pair(await login(first, player.nickname))["refresh_token"]
        for i in range(9):
            client = first if i % 2 == 0 else second
            assert (
                await login(client, player.nickname, password="wrong-password")
            ).status_code == 401
        denied = await login(second, player.nickname)
        assert denied.status_code == 429
        assert 1 <= int(denied.headers["Retry-After"]) <= 60

        token = pair(await session(second, "refresh", token))["refresh_token"]
        for i in range(59):
            client = first if i % 2 == 0 else second
            assert (await session(client, "logout", token)).status_code == 204
        denied = await session(second, "refresh", token)
        assert denied.status_code == 429
        assert 1 <= int(denied.headers["Retry-After"]) <= 60
        other = pair(await login(second, player.nickname, bot=OTHER))["refresh_token"]
        assert (await session(first, "logout", other, bot=OTHER)).status_code == 204


@asynccontextmanager
async def persistent_redis(server, directory):
    """Запускает отдельный Redis с AOF только на Unix-сокете и штатно останавливает его."""
    socket = directory / "redis.sock"
    url = f"unix://{socket}"
    process = await asyncio.create_subprocess_exec(
        server,
        "--port",
        "0",
        "--unixsocket",
        str(socket),
        "--unixsocketperm",
        "700",
        "--dir",
        str(directory),
        "--save",
        "",
        "--appendonly",
        "yes",
        "--appendfsync",
        "always",
        stdout=subprocess.DEVNULL,
    )
    try:
        async with Redis.from_url(url, socket_connect_timeout=1) as redis:
            async with asyncio.timeout(5):
                while True:
                    assert process.returncode is None, "Изолированный Redis не запустился"
                    try:
                        if await redis.ping():
                            break
                    except ConnectionError:
                        await asyncio.sleep(0.02)
        yield url
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise
        assert process.returncode == 0


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_logout_revocation_survives_graceful_redis_restart(postgres_dsn, tmp_path_factory):
    """После штатного перезапуска Redis не принимает старые токены, но сохраняет живую сессию."""
    server = os.getenv("GAMECLUB_TEST_REDIS_SERVER") or shutil.which("redis-server")
    if not server:
        pytest.skip("Set GAMECLUB_TEST_REDIS_SERVER to a local redis-server executable")
    directory = tmp_path_factory.mktemp("auth-aof")
    async with AsyncExitStack() as cleanup:
        async with persistent_redis(server, directory) as url:
            config = integration_settings(postgres_dsn, url)
            app, client = await cleanup.enter_async_context(api(config))
            player = await cleanup.enter_async_context(account(app))
            initial = pair(await login(client, player.nickname))["refresh_token"]
            rotated = pair(await session(client, "refresh", initial))
            revoked = rotated["refresh_token"]
            for _ in range(2):
                result = await session(client, "logout", revoked)
                assert result.status_code == 204
                assert not result.content
                assert result.headers["Cache-Control"] == "no-store"
            assert (await session(client, "refresh", revoked)).status_code == 401
            bot = next(iter(config.bot_auth_tokens))
            assert BotAccessTokens(config).validate(rotated["access_token"], bot) == player.id
            live = pair(await login(client, player.nickname))["refresh_token"]

        for action in ("refresh", "logout"):
            result = await asyncio.wait_for(session(client, action, live), 3)
            assert result.status_code == 503
            assert result.json() == {"detail": "Bot authentication temporarily unavailable"}

        async with persistent_redis(server, directory), api(config) as (_, second):
            for token in (initial, revoked):
                result = await session(second, "refresh", token)
                assert result.status_code == 401
                assert result.json() == {"detail": "Invalid refresh token"}
            assert pair(await session(second, "refresh", live))["refresh_token"] != live
