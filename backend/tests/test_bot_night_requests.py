import asyncio
import datetime as dt
import os
import uuid
from hashlib import sha256

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.workstations.domain import WorkstationSessionMode
from test_bot_account import assert_status, credentials, issue
from test_bot_auth import BOT, OTHER, account, api, integration_settings, login, pair, settings
from test_bot_bookings import (
    BASE,
    MIDNIGHT,
    Clock,
    Desk,
    ReservationClock,
    WorkstationClock,
    period,
    reject_event_insert,
)

REQUESTS = "/me/reservation-requests"
STAFF = "/staff/reservation-requests"
STAFF_TOKEN = "hsbot_max_staff_" + "S" * 43
STAFF_HEADERS = {"X-Max-Staff-Token": STAFF_TOKEN}
CHAT, FIRST_USER, SECOND_USER = -900, 101, 102
STAFF_CONFIG = {
    "bot_max_staff_token": STAFF_TOKEN,
    "bot_max_staff_chat_id": CHAT,
    "bot_max_staff_user_ids": [FIRST_USER, SECOND_USER],
}
START = MIDNIGHT.replace(hour=21)
END = MIDNIGHT.replace(hour=8) + dt.timedelta(days=1)
BEFORE = START - dt.timedelta(minutes=1)
FIELDS = {
    "id",
    "workstation_id",
    "workstation_name",
    "zone_id",
    "start",
    "end",
    "created_at",
    "expires_at",
    "status",
    "reservation_id",
    "reason_code",
}


class NightDesk(Desk):
    async def submit(self, key="submit", *, pc=None, start=START, actor=0):
        return await self.post(
            REQUESTS,
            key,
            actor=actor,
            json={"workstation_id": str((pc or self.pcs[0]).id), "start": start.isoformat()},
        )

    async def withdraw(self, request_id, key="withdraw", *, actor=0):
        return await self.post(f"{REQUESTS}/{request_id}/withdraw", key, actor=actor)

    async def queue(self, **params):
        return await self.http.get(BASE + STAFF, headers=STAFF_HEADERS, params=params)

    async def decide(self, request_id, key="decide", *, chat=CHAT, user=FIRST_USER, **body):
        return await self.http.post(
            f"{BASE}{STAFF}/{request_id}/decision",
            headers={**STAFF_HEADERS, "Idempotency-Key": key},
            json={"chat_id": chat, "user_id": user, "decision": "approve", **body},
        )


@pytest.fixture
async def night(monkeypatch):
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    redis_url = os.getenv("GAMECLUB_TEST_REDIS_URL")
    if not dsn or not redis_url:
        pytest.skip("Set disposable GAMECLUB_TEST_POSTGRES_DSN and GAMECLUB_TEST_REDIS_URL")
    clock = Clock(BEFORE)
    monkeypatch.setattr(ReservationClock, "now", lambda _: clock.now.astimezone(dt.UTC))
    monkeypatch.setattr(WorkstationClock, "now", lambda _: clock.now.astimezone(dt.UTC))
    config = integration_settings(dsn, redis_url)
    config = type(config).model_validate({**config.model_dump(), **STAFF_CONFIG})
    zone = f"night-{uuid.uuid4().hex}"
    async with api(config) as (app, http), account(app) as first, account(app) as second:
        headers = [
            credentials(pair(await login(http, player.nickname, bot=bot))["access_token"], bot)
            for player, bot in ((first, BOT), (second, BOT), (first, OTHER))
        ]
        workstations = app.state.workstations
        try:
            pc = await workstations.register(
                f"{zone}-pc", "PC 1", zone, session_mode=WorkstationSessionMode.LOCAL_LEDGER
            )
            xbox = await workstations.register(
                None, "Xbox", zone, equipment_type=EquipmentType.XBOX
            )
            ctx = NightDesk(app, http, config, clock, (first, second), headers, zone, [pc], xbox)
            await ctx.set_time(BEFORE)
            yield ctx
        finally:
            async with app.state.resources.engine.begin() as conn:
                for table in (
                    "reservation_bot_events",
                    "reservation_night_requests",
                    "reservations",
                ):
                    await conn.execute(
                        text(f"DELETE FROM {table} WHERE client_id IN (:one, :two)"),
                        {"one": first.id, "two": second.id},
                    )
                await conn.execute(
                    text("DELETE FROM workstations WHERE group_id = :zone"), {"zone": zone}
                )
            # Квоты служебного контура фиксированы; CI использует одноразовый Redis.
            async with Redis.from_url(redis_url) as redis:
                await redis.delete(
                    "gameclub:bot:max-staff:read:max",
                    "gameclub:bot:max-staff:write:max",
                    f"gameclub:bot:max-staff:user:staff:max:{CHAT}:{FIRST_USER}",
                    f"gameclub:bot:max-staff:user:staff:max:{CHAT}:{SECOND_USER}",
                )


