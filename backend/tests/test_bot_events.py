import asyncio
import datetime as dt
import logging
import uuid
from contextlib import asynccontextmanager
from hashlib import sha256

import pytest
from sqlalchemy import text

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.database import application_transaction
from gameclub_backend.modules.reservations.infrastructure.postgres import (
    PostgresReservationRepository,
)
from test_bot_account import assert_status, issue
from test_bot_auth import BOT, OCCUPANCY, OTHER, api, settings
from test_bot_bookings import BASE, BOOKINGS, HALF_HOUR, booking
from test_bot_night_requests import (
    CHAT,
    FIRST_USER,
    REQUESTS,
    SECOND_USER,
    STAFF_CONFIG,
    STAFF_HEADERS,
    START,
    assert_view,
)
from test_bot_night_requests import (
    night as night,
)

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.redis]
EVENTS = f"{BASE}/events"
CLIENT_FEED = {"X-Bot-Token": BOT}
OTHER_FEED = {"X-Bot-Token": OTHER}
REASON = "Перенос мероприятия"
REGULAR_START = START - dt.timedelta(hours=1)
REGULAR_NOW = REGULAR_START - dt.timedelta(hours=1)
UNKNOWN = uuid.UUID(int=1)
EVENT_FIELDS = {
    "id",
    "type",
    "happened_at",
    "reservation_id",
    "night_request_id",
    "reason_code",
}


def staff_path(reservation_id):
    return f"{BASE}/staff/reservations/{reservation_id}/cancel"


async def staff_cancel(night, reservation_id, key="cancel", **body):
    return await night.http.post(
        staff_path(reservation_id),
        headers={**STAFF_HEADERS, "Idempotency-Key": key},
        json={"chat_id": CHAT, "user_id": FIRST_USER, "reason": REASON, **body},
    )


async def feed(night, headers=CLIENT_FEED, **params):
    return assert_status(await night.http.get(EVENTS, headers=headers, params=params), 200)


async def regular(night, key="regular", *, start=REGULAR_START, actor=0):
    return assert_status(await night.create(key, actor=actor, **booking(night.pcs[0], start)), 201)


@pytest.mark.api
async def test_staff_cancel_and_event_poll_require_https_and_dedicated_service_credentials():
    """HTTP закрыт; клиентский JWT и токен занятости не заменяют служебные учётки."""
    config = settings(environment="test", postgres_dsn=None, redis_url=None, **STAFF_CONFIG)
    auth = {"Authorization": f"Bearer {issue(config, UNKNOWN)}"}
    body = {"chat_id": CHAT, "user_id": FIRST_USER, "reason": REASON}
    cmd = {"Idempotency-Key": "cancel"}
    async with api(config, scheme="http") as (_, http):
        assert_status(
            await http.post(staff_path(UNKNOWN), headers={**STAFF_HEADERS, **cmd}, json=body), 403
        )
        for headers in (CLIENT_FEED, STAFF_HEADERS):
            assert_status(await http.get(EVENTS, headers=headers), 403)
    async with api(config) as (_, http):
        for headers in ({}, {**auth, **CLIENT_FEED}, {"X-Max-Staff-Token": BOT}):
            assert_status(
                await http.post(staff_path(UNKNOWN), headers={**headers, **cmd}, json=body), 401
            )
        for headers in ({}, auth, {"X-Bot-Token": OCCUPANCY}, {**CLIENT_FEED, **STAFF_HEADERS}):
            assert_status(await http.get(EVENTS, headers=headers), 401)


async def test_staff_rejects_unverified_identity_and_invalid_reason(night):
    """Неверные чат, дежурный или причина не меняют бронь и не добавляют событие."""
    await night.set_time(REGULAR_NOW)
    created = await regular(night)
    reservation_id = created["id"]
    for actor in ({"chat_id": CHAT - 1}, {"user_id": SECOND_USER + 1}):
        response = await staff_cancel(night, reservation_id, **actor)
        assert assert_status(response, 403)["detail"] == "max_staff_forbidden"
    response = await night.http.post(
        staff_path(reservation_id),
        headers={**STAFF_HEADERS, "Idempotency-Key": "cancel"},
        json={"chat_id": CHAT, "user_id": FIRST_USER},
    )
    assert_status(response, 422)
    for reason in ("", "   ", "две\nстроки", "<пометка>", "я" * 241):
        response = await staff_cancel(night, reservation_id, reason=reason)
        assert_status(response, 422)
        if reason.strip():
            assert reason not in response.text
    assert assert_status(await night.get(f"{BOOKINGS}/{reservation_id}"), 200) == {
        "booking": created,
        "reason": None,
    }
    assert [row["event_type"] for row in await night.events()] == ["created"]


