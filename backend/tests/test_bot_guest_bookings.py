import asyncio
import datetime as dt
import uuid
from contextlib import asynccontextmanager
from hashlib import sha256

import pytest
from sqlalchemy import text

from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.workstations.domain import WorkstationSessionMode
from test_bot_account import assert_status
from test_bot_auth import BOT, OCCUPANCY, OTHER, api, settings
from test_bot_bookings import BASE, BOOKINGS, HALF_HOUR, booking, period
from test_bot_events import (
    CLIENT_FEED,
    EVENT_FIELDS,
    OTHER_FEED,
    REASON,
    REGULAR_NOW,
    REGULAR_START,
    feed,
    staff_cancel,
)
from test_bot_night_requests import (
    REQUESTS,
    STAFF_HEADERS,
    START,
    assert_view,
    wait_for_blocked_pc,
)
from test_bot_night_requests import night as night

BOOK = "/guest/reservations"
NIGHT = "/guest/reservation-requests"
OPERATOR_BOOK = "/api/v1/reservations"
REF = "ab" * 32
OTHER_REF = "cd" * 32
OWNER = sha256(bytes.fromhex(REF)).hexdigest()
UNKNOWN = uuid.UUID(int=1)


def sender(bot=BOT, ref=REF):
    return {"X-Bot-Token": bot, "X-Bot-Guest-Ref": ref}


async def guest(http, path, *, headers=None, key=None, **options):
    headers = sender() if headers is None else headers
    if key is not None:
        return await http.post(BASE + path, headers={**headers, "Idempotency-Key": key}, **options)
    return await http.get(BASE + path, headers=headers)


async def daytime(desk, key, *, pc=None, start=REGULAR_START, **options):
    return await guest(desk.http, BOOK, key=key, json=booking(pc or desk.pcs[0], start), **options)


async def overnight(desk, key, *, pc=None, start=START, **options):
    body = {"workstation_id": str((pc or desk.pcs[0]).id), "start": start.isoformat()}
    return await guest(desk.http, NIGHT, key=key, json=body, **options)


@pytest.fixture
async def desk(night):
    await night.set_time(REGULAR_NOW)
    try:
        yield night
    finally:
        async with night.engine.begin() as conn:
            pcs = [str(pc.id) for pc in night.pcs]
            bookings = "SELECT id FROM reservations WHERE workstation_ids::jsonb ?| :pcs"
            requests = """
                SELECT id FROM reservation_night_requests WHERE workstation_id::text = ANY(:pcs)
            """
            await conn.execute(
                text(f"""DELETE FROM reservation_bot_events
                         WHERE reservation_id IN ({bookings}) OR night_request_id IN ({requests})
                           OR (guest_owner IS NOT NULL AND origin_bot_id IN (:bot, :vk))
                """),
                {
                    "pcs": pcs,
                    "bot": next(iter(night.config.bot_auth_tokens)),
                    "vk": tuple(night.config.bot_auth_tokens)[1],
                },
            )
            await conn.execute(
                text(f"DELETE FROM reservations WHERE id IN ({bookings})"), {"pcs": pcs}
            )
            await conn.execute(
                text(f"DELETE FROM reservation_night_requests WHERE id IN ({requests})"),
                {"pcs": pcs},
            )
            await conn.execute(
                text("DELETE FROM audit_events WHERE request_id = :request_id"),
                {"request_id": night.zone},
            )


@pytest.mark.api
async def test_guest_routes_require_https_service_token_and_an_opaque_sender_ref():
    """Гостевой вход принимает только HTTPS и два гостевых заголовка; UUID не заменяет их."""
    config = settings(environment="test")
    regular = {"workstation_id": str(UNKNOWN), **period(REGULAR_START, REGULAR_START + HALF_HOUR)}
    routes = (
        (BOOK, "create", {"json": regular}),
        (f"{BOOK}/{UNKNOWN}", None, {}),
        (f"{BOOK}/{UNKNOWN}/cancel", "cancel", {}),
        (NIGHT, "submit", {"json": {"workstation_id": str(UNKNOWN), "start": START.isoformat()}}),
        (f"{NIGHT}/{UNKNOWN}", None, {}),
        (f"{NIGHT}/{UNKNOWN}/withdraw", "withdraw", {}),
    )
    async with api(config, scheme="http") as (_, http):
        for path, key, options in routes:
            headers = {**sender(), "X-Forwarded-Proto": "https"}
            assert_status(await guest(http, path, key=key, headers=headers, **options), 403)
    async with api(config) as (_, http):
        for path, key, options in routes:
            for headers, code in (
                ({}, 401),
                ({"X-Bot-Guest-Ref": REF}, 401),
                (sender(OCCUPANCY), 401),
                (CLIENT_FEED, 422),
                (sender(ref="79991230000"), 422),
                ({**sender(), "Authorization": "Bearer synthetic"}, 401),
            ):
                result = await guest(http, path, key=key, headers=headers, **options)
                assert_status(result, code)
                assert REF not in result.text