def assert_view(view, status, *, reservation_id=None, reason=None):
    assert view.keys() == FIELDS
    assert (view["status"], view["reservation_id"], view["reason_code"]) == (
        status,
        reservation_id,
        reason,
    )


def assert_resolved(response, current, code="reservation_request_already_resolved"):
    assert assert_status(response, 409) == {"detail": {"code": code, "request": current}}


async def wait_for_blocked_pc(conn, count=1):
    # Ждём фактической блокировки в PostgreSQL, а не угадываем момент по задержке.
    async with asyncio.timeout(5):
        while (
            await conn.scalar(
                text("""
                SELECT count(*) FROM pg_locks waiter
                JOIN pg_locks holder USING (locktype, database, classid, objid, objsubid)
                WHERE holder.pid = pg_backend_pid() AND holder.granted
                  AND holder.locktype = 'advisory' AND NOT waiter.granted
            """)
            )
            < count
        ):
            pass


async def hold_pc(conn, night):
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:resource))"),
        {"resource": f"reservation-resource:{night.pcs[0].id}"},
    )


@pytest.mark.api
async def test_night_routes_require_https_and_separate_credentials():
    """По HTTP маршруты закрыты; клиенту нужны два токена одного бота, MAX — отдельный."""
    config = settings(environment="test", postgres_dsn=None, redis_url=None, **STAFF_CONFIG)
    token = issue(config, uuid.UUID(int=1))
    request_id = str(uuid.UUID(int=2))
    client_routes = (
        ("GET", REQUESTS, {}),
        ("POST", REQUESTS, {"json": {"workstation_id": request_id, "start": START.isoformat()}}),
        ("GET", f"{REQUESTS}/{request_id}", {}),
        ("POST", f"{REQUESTS}/{request_id}/withdraw", {}),
    )
    staff_routes = (
        ("GET", STAFF, {}),
        (
            "POST",
            f"{STAFF}/{request_id}/decision",
            {"json": {"chat_id": CHAT, "user_id": FIRST_USER, "decision": "approve"}},
        ),
    )
    key = {"Idempotency-Key": "auth"}
    async with api(config, scheme="http") as (_, http):
        for routes, auth in ((client_routes, credentials(token)), (staff_routes, STAFF_HEADERS)):
            for method, route, body in routes:
                assert_status(
                    await http.request(method, BASE + route, headers={**auth, **key}, **body), 403
                )
    async with api(config) as (_, http):
        for method, route, body in client_routes:
            for auth in (
                {"X-Bot-Token": BOT},
                {"Authorization": f"Bearer {token}"},
                credentials(token, OTHER),
                STAFF_HEADERS,
            ):
                assert_status(
                    await http.request(method, BASE + route, headers={**auth, **key}, **body), 401
                )
        for method, route, body in staff_routes:
            for auth in (credentials(token), {"X-Max-Staff-Token": BOT}):
                assert_status(
                    await http.request(method, BASE + route, headers={**auth, **key}, **body), 401
                )
    async with api(settings(environment="test", postgres_dsn=None, redis_url=None)) as (_, http):
        assert_status(await http.get(BASE + STAFF, headers=STAFF_HEADERS), 401)


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_pending_night_is_one_pc_crosses_midnight_and_does_not_hold_it(night):
    """В 20:59 заявка на ПК создаётся до 08:00, но не бронирует место; Xbox отклоняется."""
    pc = night.pcs[0]
    assert assert_status(await night.submit("xbox", pc=night.xbox), 409)["detail"] == (
        "workstation_unavailable"
    )
    assert_status(await night.submit("daytime", start=START - dt.timedelta(minutes=1)), 422)
    assert_status(await night.submit("too-far", start=START + dt.timedelta(days=2)), 422)
    pending = assert_status(await night.submit(), 201)
    assert_view(pending, "pending")
    assert (pending["workstation_id"], pending["workstation_name"], pending["zone_id"]) == (
        str(pc.id),
        pc.name,
        night.zone,
    )
    assert dt.datetime.fromisoformat(pending["created_at"]) == BEFORE
    assert pending["start"] == pending["expires_at"] == "2027-01-01T21:00:00+03:00"
    assert pending["end"] == "2027-01-02T08:00:00+03:00"
    assert pending == assert_status(await night.submit(start=START.astimezone(dt.UTC)), 201)
    assert (
        assert_status(await night.submit("submit", start=START + dt.timedelta(days=1)), 409)[
            "detail"
        ]
        == "idempotency_key_conflict"
    )
    assert assert_status(await night.submit("duplicate", actor=2), 409)["detail"] == (
        "night_request_already_pending"
    )
    tomorrow = assert_status(
        await night.submit("tomorrow", start=START + dt.timedelta(days=1)), 201
    )
    assert tomorrow["end"] == "2027-01-03T08:00:00+03:00"
    page = assert_status(await night.queue(status="pending", limit=1), 200)
    tail = assert_status(
        await night.queue(status="pending", limit=1, cursor=page["next_cursor"]), 200
    )
    assert page["items"] + tail["items"] == sorted(
        [pending, tomorrow], key=lambda row: row["id"], reverse=True
    )
    assert tail["next_cursor"] is None
    assert assert_status(await night.get(), 200)["items"] == []
    available = await night.get("/availability", actor=1, zone_id=night.zone, **period(START, END))
    assert [place["id"] for place in assert_status(available, 200)["items"]] == [str(pc.id)]
    assert len(await night.events()) == 2


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_staff_identity_and_customer_isolation_allow_one_audited_approval(night):
    """Чужая заявка скрыта; только разрешённый дежурный создаёт обычную неактивную бронь."""
    pending = assert_status(await night.submit(actor=2), 201)
    request_id = pending["id"]
    path = f"{REQUESTS}/{request_id}"
    unknown = uuid.UUID(int=1)
    assert assert_status(await night.get(REQUESTS, actor=1), 200)["items"] == []
    assert assert_status(await night.get(path, actor=1), 404) == assert_status(
        await night.get(f"{REQUESTS}/{unknown}", actor=1), 404
    )
    assert assert_status(await night.withdraw(request_id, actor=1), 404) == assert_status(
        await night.withdraw(unknown, actor=1), 404
    )
    for chat, user in ((CHAT + 1, FIRST_USER), (CHAT, SECOND_USER + 1)):
        assert_status(await night.decide(request_id, chat=chat, user=user), 403)
    assert assert_status(await night.queue(), 200)["items"] == [pending]
    assert [row["event_type"] for row in await night.events()] == ["night_pending"]
    response = await night.decide(request_id, user=SECOND_USER)
    approved = assert_status(response, 200)
    reservation_id = approved["reservation_id"]
    assert uuid.UUID(reservation_id)
    assert_view(approved, "approved", reservation_id=reservation_id)
    assert assert_status(await night.decide(request_id, user=SECOND_USER), 200) == approved
    changed = await night.decide(
        request_id, user=SECOND_USER, decision="reject", reason_code="declined"
    )
    assert assert_status(changed, 409)["detail"] == "idempotency_key_conflict"
    assert_resolved(await night.decide(request_id, user=FIRST_USER), approved)
    assert assert_status(await night.get(path), 200) == approved
    assert assert_status(await night.queue(), 200)["items"] == []
    (reservation,) = assert_status(await night.get(), 200)["items"]
    assert reservation == {
        "id": reservation_id,
        "workstation_ids": [pending["workstation_id"]],
        "start": pending["start"],
        "end": pending["end"],
        "status": "confirmed",
        "cancelled_at": None,
    }

    events = await night.events()
    assert {row["event_type"] for row in events} == {"night_pending", "night_approved"}
    assert len(events) == 2
    event = next(row for row in events if row["event_type"] == "night_approved")
    assert {field for field, value in event.items() if value is not None} == {
        "id",
        "reservation_id",
        "client_id",
        "actor_bot_id",
        "origin_bot_id",
        "event_type",
        "key_hash",
        "fingerprint",
        "request_id",
        "happened_at",
        "workstation_ids",
        "start_at",
        "end_at",
        "night_request_id",
        "staff_chat_id",
        "staff_user_id",
        "feed_position",
    }
    pending_event = next(row for row in events if row["event_type"] == "night_pending")
    assert 0 < pending_event["feed_position"] < event["feed_position"]
    assert (event["staff_chat_id"], event["staff_user_id"]) == (CHAT, SECOND_USER)
    assert (str(event["night_request_id"]), str(event["reservation_id"])) == (
        request_id,
        reservation_id,
    )
    assert (str(event["request_id"]), event["happened_at"]) == (
        response.headers["x-request-id"],
        BEFORE,
    )
    assert event["key_hash"] == sha256(b"decide").hexdigest()
    assert event["origin_bot_id"].startswith("vk:")
    assert assert_status(await night.cancel(reservation_id), 200)["status"] == "cancelled"
    assert assert_status(await night.get(path), 200) == approved


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_approval_waiting_for_pc_at_deadline_cannot_create_booking(night):
    """Одобрение, начатое в 20:59, после ожидания до 21:00 не создаёт бронь или событие."""
    pending = assert_status(await night.submit(), 201)
    request_id = pending["id"]
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with night.engine.begin() as conn:
            await hold_pc(conn, night)
            decision = tasks.create_task(night.decide(request_id))
            await wait_for_blocked_pc(conn)
            night.clock.now = START

    expired = {**pending, "status": "expired"}
    code = "reservation_request_expired"
    assert_resolved(decision.result(), expired, code)
    assert_resolved(await night.withdraw(request_id), expired, code)
    assert assert_status(await night.get(f"{REQUESTS}/{request_id}"), 200) == expired
    assert assert_status(await night.get(REQUESTS), 200)["items"] == [expired]
    assert assert_status(await night.queue(status="pending"), 200)["items"] == []
    assert_status(await night.submit("at-deadline", actor=1), 422)
    assert assert_status(await night.get(), 200)["items"] == []
    assert [row["event_type"] for row in await night.events()] == ["night_pending"]