@pytest.mark.parametrize("kind", ["regular", "night"])
async def test_staff_cancels_confirmed_booking_after_start_and_replays_original(
    night, kind, caplog
):
    """Дежурный отменяет бронь после начала до активации; повтор не меняет снимок и аудит."""
    if kind == "regular":
        await night.set_time(REGULAR_NOW)
        reservation_id = (await regular(night))["id"]
        start = REGULAR_START
    else:
        pending = assert_status(await night.submit(), 201)
        approved = assert_status(await night.decide(pending["id"]), 200)
        reservation_id = approved["reservation_id"]
        start = START
        assert assert_status(await staff_cancel(night, reservation_id, "decide"), 409) == {
            "detail": "idempotency_key_conflict"
        }

    await night.set_time(start + dt.timedelta(minutes=1))
    path = f"{BOOKINGS}/{reservation_id}"
    before = assert_status(await night.get(path), 200)
    assert before["booking"]["status"] == "confirmed"
    with caplog.at_level(logging.INFO):
        response = await staff_cancel(night, reservation_id, reason=f"  {REASON}  ")
        cancelled = assert_status(response, 200)
        assert (
            assert_status(await staff_cancel(night, reservation_id, reason=f"  {REASON}  "), 200)
            == cancelled
        )
        assert assert_status(
            await staff_cancel(night, reservation_id, reason="Другая причина"), 409
        ) == {"detail": "idempotency_key_conflict"}
        assert assert_status(await staff_cancel(night, UNKNOWN), 409) == {
            "detail": "idempotency_key_conflict",
        }
        assert assert_status(await staff_cancel(night, reservation_id, "new-key"), 409) == {
            "detail": "cancellation_unavailable"
        }
    assert REASON not in caplog.text
    assert dt.datetime.fromisoformat(cancelled["cancelled_at"]) == night.clock.now
    assert cancelled == {
        **before["booking"],
        "status": "cancelled",
        "cancelled_at": cancelled["cancelled_at"],
    }
    assert assert_status(await night.get(path), 200) == {"booking": cancelled, "reason": REASON}
    if kind == "night":
        assert assert_status(await night.get(f"{REQUESTS}/{pending['id']}"), 200) == approved
    else:
        await night.app.state.reservations.delete(uuid.UUID(reservation_id))
        assert assert_status(await staff_cancel(night, reservation_id), 200) == cancelled
        assert assert_status(await night.get(path), 200) == {"booking": cancelled, "reason": REASON}
        for actor in (1, 2):
            assert assert_status(await night.get(path, actor=actor), 404) == assert_status(
                await night.get(f"{BOOKINGS}/{UNKNOWN}", actor=actor), 404
            )

    events = await night.events()
    (audit,) = [row for row in events if row["event_type"] == "cancelled"]
    origin = next(row for row in events if row["event_type"] in {"created", "night_approved"})
    assert str(audit["reservation_id"]) == reservation_id
    assert audit["client_id"] == night.players[0].id
    assert (audit["staff_chat_id"], audit["staff_user_id"]) == (CHAT, FIRST_USER)
    assert audit["origin_bot_id"] == origin["origin_bot_id"]
    assert audit["key_hash"] == sha256(b"cancel").hexdigest()
    assert str(audit["request_id"]) == response.headers["x-request-id"]
    assert audit["happened_at"] == night.clock.now
    assert audit["feed_position"] > origin["feed_position"]
    assert REASON not in repr(audit)


@pytest.mark.parametrize("ineligible", ["operator", "reassigned", "active", "completed"])
async def test_staff_cannot_cancel_outside_confirmed_integration_origin(night, ineligible):
    """Неподходящее происхождение скрыто, активная и завершённая бронь не отменяются."""
    await night.set_time(REGULAR_NOW)
    service = night.app.state.reservations
    period = ([night.pcs[0].id], REGULAR_START, REGULAR_START + HALF_HOUR)
    if ineligible == "operator":
        operator = await service.create(*period, "operator", client_id=night.players[0].id)
        reservation_id = operator.id
    else:
        reservation_id = uuid.UUID((await regular(night))["id"])
        if ineligible == "reassigned":
            await service.update(reservation_id, *period, client_id=night.players[1].id)
        else:
            await night.set_time(REGULAR_START)
            await service.activate(reservation_id)
            if ineligible == "completed":
                await service.complete(reservation_id)
    response = await staff_cancel(night, reservation_id)
    if ineligible in {"operator", "reassigned"}:
        assert assert_status(response, 404) == assert_status(
            await staff_cancel(night, UNKNOWN), 404
        )
        assert (await service.get(reservation_id)).status == "confirmed"
    else:
        assert assert_status(response, 409) == {"detail": "cancellation_unavailable"}
        assert (await service.get(reservation_id)).status == ineligible
    assert [row["event_type"] for row in await night.events()] == (
        [] if ineligible == "operator" else ["created"]
    )