async def assert_not_owned(desk, path):
    collection, _, _ = path.rpartition("/")
    for wrong in (sender(ref=OTHER_REF), sender(OTHER)):
        assert assert_status(await guest(desk.http, path, headers=wrong), 404) == assert_status(
            await guest(desk.http, f"{collection}/{UNKNOWN}", headers=wrong), 404
        )
    assert_status(await guest(desk.http, path, headers=CLIENT_FEED), 422)


@pytest.mark.parametrize("kind", ["regular", "night"])
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_xbox_is_not_a_guest_booking_target(desk, kind):
    """И обычная бронь, и заявка «Ночь» отклоняют Xbox, не занимая квоту гостя."""
    create = daytime if kind == "regular" else overnight
    assert assert_status(await create(desk, "xbox", pc=desk.xbox), 409)["detail"] == (
        "workstation_unavailable"
    )
    assert_status(await create(desk, "pc"), 201)


async def profile_counts(desk):
    async with desk.engine.connect() as conn:
        return tuple(
            (
                await conn.execute(
                    text("SELECT (SELECT count(*) FROM clients), (SELECT count(*) FROM guests)")
                )
            ).one()
        )


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_guest_reserves_and_cancels_without_account_phone_or_payment(desk):
    """Гость без профиля бронирует ПК, сверяет и отменяет бронь даже после начала."""
    before = await profile_counts(desk)
    created = assert_status(await daytime(desk, "first"), 201)
    assert created["status"] == "confirmed"
    assert created["workstation_ids"] == [str(desk.pcs[0].id)]
    path = f"{BOOK}/{created['id']}"
    assert assert_status(await daytime(desk, "first"), 201) == created
    assert assert_status(await guest(desk.http, path), 200) == {"booking": created, "reason": None}
    another_slot = REGULAR_START + HALF_HOUR
    result = await daytime(desk, "second", start=another_slot)
    assert assert_status(result, 409)["detail"] == "guest_booking_already_open"
    assert_status(
        await daytime(desk, "second", start=another_slot, headers=sender(ref=OTHER_REF)), 201
    )
    await assert_not_owned(desk, path)
    for wrong in (sender(OTHER), sender(ref=OTHER_REF)):
        assert_status(await guest(desk.http, f"{path}/cancel", headers=wrong, key="cancel"), 404)
    assert await profile_counts(desk) == before
    async with desk.engine.connect() as conn:
        persisted = await conn.scalar(
            text("SELECT row_to_json(r)::text FROM reservations r WHERE id = :id"),
            {"id": uuid.UUID(created["id"])},
        )
        assert persisted and REF not in persisted and OWNER not in persisted
        assert not await conn.scalar(
            text("SELECT count(*) FROM guest_session_payments WHERE workstation_id = :pc"),
            {"pc": desk.pcs[0].id},
        )
    await desk.set_time(REGULAR_START + dt.timedelta(minutes=1))
    cancelled = assert_status(await guest(desk.http, f"{path}/cancel", key="cancel"), 200)
    assert cancelled["status"] == "cancelled"
    assert assert_status(await guest(desk.http, path), 200) == {
        "booking": cancelled,
        "reason": None,
    }
    assert_status(await overnight(desk, "next"), 201)


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_pending_night_excludes_regular_until_withdrawn_but_named_booking_is_separate(desk):
    """Ночная заявка занимает квоту одного гостя у одного бота, не ограничивая именные брони."""
    pending = assert_status(await overnight(desk, "night"), 201)
    assert_view(pending, "pending")
    path = f"{NIGHT}/{pending['id']}"
    assert assert_status(await guest(desk.http, path), 200) == pending
    await assert_not_owned(desk, path)
    for wrong in (sender(OTHER), sender(ref=OTHER_REF)):
        assert_status(await guest(desk.http, f"{path}/withdraw", headers=wrong, key="drop"), 404)
    assert (
        assert_status(await daytime(desk, "blocked"), 409)["detail"] == "guest_booking_already_open"
    )
    named = assert_status(await desk.create("named", **booking(desk.pcs[0], REGULAR_START)), 201)
    guest_other_bot = assert_status(
        await daytime(desk, "other-bot", start=REGULAR_START + HALF_HOUR, headers=sender(OTHER)),
        201,
    )
    assert guest_other_bot["status"] == "confirmed"
    assert assert_status(await desk.get(), 200)["items"] == [named]
    assert_status(await guest(desk.http, f"{BOOK}/{named['id']}"), 404)
    assert_status(await desk.get(f"{BOOKINGS}/{guest_other_bot['id']}", actor=2), 404)
    assert assert_status(await desk.get(REQUESTS), 200)["items"] == []
    assert_status(await desk.get(f"{REQUESTS}/{pending['id']}"), 404)
    assert_view(
        assert_status(await guest(desk.http, f"{path}/withdraw", key="drop"), 200), "withdrawn"
    )
    assert_view(assert_status(await guest(desk.http, path), 200), "withdrawn")
    assert_status(await daytime(desk, "released", start=REGULAR_START + 2 * HALF_HOUR), 201)


