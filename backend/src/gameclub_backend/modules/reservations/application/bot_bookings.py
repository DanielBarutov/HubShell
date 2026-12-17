import datetime as dt
import hashlib
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar, Literal, Protocol
from zoneinfo import ZoneInfo

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.reservations.application.ports import Clock
from gameclub_backend.modules.reservations.application.service import ReservationService, UtcClock
from gameclub_backend.modules.reservations.domain import Reservation, ReservationStatus
from gameclub_backend.modules.workstations.application.ports import BookingPc

# shortcut: HubShell currently serves one Moscow-time club; use a club setting for multiple sites.
CLUB_TIME = ZoneInfo("Europe/Moscow")
STEP = dt.timedelta(minutes=30)
MAX_DURATION = 10 * STEP
DAY = dt.timedelta(days=1)
Position = tuple[dt.datetime, uuid.UUID]


@dataclass(frozen=True)
class BookingActor:
    client_id: uuid.UUID
    bot_id: str


@dataclass(frozen=True)
class GuestBookingActor:
    bot_id: str
    owner_key: str = field(repr=False)
    client_id: ClassVar[None] = None


type BookingOwner = BookingActor | GuestBookingActor


@dataclass(frozen=True)
class Booking:
    id: uuid.UUID
    workstation_ids: tuple[uuid.UUID, ...]
    start: dt.datetime
    end: dt.datetime
    status: ReservationStatus
    cancelled_at: dt.datetime | None

    @classmethod
    def from_reservation(cls, reservation: Reservation) -> "Booking":
        return cls(
            reservation.id,
            reservation.workstation_ids,
            reservation.start_at.astimezone(CLUB_TIME),
            reservation.end_at.astimezone(CLUB_TIME),
            reservation.status,
            reservation.cancelled_at.astimezone(dt.UTC) if reservation.cancelled_at else None,
        )


@dataclass(frozen=True)
class BookingDuration:
    kind: Literal["regular", "night"]
    duration_minutes: int
    end: dt.datetime


@dataclass(frozen=True)
class BookingEvent:
    id: uuid.UUID
    actor: BookingOwner
    origin_bot_id: str | None
    key_hash: str
    fingerprint: str
    request_id: uuid.UUID
    happened_at: dt.datetime
    booking: Booking
    staff_chat_id: int | None = None
    staff_user_id: int | None = None
    staff_cancel_reason: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class BookingStatus:
    booking: Booking
    reason: str | None = field(default=None, repr=False)


class BotEventType(StrEnum):
    CREATED = "created"
    CANCELLED = "cancelled"
    STAFF_CANCELLED = "staff_cancelled"
    NIGHT_PENDING = "night_pending"
    NIGHT_APPROVED = "night_approved"
    NIGHT_REJECTED = "night_rejected"
    NIGHT_WITHDRAWN = "night_withdrawn"
    NIGHT_UNAVAILABLE = "night_unavailable"


@dataclass(frozen=True)
class BotEvent:
    id: uuid.UUID
    type: BotEventType
    happened_at: dt.datetime
    reservation_id: uuid.UUID | None
    night_request_id: uuid.UUID | None
    reason_code: str | None


@dataclass(frozen=True)
class StaffBotEvent(BotEvent):
    workstation_ids: tuple[uuid.UUID, ...]
    start: dt.datetime
    end: dt.datetime


@dataclass(frozen=True)
class ClientBotEvent(BotEvent):
    reason: str | None = field(repr=False)


@dataclass(frozen=True)
class BotEventPage:
    items: list[StaffBotEvent | ClientBotEvent]
    next_cursor: uuid.UUID | None
    has_more: bool