async def test_event_scopes_redact_reason_except_for_origin_and_its_verified_owner(night):
    """Причина видна сервисной учётке исходного бота и владельцу через неё, но не MAX."""
    await night.set_time(REGULAR_NOW)
    first = await regular(night)
    second = await regular(night, "other", start=REGULAR_START + HALF_HOUR, actor=2)
    pending = assert_status(await night.submit(), 201)
    assert_status(await night.decide(pending["id"], decision="reject", reason_code="declined"), 200)
    cancelled = assert_status(await staff_cancel(night, first["id"]), 200)
    paths = f"{BOOKINGS}/{first['id']}"
    assert assert_status(await night.get(paths), 200) == {"booking": cancelled, "reason": REASON}
    assert assert_status(await night.get(paths, actor=2), 200) == {
        "booking": cancelled,
        "reason": None,
    }
    assert assert_status(await night.get(paths, actor=1), 404) == assert_status(
        await night.get(f"{BOOKINGS}/{UNKNOWN}", actor=1), 404
    )
    for headers in (STAFF_HEADERS, CLIENT_FEED):
        assert_status(await night.http.get(BASE + paths, headers=headers), 401)
    assert REASON not in repr(assert_status(await night.get(), 200))

    client, other, staff = [
        (await feed(night, headers))["items"]
        for headers in (CLIENT_FEED, OTHER_FEED, STAFF_HEADERS)
    ]
    assert [
        (item["type"], item["reservation_id"], item["night_request_id"]) for item in client
    ] == [
        ("created", first["id"], None),
        ("night_rejected", None, pending["id"]),
        ("staff_cancelled", first["id"], None),
    ]
    assert [item["type"] for item in staff] == [
        "created",
        "created",
        "night_pending",
        "night_rejected",
        "staff_cancelled",
    ]
    assert [(item["type"], item["reservation_id"], item["reason"]) for item in other] == [
        ("created", second["id"], None),
    ]
    assert [item["reason"] for item in client] == [None, None, REASON]
    assert client[1]["reason_code"] == staff[-2]["reason_code"] == "declined"
    assert [item["id"] for item in client] == [staff[i]["id"] for i in (0, 3, 4)]
    assert REASON not in repr(staff)
    for item in client + other:
        assert item.keys() == EVENT_FIELDS | {"reason"}
        assert uuid.UUID(item["id"]) and dt.datetime.fromisoformat(item["happened_at"]).tzinfo
    for item in staff:
        assert item.keys() == EVENT_FIELDS | {"workstation_ids", "start", "end"}
        assert item["workstation_ids"] == [str(night.pcs[0].id)]
    assert {item["reservation_id"] for item in staff} == {first["id"], second["id"], None}


async def test_staff_cancellation_rolls_back_if_private_reason_cannot_be_written(night, caplog):
    """Сбой записи причины откатывает бронь, аудит и позицию; повтор использует ту же позицию."""
    await night.set_time(REGULAR_NOW)
    created = await regular(night)
    reservation_id = created["id"]
    path = f"{BOOKINGS}/{reservation_id}"
    before = await feed(night)
    (original,) = await night.events()
    tag = uuid.uuid4().hex
    constraint = f"reject_reason_{tag}"
    reason = f"Проверка отката {tag}"
    async with night.engine.begin() as conn:
        await conn.execute(
            text(
                f"ALTER TABLE reservation_bot_cancel_reasons ADD CONSTRAINT {constraint} "
                f"CHECK (reason <> '{reason}') NOT VALID"
            )
        )
    try:
        with caplog.at_level(logging.INFO):
            rejected = await staff_cancel(night, reservation_id, reason=reason)
        assert_status(rejected, 503)
        assert reason not in rejected.text and reason not in caplog.text
        assert assert_status(await night.get(path), 200) == {"booking": created, "reason": None}
        assert await feed(night) == before
        assert await night.events() == [original]
    finally:
        async with night.engine.begin() as conn:
            await conn.execute(
                text(f"ALTER TABLE reservation_bot_cancel_reasons DROP CONSTRAINT {constraint}")
            )
    cancelled = assert_status(await staff_cancel(night, reservation_id, reason=reason), 200)
    assert assert_status(await night.get(path), 200) == {"booking": cancelled, "reason": reason}
    (event,) = [row for row in await night.events() if row["event_type"] == "cancelled"]
    assert event["feed_position"] == original["feed_position"] + 1
    cursor = before["next_cursor"]
    (item,) = (await feed(night, cursor=cursor))["items"]
    assert (item["id"], item["type"], item["reason"]) == (
        str(event["id"]),
        "staff_cancelled",
        reason,
    )