@pytest.mark.parametrize("terminal", ["withdrawn", "rejected"])
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_withdrawal_and_rejection_are_final_and_replay_stored_results(night, terminal):
    """Отзыв и отказ завершают заявку без брони; повтор возвращает сохранённый результат."""
    pending = assert_status(await night.submit(), 201)
    request_id = pending["id"]
    if terminal == "withdrawn":
        finish = night.withdraw
        reason = None
    else:
        assert_status(await night.decide(request_id, decision="reject"), 422)
        assert_status(await night.decide(request_id, decision="reject", reason="free text"), 422)

        async def finish(item, key):
            return await night.decide(item, key, decision="reject", reason_code="declined")

        reason = "declined"
    resolved = assert_status(await finish(request_id, "resolve"), 200)
    assert_view(resolved, terminal, reason=reason)
    assert resolved == assert_status(await finish(request_id, "resolve"), 200)
    assert_resolved(await night.decide(request_id, "new-decision"), resolved)
    assert_resolved(await night.withdraw(request_id, "new-withdraw"), resolved)
    assert assert_status(await night.submit(), 201) == pending
    assert assert_status(await night.get(f"{REQUESTS}/{request_id}"), 200) == resolved
    assert assert_status(await night.queue(), 200)["items"] == []
    assert assert_status(await night.get(), 200)["items"] == []
    assert sorted(row["event_type"] for row in await night.events()) == sorted(
        ["night_pending", f"night_{terminal}"]
    )