class BotBookingStore(Protocol):
    def booking_transaction(
        self, actor: BookingOwner, key_hash: str
    ) -> AbstractAsyncContextManager[None]: ...

    def lock_workstation(self, workstation_id: uuid.UUID) -> AbstractAsyncContextManager[None]: ...

    async def booking_event(self, actor: BookingOwner, key_hash: str) -> BookingEvent | None: ...

    async def has_unfinished_guest_booking(
        self, actor: GuestBookingActor, now: dt.datetime
    ) -> bool: ...

    async def booking_origin(
        self, reservation_id: uuid.UUID, client_id: uuid.UUID
    ) -> str | None: ...

    async def record_booking_event(self, event: BookingEvent) -> None: ...

    async def owned_booking_status(
        self, actor: BookingOwner, reservation_id: uuid.UUID
    ) -> BookingStatus | None: ...

    async def list_bot_events(
        self, origin_bot_id: str | None, cursor: uuid.UUID | None, limit: int
    ) -> list[StaffBotEvent | ClientBotEvent]: ...

    async def list_owned_bookings(
        self, client_id: uuid.UUID, before: Position | None, limit: int
    ) -> list[Reservation]: ...

    async def lock_owned_booking(
        self, actor: BookingOwner, reservation_id: uuid.UUID
    ) -> Reservation | None: ...

    async def save(
        self, reservation: Reservation, *, expected: Reservation | None = None
    ) -> Reservation: ...