def pause_staff_commit(night, monkeypatch, ready, release):
    original = PostgresReservationRepository.booking_transaction
    cancel_key = sha256(b"cancel").hexdigest()

    @asynccontextmanager
    async def hold(self, actor, key_hash):
        async with original(self, actor, key_hash):
            yield
            if key_hash == cancel_key:
                # Присоединяемся к той же транзакции, чтобы наблюдать блокировку по PID.
                async with application_transaction(lambda: night.engine) as session:
                    ready.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
                    await release.wait()

    monkeypatch.setattr(PostgresReservationRepository, "booking_transaction", hold)


async def wait_for_pg_blocker(engine, blocker, contender):
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        while not await conn.scalar(
            text("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_activity
                    WHERE datname = current_database() AND :pid = ANY(pg_blocking_pids(pid))
                )
            """),
            {"pid": blocker},
        ):
            assert not contender.done(), (
                "Конкурирующий запрос завершился до освобождения блокировки"
            )


@pytest.mark.concurrency
@pytest.mark.parametrize("winner", ["cancel", "activate"])
async def test_staff_cancellation_and_activation_share_reservation_lock(night, monkeypatch, winner):
    """Блокировка брони оставляет одного победителя: отмену либо активацию."""
    await night.set_time(REGULAR_NOW)
    reservation_id = uuid.UUID((await regular(night))["id"])
    await night.set_time(REGULAR_START)
    service = night.app.state.reservations
    ready = asyncio.get_running_loop().create_future()
    release = asyncio.Event()

    async def activate():
        if winner == "activate":
            async with application_transaction(lambda: night.engine) as session:
                await service.activate(reservation_id)
                ready.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
                await release.wait()
        else:
            with pytest.raises(ApplicationError) as conflict:
                await service.activate(reservation_id)
            assert conflict.value.code is ErrorCode.CONFLICT

    if winner == "cancel":
        pause_staff_commit(night, monkeypatch, ready, release)

    async with asyncio.timeout(6), asyncio.TaskGroup() as tasks:
        if winner == "cancel":
            cancellation = tasks.create_task(staff_cancel(night, reservation_id))
            blocker = await ready
            contender = tasks.create_task(activate())
        else:
            tasks.create_task(activate())
            blocker = await ready
            cancellation = contender = tasks.create_task(staff_cancel(night, reservation_id))
        try:
            await wait_for_pg_blocker(night.engine, blocker, contender)
        finally:
            release.set()

    status = assert_status(await night.get(f"{BOOKINGS}/{reservation_id}"), 200)
    events = (await feed(night))["items"]
    if winner == "cancel":
        assert assert_status(cancellation.result(), 200) == status["booking"]
        assert (status["booking"]["status"], status["reason"]) == ("cancelled", REASON)
        assert [row["type"] for row in events] == ["created", "staff_cancelled"]
    else:
        assert assert_status(cancellation.result(), 409) == {"detail": "cancellation_unavailable"}
        assert (status["booking"]["status"], status["reason"]) == ("active", None)
        assert [row["type"] for row in events] == ["created"]


@pytest.mark.concurrency
async def test_feed_cursor_cannot_skip_a_delayed_first_writer(night, monkeypatch):
    """Второй писатель не обгоняет незакоммиченное событие первого даже с более ранним временем."""
    await night.set_time(REGULAR_NOW)
    created = await regular(night)
    baseline = await feed(night, STAFF_HEADERS)
    cursor = baseline["next_cursor"]
    ready = asyncio.get_running_loop().create_future()
    release = asyncio.Event()
    pause_staff_commit(night, monkeypatch, ready, release)

    night.clock.now = REGULAR_NOW + dt.timedelta(minutes=1)
    async with asyncio.timeout(6), asyncio.TaskGroup() as tasks:
        first = tasks.create_task(staff_cancel(night, created["id"]))
        blocker = await ready
        night.clock.now = REGULAR_NOW
        second = tasks.create_task(night.submit(actor=1))
        try:
            await wait_for_pg_blocker(night.engine, blocker, second)
            assert await feed(night, STAFF_HEADERS, cursor=cursor) == {
                "items": [],
                "has_more": False,
                "next_cursor": cursor,
            }
        finally:
            release.set()

    assert_status(first.result(), 200)
    pending = assert_status(second.result(), 201)
    page = await feed(night, STAFF_HEADERS, cursor=cursor, limit=1)
    assert page["has_more"] is True
    (cancelled,) = page["items"]
    assert (cancelled["type"], cancelled["reservation_id"]) == ("staff_cancelled", created["id"])
    tail = await feed(night, STAFF_HEADERS, cursor=page["next_cursor"], limit=1)
    assert tail["has_more"] is False
    (submitted,) = tail["items"]
    assert (submitted["type"], submitted["night_request_id"]) == ("night_pending", pending["id"])
    assert dt.datetime.fromisoformat(submitted["happened_at"]) < dt.datetime.fromisoformat(
        cancelled["happened_at"]
    )
    positions = {str(event["id"]): event["feed_position"] for event in await night.events()}
    assert positions[cancelled["id"]] + 1 == positions[submitted["id"]]


async def test_poll_pages_are_bounded_replayable_and_stream_scoped(night):
    """Страницы не теряют события с одинаковым временем, а чужой курсор не принимается."""
    assert await feed(night) == {"items": [], "next_cursor": None, "has_more": False}
    await night.set_time(REGULAR_NOW)
    first = await regular(night)
    assert_status(await staff_cancel(night, first["id"]), 200)
    other = await regular(night, "other", actor=2)
    page = await feed(night, limit=1)
    assert page["has_more"] is True
    assert len(page["items"]) == 1
    cursor = page["next_cursor"]
    assert cursor
    second = await feed(night, cursor=cursor, limit=1)
    assert second["has_more"] is False
    assert len(second["items"]) == 1
    tail = second["next_cursor"]
    assert tail and tail != cursor
    items = page["items"] + second["items"]
    assert [(item["type"], item["reservation_id"]) for item in items] == [
        ("created", first["id"]),
        ("staff_cancelled", first["id"]),
    ]
    assert items[0]["happened_at"] == items[1]["happened_at"]
    assert items[0]["id"] != items[1]["id"]
    assert await feed(night, limit=100) == {"items": items, "next_cursor": tail, "has_more": False}
    assert await feed(night, cursor=cursor, limit=1) == second
    assert await feed(night, cursor=tail) == {"items": [], "next_cursor": tail, "has_more": False}
    assert (await feed(night, OTHER_FEED))["items"][0]["reservation_id"] == other["id"]

    for headers in (OTHER_FEED, STAFF_HEADERS):
        assert_status(await night.http.get(EVENTS, headers=headers, params={"cursor": cursor}), 422)
    for params in (
        {"limit": 0},
        {"limit": 101},
        {"cursor": "not-a-cursor"},
        {"cursor": f"{cursor.rsplit('.', 1)[0]}.{UNKNOWN}"},
    ):
        assert_status(await night.http.get(EVENTS, headers=CLIENT_FEED, params=params), 422)


async def test_expired_night_request_is_reconciled_without_a_feed_event(night):
    """После 21:00 MAX сверяет очередь без события истечения, владелец видит expired."""
    pending = assert_status(await night.submit(), 201)
    assert assert_status(await night.queue(status="pending"), 200)["items"] == [pending]
    past = await feed(night, STAFF_HEADERS)
    assert [(row["type"], row["night_request_id"]) for row in past["items"]] == [
        ("night_pending", pending["id"]),
    ]
    assert dt.datetime.fromisoformat(past["items"][0]["start"]) == START
    await night.set_time(START + dt.timedelta(minutes=1))
    assert assert_status(await night.queue(status="pending"), 200)["items"] == []
    assert_view(assert_status(await night.get(f"{REQUESTS}/{pending['id']}"), 200), "expired")
    assert await feed(night, STAFF_HEADERS) == past
    cursor = past["next_cursor"]
    assert await feed(night, STAFF_HEADERS, cursor=cursor) == {
        "items": [],
        "next_cursor": cursor,
        "has_more": False,
    }
    assert await feed(night) == {"items": [], "next_cursor": None, "has_more": False}