@pytest.mark.concurrency
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_regular_and_night_writes_compete_across_two_app_instances(desk):
    """Одновременно обычная бронь и ночная заявка на разные ПК дают гостю ровно одну запись."""
    second_pc = await desk.app.state.workstations.register(
        f"{desk.zone}-second", "PC 2", desk.zone, session_mode=WorkstationSessionMode.LOCAL_LEDGER
    )
    await desk.app.state.workstations.heartbeat(second_pc.device_id)
    desk.pcs.append(second_pc)
    owner_key = f"bot-guest:{next(iter(desk.config.bot_auth_tokens))}:{OWNER}"
    body = {"workstation_id": str(second_pc.id), "start": START.isoformat()}
    async with api(desk.config) as (other_app, other_http), asyncio.TaskGroup() as tasks:
        assert other_app.state.resources.engine is not desk.engine
        async with desk.engine.begin() as conn:
            await conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": owner_key}
            )
            regular = tasks.create_task(daytime(desk, "race-regular"))
            pending = tasks.create_task(guest(other_http, NIGHT, key="race-night", json=body))
            await wait_for_blocked_pc(conn, count=2)
    accepted, refused = sorted((regular.result(), pending.result()), key=lambda r: r.status_code)
    assert assert_status(refused, 409)["detail"] == "guest_booking_already_open"
    created = assert_status(accepted, 201)
    events = (await feed(desk))["items"]
    queued = assert_status(await desk.queue(), 200)["items"]
    if created["status"] == "confirmed":
        (event,) = events
        assert (event["type"], event["reservation_id"]) == ("created", created["id"])
        assert not [row for row in queued if row["zone_id"] == desk.zone]
    else:
        assert_view(created, "pending")
        assert created in queued
        assert not events
        bookings = await desk.app.state.reservations.list(REGULAR_START, REGULAR_START + HALF_HOUR)
        assert not [row for row in bookings if desk.pcs[0].id in row.workstation_ids]


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_night_expiry_releases_quota_at_21_without_an_expiry_event(desk):
    """Ровно в 21:00 заявка пропадает из очереди MAX и перестаёт удерживать квоту."""
    pending = assert_status(await overnight(desk, "today"), 201)
    path = f"{NIGHT}/{pending['id']}"
    await desk.set_time(START - dt.timedelta(microseconds=1))
    assert (
        assert_status(await overnight(desk, "before", start=START + dt.timedelta(days=1)), 409)[
            "detail"
        ]
        == "guest_booking_already_open"
    )
    await desk.set_time(START)
    assert_view(assert_status(await guest(desk.http, path), 200), "expired")
    queue = assert_status(await desk.queue(), 200)["items"]
    assert pending["id"] not in {row["id"] for row in queue}
    tomorrow = assert_status(
        await overnight(desk, "tomorrow", start=START + dt.timedelta(days=1)), 201
    )
    events = (await feed(desk, STAFF_HEADERS))["items"]
    assert [
        row["type"] for row in events if row["night_request_id"] in {pending["id"], tomorrow["id"]}
    ] == ["night_pending", "night_pending"]


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_max_decision_and_cancellation_keep_guest_identity_and_reason_scoped(desk):
    """MAX утверждает заявку без данных гостя, а причину отмены видят лишь владелец и его бот."""
    pending = assert_status(await overnight(desk, "night"), 201)
    request_path = f"{NIGHT}/{pending['id']}"
    queue = assert_status(await desk.queue(), 200)["items"]
    queued = next(row for row in queue if row["id"] == pending["id"])
    assert queued == pending
    assert_view(queued, "pending")
    approved = assert_status(await desk.decide(pending["id"], f"approve-{desk.zone}"), 200)
    reservation_id = approved["reservation_id"]
    assert reservation_id
    assert_view(approved, "approved", reservation_id=reservation_id)
    assert assert_status(await guest(desk.http, request_path), 200) == approved
    assert assert_status(await daytime(desk, "blocked-by-approved"), 409)["detail"] == (
        "guest_booking_already_open"
    )
    path = f"{BOOK}/{reservation_id}"
    confirmed = assert_status(await guest(desk.http, path), 200)
    assert confirmed["booking"]["status"] == "confirmed"
    assert confirmed["reason"] is None
    cancelled = assert_status(await staff_cancel(desk, reservation_id, f"cancel-{desk.zone}"), 200)
    assert cancelled["status"] == "cancelled"
    assert cancelled.keys() == confirmed["booking"].keys()
    await desk.app.state.reservations.delete(uuid.UUID(reservation_id))
    assert assert_status(await guest(desk.http, path), 200) == {
        "booking": cancelled,
        "reason": REASON,
    }
    await assert_not_owned(desk, path)
    assert assert_status(await guest(desk.http, request_path), 200) == approved

    origin, other, staff = [
        (await feed(desk, headers))["items"] for headers in (CLIENT_FEED, OTHER_FEED, STAFF_HEADERS)
    ]
    assert not other
    staff = [
        row
        for row in staff
        if row["night_request_id"] == pending["id"] or row["reservation_id"] == reservation_id
    ]
    assert [row["type"] for row in staff] == ["night_pending", "night_approved", "staff_cancelled"]
    assert [row["type"] for row in origin] == ["night_approved", "staff_cancelled"]
    assert [row["reason"] for row in origin] == [None, REASON]
    for row in origin:
        assert row.keys() == EVENT_FIELDS | {"reason"}
    for row in staff:
        assert row.keys() == EVENT_FIELDS | {"workstation_ids", "start", "end"}
    for value in (REF, OWNER, REASON, desk.players[0].phone, desk.players[0].nickname):
        assert value not in repr((queued, approved, cancelled, staff))
    async with desk.engine.connect() as conn:
        request = await conn.execute(
            text("""SELECT guest_owner, client_id, row_to_json(r)::text AS persisted
                    FROM reservation_night_requests r WHERE id = :id"""),
            {"id": uuid.UUID(pending["id"])},
        )
        events = await conn.execute(
            text("""SELECT guest_owner, client_id, row_to_json(e)::text AS persisted
                    FROM reservation_bot_events e
                    WHERE night_request_id = :night_id OR reservation_id = :reservation_id"""),
            {"night_id": uuid.UUID(pending["id"]), "reservation_id": uuid.UUID(reservation_id)},
        )
        (request_row,) = request.all()
        event_rows = events.all()
    assert len(event_rows) == 3
    for row in (request_row, *event_rows):
        assert row.guest_owner == OWNER and row.client_id is None
        assert REF not in row.persisted
    assert_status(await daytime(desk, "released"), 201)