@pytest.mark.parametrize("competitor", ["second-staff", "owner"])
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_concurrent_resolution_has_one_winner_and_one_final_event(night, competitor):
    """Повторное одобрение другим дежурным и параллельный отзыв не создают второй результат."""
    pending = assert_status(await night.submit(), 201)
    request_id = pending["id"]
    barrier = asyncio.Barrier(2)

    async def approve():
        await barrier.wait()
        return await night.decide(request_id)

    async def compete():
        await barrier.wait()
        if competitor == "owner":
            return await night.withdraw(request_id)
        return await night.decide(request_id, user=SECOND_USER)

    responses = await asyncio.wait_for(asyncio.gather(approve(), compete()), 10)
    winner, loser = sorted(responses, key=lambda response: response.status_code)
    terminal = assert_status(winner, 200)
    assert_resolved(loser, terminal)
    assert terminal["status"] in (
        {"approved", "withdrawn"} if competitor == "owner" else {"approved"}
    )
    assert assert_status(await night.get(f"{REQUESTS}/{request_id}"), 200) == terminal
    bookings = assert_status(await night.get(), 200)["items"]
    assert [row["id"] for row in bookings] == (
        [terminal["reservation_id"]] if terminal["status"] == "approved" else []
    )
    events = await night.events()
    assert sorted(row["event_type"] for row in events) == sorted(
        ["night_pending", f"night_{terminal['status']}"]
    )


