import asyncio
import datetime as dt
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.config import Settings
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.modules.reservations.application.service import UtcClock as ReservationClock
from gameclub_backend.modules.reservations.infrastructure.postgres import (
    PostgresReservationRepository,
)
from gameclub_backend.modules.workstations.application.service import UtcClock as WorkstationClock
from gameclub_backend.modules.workstations.domain import Workstation, WorkstationSessionMode
from test_bot_account import assert_status, credentials
from test_bot_auth import BOT, OTHER, account, api, integration_settings, login, pair

BASE = "/api/bot/v1"
BOOKINGS = "/me/reservations"
MOSCOW = ZoneInfo("Europe/Moscow")
MIDNIGHT = dt.datetime(2027, 1, 1, tzinfo=MOSCOW)
HALF_HOUR = dt.timedelta(minutes=30)


@dataclass
class Clock:
    now: dt.datetime


def period(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


def booking(pc, start=MIDNIGHT, minutes=30):
    return {"workstation_id": str(pc.id), **period(start, start + dt.timedelta(minutes=minutes))}


@dataclass
class Desk:
    app: FastAPI
    http: httpx.AsyncClient
    config: Settings
    clock: Clock
    players: tuple[Client, Client]
    headers: list[dict[str, str]]
    zone: str
    pcs: list[Workstation]
    xbox: Workstation

    @property
    def engine(self):
        return self.app.state.resources.engine

    async def get(self, path=BOOKINGS, *, actor=0, **params):
        return await self.http.get(f"{BASE}{path}", headers=self.headers[actor], params=params)

    async def post(self, path, key, *, actor=0, **kwargs):
        return await self.http.post(
            f"{BASE}{path}", headers={**self.headers[actor], "Idempotency-Key": key}, **kwargs
        )

    async def create(self, key, *, actor=0, **payload):
        return await self.post(BOOKINGS, key, actor=actor, json=payload or booking(self.pcs[0]))

    async def cancel(self, reservation_id, key="cancel", *, actor=0):
        return await self.post(f"{BOOKINGS}/{reservation_id}/cancel", key, actor=actor)

    async def set_time(self, now):
        self.clock.now = now
        for pc in self.pcs:
            await self.app.state.workstations.heartbeat(pc.device_id)

    async def events(self):
        async with self.engine.connect() as conn:
            return (
                (
                    await conn.execute(
                        text(
                            "SELECT * FROM reservation_bot_events WHERE client_id IN (:one, :two)"
                        ),
                        {"one": self.players[0].id, "two": self.players[1].id},
                    )
                )
                .mappings()
                .all()
            )


@pytest.fixture
async def desk(monkeypatch):
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    redis = os.getenv("GAMECLUB_TEST_REDIS_URL")
    if not dsn or not redis:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN and GAMECLUB_TEST_REDIS_URL for bookings")

    clock = Clock(MIDNIGHT - HALF_HOUR)
    monkeypatch.setattr(ReservationClock, "now", lambda _: clock.now.astimezone(dt.UTC))
    monkeypatch.setattr(WorkstationClock, "now", lambda _: clock.now.astimezone(dt.UTC))
    cfg = integration_settings(dsn, redis)
    zone = f"booking-{uuid.uuid4().hex}"
    async with api(cfg) as (app, http), account(app) as first, account(app) as second:
        headers = [
            credentials(pair(await login(http, player.nickname, bot=bot))["access_token"], bot)
            for player, bot in ((first, BOT), (second, BOT), (first, OTHER))
        ]
        workstations = app.state.workstations
        try:
            pcs = [
                await workstations.register(
                    f"{zone}-{name}", name, zone, session_mode=WorkstationSessionMode.LOCAL_LEDGER
                )
                for name in ("PC 1", "PC 2")
            ]
            xbox = await workstations.register(
                None, "Xbox", zone, equipment_type=EquipmentType.XBOX
            )
            ctx = Desk(app, http, cfg, clock, (first, second), headers, zone, pcs, xbox)
            await ctx.set_time(clock.now)
            yield ctx
        finally:
            async with app.state.resources.engine.begin() as conn:
                for table in ("reservation_bot_events", "reservations"):
                    await conn.execute(
                        text(f"DELETE FROM {table} WHERE client_id IN (:one, :two)"),
                        {"one": first.id, "two": second.id},
                    )
                await conn.execute(
                    text("DELETE FROM workstations WHERE group_id = :zone"), {"zone": zone}
                )


@pytest.mark.api
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_availability_needs_bot_token_but_named_booking_also_needs_client_token(desk):
    """По HTTPS доступность открыта боту без JWT, а именные брони требуют оба токена."""
    named_auth = desk.headers[0]
    search_routes = (
        ("/availability/starts", {"date": "2027-01-01"}),
        ("/availability/durations", {"start": MIDNIGHT.isoformat()}),
        ("/availability", period(MIDNIGHT, MIDNIGHT + HALF_HOUR)),
    )
    for route, params in search_routes:
        params = {**params, "zone_id": desk.zone}
        result = assert_status(
            await desk.http.get(BASE + route, headers={"X-Bot-Token": BOT}, params=params), 200
        )
        assert result["items"]
        if route == "/availability":
            assert {item["id"] for item in result["items"]} == {str(pc.id) for pc in desk.pcs}
        for headers in ({}, {"Authorization": named_auth["Authorization"]}):
            assert_status(await desk.http.get(BASE + route, headers=headers, params=params), 401)
        assert_status(
            await desk.http.get(
                f"http://test{BASE}{route}",
                headers={"X-Bot-Token": BOT, "X-Forwarded-Proto": "https"},
                params=params,
            ),
            403,
        )

    routes = (
        ("GET", BOOKINGS, {}),
        (
            "POST",
            BOOKINGS,
            {
                "json": {
                    "workstation_id": str(uuid.UUID(int=2)),
                    **period(MIDNIGHT, MIDNIGHT + HALF_HOUR),
                }
            },
        ),
        ("POST", f"{BOOKINGS}/{uuid.UUID(int=3)}/cancel", {}),
    )
    for method, route, kwargs in routes:
        headers = {**named_auth, "X-Forwarded-Proto": "https", "Idempotency-Key": "auth"}
        assert_status(
            await desk.http.request(method, f"http://test{BASE}{route}", headers=headers, **kwargs),
            403,
        )
        for auth in (
            {"X-Bot-Token": BOT},
            {"Authorization": named_auth["Authorization"]},
            {**named_auth, "X-Bot-Token": OTHER},
        ):
            headers = {**auth, "Idempotency-Key": "auth"}
            assert_status(
                await desk.http.request(method, BASE + route, headers=headers, **kwargs), 401
            )


@pytest.mark.parametrize(
    "advance",
    [dt.timedelta(), dt.timedelta(microseconds=1)],
    ids=["exactly-30-min", "just-under-30-min"],
)
@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_moscow_midnight_and_minimum_notice(desk, advance):
    """Ровно за 30 минут московская полночь доступна, а на микросекунду позже — нет."""
    await desk.set_time(desk.clock.now + advance)
    starts = "/availability/starts"
    assert (
        assert_status(await desk.get(starts, date="2026-12-31", zone_id=desk.zone), 200)["items"]
        == []
    )
    tomorrow = assert_status(await desk.get(starts, date="2027-01-01", zone_id=desk.zone), 200)[
        "items"
    ]
    assert tomorrow[0] == (MIDNIGHT + (HALF_HOUR if advance else dt.timedelta())).isoformat()
    assert_status(await desk.get(starts, date="2027-01-02", zone_id=desk.zone), 422)

    durations = assert_status(
        await desk.get("/availability/durations", start=MIDNIGHT.isoformat(), zone_id=desk.zone),
        200,
    )["items"]
    assert [option["duration_minutes"] for option in durations] == (
        [] if advance else list(range(30, 301, 30))
    )
    assert all(option["kind"] == "regular" for option in durations)
    places = await desk.get(
        "/availability", zone_id=desk.zone, **period(MIDNIGHT, MIDNIGHT + HALF_HOUR)
    )
    if advance:
        assert assert_status(places, 422)["detail"] == "invalid_booking_period"
        assert (
            assert_status(await desk.create("midnight"), 422)["detail"] == "invalid_booking_period"
        )
    else:
        assert assert_status(places, 200)["items"] == [
            {"id": str(pc.id), "name": pc.name, "zone_id": desk.zone} for pc in desk.pcs
        ]
        row = assert_status(await desk.create("midnight"), 201)
        assert row["workstation_ids"] == [str(desk.pcs[0].id)]
        assert (row["start"], row["end"], row["status"]) == (
            MIDNIGHT.isoformat(),
            (MIDNIGHT + HALF_HOUR).isoformat(),
            "confirmed",
        )

    await desk.set_time(MIDNIGHT)  # UTC всё ещё 31 декабря.
    assert_status(await desk.get(starts, date="2026-12-31", zone_id=desk.zone), 422)
    assert (
        assert_status(await desk.get(starts, date="2027-01-02", zone_id=desk.zone), 200)["items"][0]
        == "2027-01-02T00:00:00+03:00"
    )


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_night_is_only_searchable_and_regular_booking_rejects_invalid_periods(desk):
    """Ночь ищется до 21:00, но запись принимает только один ПК на обычный период."""
    night = MIDNIGHT.replace(hour=21)
    end = dt.datetime(2027, 1, 2, 8, tzinfo=MOSCOW)
    await desk.set_time(night - dt.timedelta(minutes=1))
    dates = ("2027-01-01", "2027-01-02")
    for day, stop in zip(
        dates, ("2027-01-02T08:00:00+03:00", "2027-01-03T08:00:00+03:00"), strict=True
    ):
        start = f"{day}T21:00:00+03:00"
        assert (
            start
            in assert_status(
                await desk.get("/availability/starts", date=day, zone_id=desk.zone), 200
            )["items"]
        )
        options = assert_status(
            await desk.get("/availability/durations", start=start, zone_id=desk.zone), 200
        )["items"]
        assert options[-1] == {"kind": "night", "duration_minutes": 660, "end": stop}
        if day == dates[0]:
            assert len(options) == 1
    assert (
        len(
            assert_status(
                await desk.get("/availability", zone_id=desk.zone, **period(night, end)), 200
            )["items"]
        )
        == 2
    )
    pc = desk.pcs[0]
    assert_status(await desk.create("no-night", **booking(pc, night, 660)), 422)
    await desk.set_time(night)
    assert (
        assert_status(
            await desk.get("/availability/durations", start=night.isoformat(), zone_id=desk.zone),
            200,
        )["items"]
        == []
    )
    assert_status(await desk.get("/availability", zone_id=desk.zone, **period(night, end)), 422)
    regular = night + HALF_HOUR
    for invalid in (
        booking(pc, regular, 29),
        booking(pc, regular, 45),
        booking(pc, regular, 330),
        booking(pc, regular + dt.timedelta(minutes=1)),
        booking(pc, end + dt.timedelta(days=1)),
        {**booking(pc, regular), "workstation_ids": [str(item.id) for item in desk.pcs]},
    ):
        assert_status(await desk.create("invalid-regular", **invalid), 422)
    assert (
        assert_status(await desk.create("xbox", **booking(desk.xbox, regular)), 409)["detail"]
        == "workstation_unavailable"
    )
    assert assert_status(await desk.get(), 200)["items"] == []
    assert not await desk.events()
    assert_status(await desk.create("max-duration", **booking(pc, regular, 300)), 201)


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_stale_selection_replays_and_owner_isolation(desk):
    """Два клиента видят свободные ПК без удержания; повтор и чужая кнопка не меняют бронь."""
    pc, other_pc = desk.pcs
    window = {**period(MIDNIGHT, MIDNIGHT + HALF_HOUR), "zone_id": desk.zone}
    for actor in (0, 1):
        assert str(pc.id) in {
            x["id"]
            for x in assert_status(await desk.get("/availability", actor=actor, **window), 200)[
                "items"
            ]
        }
    payload = booking(pc)
    responses = await asyncio.wait_for(
        asyncio.gather(desk.create("shared", **payload), desk.create("shared", **payload)), 10
    )
    created, duplicate = [assert_status(response, 201) for response in responses]
    assert created == duplicate
    assert created.keys() == {"id", "workstation_ids", "start", "end", "status", "cancelled_at"}
    assert (
        assert_status(await desk.create("shared", **booking(pc, minutes=60)), 409)["detail"]
        == "idempotency_key_conflict"
    )
    assert assert_status(await desk.create("stale", actor=1, **payload), 409) == {
        "detail": "workstation_unavailable"
    }
    assert assert_status(await desk.get(actor=1), 200)["items"] == []
    assert assert_status(await desk.cancel(created["id"], actor=1), 404) == assert_status(
        await desk.cancel(uuid.UUID(int=1), actor=1), 404
    )
    assert [
        x["id"]
        for x in assert_status(await desk.get("/availability", actor=1, **window), 200)["items"]
    ] == [str(other_pc.id)]
    another = assert_status(await desk.create("second-pc", **booking(other_pc)), 201)
    foreign = assert_status(
        await desk.create("shared", actor=1, **booking(other_pc, MIDNIGHT + HALF_HOUR)), 201
    )
    assert assert_status(await desk.get(actor=1), 200)["items"] == [foreign]
    assert set(row["id"] for row in assert_status(await desk.get(actor=2), 200)["items"]) == {
        created["id"],
        another["id"],
    }

    await desk.set_time(MIDNIGHT + dt.timedelta(minutes=1))
    cancelled = assert_status(await desk.cancel(created["id"], "shared", actor=2), 200)
    assert cancelled["status"] == "cancelled"
    assert cancelled == assert_status(await desk.cancel(created["id"], "shared", actor=2), 200)
    assert (
        assert_status(await desk.cancel(created["id"], "new-cancel"), 409)["detail"]
        == "cancellation_unavailable"
    )
    utc_payload = {
        **payload,
        **period(MIDNIGHT.astimezone(dt.UTC), (MIDNIGHT + HALF_HOUR).astimezone(dt.UTC)),
    }
    assert created == assert_status(await desk.create("shared", **utc_payload), 201)
    page = assert_status(await desk.get(limit=1), 200)
    tail = assert_status(await desk.get(limit=1, cursor=page["next_cursor"]), 200)
    assert tail["next_cursor"] is None
    assert page["items"] + tail["items"] == sorted(
        [cancelled, another], key=lambda row: row["id"], reverse=True
    )
    first_bot, second_bot = desk.config.bot_auth_tokens
    assert {
        (row["event_type"], row["actor_bot_id"], row["origin_bot_id"])
        for row in await desk.events()
        if str(row["reservation_id"]) == created["id"]
    } == {("created", first_bot, first_bot), ("cancelled", second_bot, first_bot)}
    assert len(await desk.events()) == 4


@asynccontextmanager
async def reject_event_insert(desk):
    # Ограничение относится только к синтетическому клиенту, остальные транзакции не затрагивает.
    name = f"reject_{uuid.uuid4().hex}"
    client_id = desk.players[0].id
    async with desk.engine.begin() as conn:
        await conn.execute(
            text(
                f"ALTER TABLE reservation_bot_events ADD CONSTRAINT {name} "
                f"CHECK (client_id <> '{client_id}'::uuid) NOT VALID"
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
async def test_event_write_failure_rolls_back_create_and_cancel(desk):
    """Отказ PostgreSQL записать событие откатывает бронь и отмену; тот же ключ можно повторить."""
    async with reject_event_insert(desk):
        assert_status(await desk.create("private-create-key"), 503)
        assert assert_status(await desk.get(), 200)["items"] == []
        assert not await desk.events()
    creation_response = await desk.create("private-create-key")
    created = assert_status(creation_response, 201)
    async with reject_event_insert(desk):
        assert_status(await desk.cancel(created["id"], "private-cancel-key"), 503)
        assert assert_status(await desk.get(), 200)["items"] == [created]
        assert [row["event_type"] for row in await desk.events()] == ["created"]
    cancellation_response = await desk.cancel(created["id"], "private-cancel-key")
    cancelled = assert_status(cancellation_response, 200)
    assert cancelled["status"] == "cancelled"
    places = await desk.get(
        "/availability", zone_id=desk.zone, **period(MIDNIGHT, MIDNIGHT + HALF_HOUR)
    )
    assert str(desk.pcs[0].id) in {place["id"] for place in assert_status(places, 200)["items"]}
    events = await desk.events()
    assert len(events) == 2
    assert {row["event_type"] for row in events} == {"created", "cancelled"}
    commands = {
        "created": ("private-create-key", creation_response),
        "cancelled": ("private-cancel-key", cancellation_response),
    }
    for row in events:
        booking_fields = {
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
            "feed_position",
        }
        assert booking_fields <= row.keys()
        assert all(row[field] is None for field in row.keys() - booking_fields)
        assert row["feed_position"] > 0
        assert str(row["reservation_id"]) == created["id"]
        assert row["client_id"] == desk.players[0].id
        assert row["workstation_ids"] == [str(desk.pcs[0].id)]
        assert (row["start_at"], row["end_at"]) == (MIDNIGHT, MIDNIGHT + HALF_HOUR)
        key, response = commands[row["event_type"]]
        assert row["key_hash"] == sha256(key.encode()).hexdigest()
        assert str(row["request_id"]) == response.headers["x-request-id"]
    positions = {row["event_type"]: row["feed_position"] for row in events}
    assert positions["created"] < positions["cancelled"]


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_operator_and_bot_cannot_both_reserve_the_same_pc(desk):
    """Две конкурирующие записи на один ПК оставляют одну бронь и событие только для записи бота."""
    arrivals = asyncio.Barrier(2)

    async def operator_create():
        await arrivals.wait()
        try:
            return await desk.app.state.reservations.create(
                [desk.pcs[0].id],
                MIDNIGHT,
                MIDNIGHT + HALF_HOUR,
                "operator",
                client_id=desk.players[1].id,
            )
        except ApplicationError as error:
            assert error.code is ErrorCode.CONFLICT
            return None

    async def bot_create():
        await arrivals.wait()
        return await desk.create("race")

    response, operator = await asyncio.wait_for(asyncio.gather(bot_create(), operator_create()), 10)
    assert response.status_code in {201, 409}, response.text
    assert (response.status_code == 201) != (operator is not None)
    mine, theirs = [assert_status(await desk.get(actor=actor), 200)["items"] for actor in (0, 1)]
    assert len(mine) + len(theirs) == 1
    assert len(await desk.events()) == len(mine)


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
@pytest.mark.concurrency
async def test_cancellation_wins_against_activation_that_already_read_confirmed(desk, monkeypatch):
    """Активация со старым состоянием не возвращает отменённую бронь в действующие."""
    created = assert_status(await desk.create("race"), 201)
    reservation_id = uuid.UUID(created["id"])
    activation_read = asyncio.Event()
    cancel_committed = asyncio.Event()
    original = PostgresReservationRepository.save

    async def coordinate_save(self, reservation, **kwargs):
        if reservation.id == reservation_id and reservation.status.value == "active":
            activation_read.set()
            await cancel_committed.wait()
        return await original(self, reservation, **kwargs)

    monkeypatch.setattr(PostgresReservationRepository, "save", coordinate_save)
    service = desk.app.state.reservations
    await desk.set_time(MIDNIGHT + dt.timedelta(minutes=1))

    async def activate():
        with pytest.raises(ApplicationError) as conflict:
            await service.activate(reservation_id)
        assert conflict.value.code is ErrorCode.CONFLICT

    async def cancel():
        await activation_read.wait()
        try:
            return assert_status(await desk.cancel(reservation_id), 200)
        finally:
            cancel_committed.set()

    _, cancelled = await asyncio.wait_for(asyncio.gather(activate(), cancel()), 10)
    assert cancelled["status"] == "cancelled"
    assert assert_status(await desk.get(), 200)["items"] == [cancelled]
    assert sorted(row["event_type"] for row in await desk.events()) == ["cancelled", "created"]


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.redis
async def test_activated_reservation_cannot_be_cancelled_by_its_owner(desk):
    """После активации даже владелец не может отменить бронь, событие отмены не появляется."""
    created = assert_status(await desk.create("active"), 201)
    await desk.set_time(MIDNIGHT)
    await desk.app.state.reservations.activate(uuid.UUID(created["id"]))
    assert (
        assert_status(await desk.cancel(created["id"]), 409)["detail"] == "cancellation_unavailable"
    )
    rows = assert_status(await desk.get(), 200)["items"]
    assert [(row["id"], row["status"]) for row in rows] == [(created["id"], "active")]
    assert [row["event_type"] for row in await desk.events()] == ["created"]