@dataclass
class _Availability:
    pcs: list[BookingPc]
    paid_ends: dict[uuid.UUID, dt.datetime]
    reservations: dict[uuid.UUID, list[Reservation]]

    def available(self, pc_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> bool:
        paid_end = self.paid_ends.get(pc_id)
        return (paid_end is None or start >= paid_end) and not any(
            item.overlaps(start, end) for item in self.reservations.get(pc_id, ())
        )


class BotBookings:
    def __init__(
        self,
        reservations: ReservationService,
        store: BotBookingStore,
        pcs: Callable[[dt.datetime, uuid.UUID | None], Awaitable[list[BookingPc]]],
        paid_end: Callable[[uuid.UUID], Awaitable[dt.datetime | None]],
        enabled: Callable[[uuid.UUID], Awaitable[bool]],
        clock: Clock | None = None,
    ) -> None:
        self._reservations = reservations
        self._store = store
        self._pcs = pcs
        self._paid_end = paid_end
        self._enabled = enabled
        self._clock = clock or UtcClock()

    async def starts(
        self, actor: BookingActor | None, date: dt.date, zone_id: str | None
    ) -> list[dt.datetime]:
        await self._check_client(actor)
        now = self._clock.now().astimezone(CLUB_TIME)
        if date not in (now.date(), now.date() + DAY):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_booking_date")
        midnight = dt.datetime.combine(date, dt.time(), CLUB_TIME)
        slots = [
            (start, start + STEP)
            for index in range(48)
            if (start := midnight + index * STEP) >= now + STEP
        ]
        night = _night_end(midnight.replace(hour=21), now)
        if night is not None:
            slots.append((midnight.replace(hour=21), night))
        if not slots:
            return []
        snapshot = await self._snapshot(
            now, min(start for start, _ in slots), max(end for _, end in slots), zone_id
        )
        return sorted(
            {
                start
                for start, end in slots
                if any(snapshot.available(pc.id, start, end) for pc in snapshot.pcs)
            }
        )

    async def durations(
        self, actor: BookingActor | None, start: dt.datetime, zone_id: str | None
    ) -> list[BookingDuration]:
        await self._check_client(actor)
        now = self._clock.now().astimezone(CLUB_TIME)
        start = _valid_start(start, now)
        options = (
            [
                BookingDuration("regular", minutes, start + dt.timedelta(minutes=minutes))
                for minutes in range(30, 301, 30)
            ]
            if start >= now + STEP
            else []
        )
        night = _night_end(start, now)
        if night is not None:
            options.append(
                BookingDuration("night", int((night - start) / dt.timedelta(minutes=1)), night)
            )
        if not options:
            return []
        snapshot = await self._snapshot(now, start, options[-1].end, zone_id)
        return [
            option
            for option in options
            if any(snapshot.available(pc.id, start, option.end) for pc in snapshot.pcs)
        ]

    async def available_pcs(
        self, actor: BookingActor | None, start: dt.datetime, end: dt.datetime, zone_id: str | None
    ) -> list[BookingPc]:
        await self._check_client(actor)
        now = self._clock.now().astimezone(CLUB_TIME)
        start, end = _valid_period(start, end, now, allow_night=True)
        snapshot = await self._snapshot(now, start, end, zone_id)
        return [pc for pc in snapshot.pcs if snapshot.available(pc.id, start, end)]

    async def list_owned(
        self, actor: BookingActor, before: Position | None, limit: int
    ) -> tuple[list[Booking], Position | None]:
        await self._check_client(actor)
        rows = await self._store.list_owned_bookings(actor.client_id, before, limit + 1)
        next_position = (
            (rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
        )
        return [Booking.from_reservation(row) for row in rows[:limit]], next_position

    async def get(self, actor: BookingOwner, reservation_id: uuid.UUID) -> BookingStatus:
        await self._check_client(actor)
        status = await self._store.owned_booking_status(actor, reservation_id)
        if status is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "reservation_not_found")
        return status

    async def events(
        self, origin_bot_id: str | None, cursor: uuid.UUID | None, limit: int
    ) -> BotEventPage:
        if not 1 <= limit <= 100:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_event_limit")
        rows = await self._store.list_bot_events(origin_bot_id, cursor, limit + 1)
        items = rows[:limit]
        return BotEventPage(items, items[-1].id if items else cursor, len(rows) > limit)

    async def create(
        self,
        actor: BookingOwner,
        key: str,
        request_id: uuid.UUID,
        workstation_id: uuid.UUID,
        start: dt.datetime,
        end: dt.datetime,
    ) -> Booking:
        if start.tzinfo is None or end.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_booking_period")
        key_hash = _digest(key)
        utc_start, utc_end = start.astimezone(dt.UTC), end.astimezone(dt.UTC)
        fingerprint = _digest(
            f"create:{workstation_id}:{utc_start.isoformat()}:{utc_end.isoformat()}"
        )
        async with self._store.booking_transaction(actor, key_hash):
            await self._check_client(actor)
            repeated = await self._repeat(actor, key_hash, fingerprint)
            if repeated is not None:
                return repeated
            async with self._store.lock_workstation(workstation_id):
                now = self._clock.now()
                start, end = _valid_period(start, end, now.astimezone(CLUB_TIME), allow_night=False)
                if isinstance(
                    actor, GuestBookingActor
                ) and await self._store.has_unfinished_guest_booking(actor, now):
                    raise ApplicationError(ErrorCode.CONFLICT, "guest_booking_already_open")
                if not await self._pcs(now, workstation_id):
                    raise ApplicationError(ErrorCode.CONFLICT, "workstation_unavailable")
                try:
                    reservation = await self._reservations.create(
                        [workstation_id],
                        start,
                        end,
                        (
                            f"bot:{actor.bot_id}:{actor.client_id}"
                            if isinstance(actor, BookingActor)
                            else f"bot:{actor.bot_id}:guest"
                        ),
                        client_id=actor.client_id,
                    )
                except ApplicationError as error:
                    if error.code not in {ErrorCode.CONFLICT, ErrorCode.NOT_FOUND}:
                        raise
                    raise ApplicationError(ErrorCode.CONFLICT, "workstation_unavailable") from None
                booking = Booking.from_reservation(reservation)
                await self._store.record_booking_event(
                    BookingEvent(
                        uuid.uuid4(),
                        actor,
                        actor.bot_id,
                        key_hash,
                        fingerprint,
                        request_id,
                        reservation.created_at,
                        booking,
                    )
                )
                return booking

    async def cancel(
        self, actor: BookingOwner, key: str, request_id: uuid.UUID, reservation_id: uuid.UUID
    ) -> Booking:
        key_hash = _digest(key)
        fingerprint = _digest(f"cancel:{reservation_id}")
        async with self._store.booking_transaction(actor, key_hash):
            await self._check_client(actor)
            repeated = await self._repeat(actor, key_hash, fingerprint)
            if repeated is not None:
                return repeated
            reservation = await self._store.lock_owned_booking(actor, reservation_id)
            if reservation is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "reservation_not_found")
            now = self._clock.now()
            if reservation.status is not ReservationStatus.CONFIRMED:
                raise ApplicationError(ErrorCode.CONFLICT, "cancellation_unavailable")
            cancelled = await self._store.save(reservation.cancel(now), expected=reservation)
            booking = Booking.from_reservation(cancelled)
            origin = (
                await self._store.booking_origin(reservation_id, actor.client_id)
                if isinstance(actor, BookingActor)
                else actor.bot_id
            )
            await self._store.record_booking_event(
                BookingEvent(
                    uuid.uuid4(), actor, origin, key_hash, fingerprint, request_id, now, booking
                )
            )
            return booking

    async def _check_client(self, actor: BookingOwner | None) -> None:
        if isinstance(actor, BookingActor) and not await self._enabled(actor.client_id):
            raise ApplicationError(ErrorCode.UNAUTHENTICATED, "Invalid bot access token")

    async def _repeat(self, actor: BookingOwner, key_hash: str, fingerprint: str) -> Booking | None:
        event = await self._store.booking_event(actor, key_hash)
        if event is None:
            return None
        if event.fingerprint != fingerprint:
            raise ApplicationError(ErrorCode.CONFLICT, "idempotency_key_conflict")
        return event.booking

    async def _snapshot(
        self, now: dt.datetime, start: dt.datetime, end: dt.datetime, zone_id: str | None
    ) -> _Availability:
        pcs = [pc for pc in await self._pcs(now, None) if zone_id is None or pc.zone_id == zone_id]
        snapshot = _Availability(sorted(pcs, key=lambda pc: (pc.zone_id, pc.name, pc.id)), {}, {})
        if pcs:
            for item in await self._reservations.list(start, end):
                if item.status in {ReservationStatus.CONFIRMED, ReservationStatus.ACTIVE}:
                    for pc_id in item.workstation_ids:
                        snapshot.reservations.setdefault(pc_id, []).append(item)
            # shortcut: one paid-session lookup per PC; batch through Sessions if club size grows.
            for pc in pcs:
                paid_end = await self._paid_end(pc.id)
                if paid_end is not None:
                    snapshot.paid_ends[pc.id] = paid_end
        return snapshot


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _valid_start(start: dt.datetime, now: dt.datetime) -> dt.datetime:
    if start.tzinfo is None or not now - DAY <= start <= now + 2 * DAY:
        raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_booking_start")
    start = start.astimezone(CLUB_TIME)
    if (
        start.date() not in (now.date(), now.date() + DAY)
        or start.time().minute % 30
        or start.second
        or start.microsecond
    ):
        raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_booking_start")
    return start


def _night_end(start: dt.datetime, now: dt.datetime) -> dt.datetime | None:
    if start.time() == dt.time(21) and start > now:
        return dt.datetime.combine(start.date() + DAY, dt.time(8), CLUB_TIME)
    return None


def _valid_period(
    start: dt.datetime, end: dt.datetime, now: dt.datetime, *, allow_night: bool
) -> tuple[dt.datetime, dt.datetime]:
    start = _valid_start(start, now)
    if end.tzinfo is not None:
        duration = end - start
        if (
            start >= now + STEP
            and STEP <= duration <= MAX_DURATION
            and duration % STEP == dt.timedelta()
        ):
            return start, end.astimezone(CLUB_TIME)
        if allow_night and end == _night_end(start, now):
            return start, end.astimezone(CLUB_TIME)
    raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_booking_period")