@pytest.mark.parametrize("first", ["operator", "staff"])
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_operator_and_night_approval_contend_for_the_same_pc(night, first):
    """Одобрение и оператор не бронируют один ПК дважды; при занятом ПК заявка недоступна."""
    pending = assert_status(await night.submit(), 201)

    async def operator_create():
        try:
            return await night.app.state.reservations.create(
                [night.pcs[0].id], START, END, "operator", client_id=night.players[1].id
            )
        except ApplicationError as error:
            assert error.code is ErrorCode.CONFLICT
            return None

    commands = {"operator": operator_create, "staff": lambda: night.decide(pending["id"])}
    second = "staff" if first == "operator" else "operator"
    results = {}
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with night.engine.begin() as conn:
            await hold_pc(conn, night)
            for count, actor in enumerate((first, second), start=1):
                results[actor] = tasks.create_task(commands[actor]())
                await wait_for_blocked_pc(conn, count)
    decision = assert_status(results["staff"].result(), 200)
    operator = results["operator"].result()
    own = assert_status(await night.get(), 200)["items"]
    other = assert_status(await night.get(actor=1), 200)["items"]
    assert len(own + other) == 1
    if first == "operator":
        assert_view(decision, "unavailable", reason="workstation_unavailable")
        assert own == [] and other[0]["id"] == str(operator.id)
    else:
        assert_view(decision, "approved", reservation_id=own[0]["id"])
        assert operator is None and other == []
    assert sorted(row["event_type"] for row in await night.events()) == sorted(
        ["night_pending", f"night_{decision['status']}"]
    )


@pytest.mark.parametrize("command", ["approve", "withdraw"])
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_event_failure_rolls_back_night_request_and_resolution(night, command):
    """Отказ записи события откатывает подачу, смену статуса и бронь; ключ можно повторить."""
    async with reject_event_insert(night):
        assert_status(await night.submit(), 503)
        assert assert_status(await night.get(REQUESTS), 200)["items"] == []
        assert not await night.events()
    pending = assert_status(await night.submit(), 201)
    request_id = pending["id"]
    finish = night.decide if command == "approve" else night.withdraw
    async with reject_event_insert(night):
        assert_status(await finish(request_id), 503)
        assert assert_status(await night.get(f"{REQUESTS}/{request_id}"), 200) == pending
        assert assert_status(await night.queue(), 200)["items"] == [pending]
        assert assert_status(await night.get(), 200)["items"] == []
        assert [row["event_type"] for row in await night.events()] == ["night_pending"]
    status = "approved" if command == "approve" else "withdrawn"
    result = assert_status(await finish(request_id), 200)
    assert result["status"] == status
    assert sorted(row["event_type"] for row in await night.events()) == sorted(
        ["night_pending", f"night_{status}"]
    )
    bookings = assert_status(await night.get(), 200)["items"]
    assert [row["id"] for row in bookings] == (
        [result["reservation_id"]] if command == "approve" else []
    )