@asynccontextmanager
async def rejected_guest_events(desk):
    name = f"reject_guest_{uuid.uuid4().hex}"
    async with desk.engine.begin() as conn:
        await conn.execute(
            text(
                f"ALTER TABLE reservation_bot_events ADD CONSTRAINT {name} "
                f"CHECK (guest_owner <> '{OWNER}' OR origin_bot_id <> "
                f"'{next(iter(desk.config.bot_auth_tokens))}') NOT VALID"
            )
        )
    try:
        yield
    finally:
        async with desk.engine.begin() as conn:
            await conn.execute(text(f"ALTER TABLE reservation_bot_events DROP CONSTRAINT {name}"))


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_guest_writes_roll_back_when_postgres_cannot_save_the_event(desk):
    """Без события не сохраняются бронь, её отмена и одобрение ночной заявки; запросы повторяемы."""
    async with rejected_guest_events(desk):
        assert_status(await daytime(desk, "create"), 503)
        assert not await desk.app.state.reservations.list(REGULAR_START, REGULAR_START + HALF_HOUR)
        assert not (await feed(desk))["items"]
    created = assert_status(await daytime(desk, "create"), 201)
    path = f"{BOOK}/{created['id']}"
    async with rejected_guest_events(desk):
        assert_status(await guest(desk.http, f"{path}/cancel", key="cancel"), 503)
        assert assert_status(await guest(desk.http, path), 200) == {
            "booking": created,
            "reason": None,
        }
    assert_status(await guest(desk.http, f"{path}/cancel", key="cancel"), 200)
    pending = assert_status(await overnight(desk, "night"), 201)
    decision_key = f"approve-{desk.zone}"
    async with rejected_guest_events(desk):
        assert_status(await desk.decide(pending["id"], decision_key), 503)
        assert assert_status(await guest(desk.http, f"{NIGHT}/{pending['id']}"), 200) == pending
        assert not await desk.app.state.reservations.list(START, START + HALF_HOUR)
        assert [row["type"] for row in (await feed(desk))["items"]] == ["created", "cancelled"]
    assert (
        assert_status(await desk.decide(pending["id"], decision_key), 200)["status"] == "approved"
    )


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_operator_activates_anonymous_booking_without_selling_a_tariff(desk):
    """Бронь защищает ПК до прихода, а активирует её оператор; продажей тарифа это не является."""
    created = assert_status(await daytime(desk, "arrival"), 201)
    reservation_id = uuid.UUID(created["id"])
    pc = desk.pcs[0]
    reservations = desk.app.state.reservations
    await desk.set_time(REGULAR_START - dt.timedelta(minutes=50))
    decision = await reservations.check_entry(pc.id, guest_reservation_id=reservation_id)
    assert not decision.allowed and decision.reason == "guest_reservation_protected"

    config = desk.config.model_copy(
        update={"jwt_secret": "local-operator-key-only-for-guest-tests"}
    )
    principal = Principal(
        "guest-arrival-operator",
        SubjectType.OPERATOR,
        frozenset({"operator"}),
        frozenset({"reservations.manage"}),
    )
    token, _ = JwtTokenService(config).issue_access_token(principal)
    await desk.set_time(REGULAR_START)
    async with api(config) as (_, operator_http):
        response = await operator_http.post(
            f"{OPERATOR_BOOK}/{reservation_id}/activate",
            headers={"Authorization": f"Bearer {token}", "X-Request-ID": desk.zone},
        )
    assert response.status_code == 200, response.text
    active = response.json()
    assert (active["status"], active["guest_name"], active["guest_id"], active["client_id"]) == (
        "active",
        "Гость",
        None,
        None,
    )
    assert (await reservations.check_entry(pc.id, guest_reservation_id=reservation_id)).allowed
    assert not (await reservations.check_entry(pc.id)).allowed
    assert not await desk.app.state.sessions.list(pc.id, active_only=True)
    assert_status(await guest(desk.http, f"{BOOK}/{reservation_id}/cancel", key="too-late"), 409)
    assert assert_status(await overnight(desk, "while-active"), 409)["detail"] == (
        "guest_booking_already_open"
    )
    await desk.set_time(REGULAR_START + HALF_HOUR)
    assert_status(await overnight(desk, "after-end"), 201)
