import datetime as dt
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal, Protocol

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.reservations.application.bot_bookings import (
    CLUB_TIME,
    Booking,
    BookingActor,
    BookingEvent,
    BookingOwner,
    GuestBookingActor,
    Position,
    _digest,
    _night_end,
    _valid_start,
)
from gameclub_backend.modules.reservations.application.ports import Clock
from gameclub_backend.modules.reservations.application.service import ReservationService, UtcClock
from gameclub_backend.modules.reservations.domain import Reservation, ReservationStatus
from gameclub_backend.modules.workstations.application.ports import BookingPc


class NightStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class NightRequest:
    id: uuid.UUID
    owner: BookingOwner
    pc: BookingPc
    start: dt.datetime
    end: dt.datetime
    created_at: dt.datetime
    status: NightStatus = NightStatus.PENDING
    reservation_id: uuid.UUID | None = None
    reason_code: str | None = None

    def at(self, now: dt.datetime) -> "NightRequest":
        # shortcut: derive expiry on reads; persist if delivery must work without reconciliation.
        if self.status is NightStatus.PENDING and now >= self.start:
            return replace(self, status=NightStatus.EXPIRED)
        return self


@dataclass(frozen=True)
class MaxStaff:
    chat_id: int
    user_id: int

    @property
    def audit_id(self) -> str:
        # Not a valid client bot identity.
        return f"staff:max:{self.chat_id}:{self.user_id}"


@dataclass
class NightRequestConflict(Exception):
    code: str
    current: NightRequest


class NightRequestStore(Protocol):
    def booking_transaction(
        self, actor: BookingOwner | MaxStaff, key_hash: str
    ) -> AbstractAsyncContextManager[None]: ...

    def lock_workstation(self, workstation_id: uuid.UUID) -> AbstractAsyncContextManager[None]: ...

    async def night_repeat(
        self, actor: BookingOwner | MaxStaff, key_hash: str, fingerprint: str
    ) -> NightRequest | None: ...

    async def night_request(
        self, request_id: uuid.UUID, actor: BookingOwner | None, *, lock: bool = False
    ) -> NightRequest | None: ...

    async def has_unfinished_guest_booking(
        self, actor: GuestBookingActor, now: dt.datetime
    ) -> bool: ...

    async def list_night_requests(
        self,
        client_id: uuid.UUID | None,
        now: dt.datetime,
        before: Position | None,
        limit: int,
    ) -> list[NightRequest]: ...

    async def add_night_request(self, request: NightRequest) -> bool: ...

    async def save_night_result(
        self,
        request: NightRequest,
        actor: BookingOwner | MaxStaff,
        key_hash: str,
        fingerprint: str,
        request_id: uuid.UUID,
        now: dt.datetime,
    ) -> None: ...

    async def lock_origin_booking(
        self, reservation_id: uuid.UUID
    ) -> tuple[Reservation, BookingOwner] | None: ...

    async def staff_cancel_repeat(
        self, staff: MaxStaff, key_hash: str, fingerprint: str
    ) -> Booking | None: ...

    async def save(
        self, reservation: Reservation, *, expected: Reservation | None = None
    ) -> Reservation: ...

    async def record_booking_event(self, event: BookingEvent) -> None: ...


class NightRequests:
    def __init__(
        self,
        reservations: ReservationService,
        store: NightRequestStore,
        pcs: Callable[[dt.datetime, uuid.UUID | None], Awaitable[list[BookingPc]]],
        enabled: Callable[[uuid.UUID], Awaitable[bool]],
        staff_chat_id: int | None,
        staff_user_ids: frozenset[int],
        clock: Clock | None = None,
    ) -> None:
        self._reservations = reservations
        self._store = store
        self._pcs = pcs
        self._enabled = enabled
        self._staff_chat_id = staff_chat_id
        self._staff_user_ids = staff_user_ids
        self._clock = clock or UtcClock()

    def staff_allowed(self, staff: MaxStaff) -> bool:
        return staff.chat_id == self._staff_chat_id and staff.user_id in self._staff_user_ids

    async def _check_client(self, actor: BookingOwner) -> None:
        if isinstance(actor, BookingActor) and not await self._enabled(actor.client_id):
            raise ApplicationError(ErrorCode.UNAUTHENTICATED, "Invalid bot access token")

    async def get(self, actor: BookingOwner, request_id: uuid.UUID) -> NightRequest:
        await self._check_client(actor)
        return (await self._load(request_id, actor)).at(self._clock.now())

    async def list(
        self, actor: BookingActor | None, before: Position | None, limit: int
    ) -> tuple[list[NightRequest], Position | None]:
        if actor is not None:
            await self._check_client(actor)
        now = self._clock.now()
        rows = await self._store.list_night_requests(
            actor.client_id if actor else None, now, before, limit + 1
        )
        position = (rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
        return [row.at(now) for row in rows[:limit]], position

    async def submit(
        self,
        actor: BookingOwner,
        key: str,
        correlation_id: uuid.UUID,
        workstation_id: uuid.UUID,
        start: dt.datetime,
    ) -> NightRequest:
        if start.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_booking_start")
        key_hash = _digest(key)
        fingerprint = _digest(
            f"night-submit:{workstation_id}:{start.astimezone(dt.UTC).isoformat()}"
        )
        async with self._store.booking_transaction(actor, key_hash):
            await self._check_client(actor)
            repeated = await self._store.night_repeat(actor, key_hash, fingerprint)
            if repeated is not None:
                return repeated
            now = self._clock.now()
            start = _valid_start(start, now.astimezone(CLUB_TIME))
            end = _night_end(start, now.astimezone(CLUB_TIME))
            if end is None:
                raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_night_period")
            if isinstance(
                actor, GuestBookingActor
            ) and await self._store.has_unfinished_guest_booking(actor, now):
                raise ApplicationError(ErrorCode.CONFLICT, "guest_booking_already_open")
            pcs = await self._pcs(now, workstation_id)
            if not pcs:
                raise ApplicationError(ErrorCode.CONFLICT, "workstation_unavailable")
            request = NightRequest(uuid.uuid4(), actor, pcs[0], start, end, now)
            if not await self._store.add_night_request(request):
                raise ApplicationError(ErrorCode.CONFLICT, "night_request_already_pending")
            await self._store.save_night_result(
                request, actor, key_hash, fingerprint, correlation_id, now
            )
            # The insert can wait for a competing submission or decision.
            now = self._clock.now().astimezone(CLUB_TIME)
            _valid_start(start, now)
            if _night_end(start, now) is None:
                raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_night_period")
            return request

    async def withdraw(
        self, actor: BookingOwner, key: str, correlation_id: uuid.UUID, request_id: uuid.UUID
    ) -> NightRequest:
        key_hash, fingerprint = _digest(key), _digest(f"night-withdraw:{request_id}")
        async with self._store.booking_transaction(actor, key_hash):
            await self._check_client(actor)
            repeated = await self._store.night_repeat(actor, key_hash, fingerprint)
            if repeated is not None:
                return repeated
            request = await self._load(request_id, actor, lock=True)
            now = self._clock.now()
            self._require_pending(request, now)
            result = replace(request, status=NightStatus.WITHDRAWN)
            await self._store.save_night_result(
                result, actor, key_hash, fingerprint, correlation_id, now
            )
            self._require_pending(request, self._clock.now())
            return result

    async def decide(
        self,
        staff: MaxStaff,
        key: str,
        correlation_id: uuid.UUID,
        request_id: uuid.UUID,
        decision: Literal["approve", "reject"],
        reason_code: Literal["declined"] | None,
    ) -> NightRequest:
        if not self.staff_allowed(staff):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "max_staff_forbidden")
        if (decision, reason_code) not in {("approve", None), ("reject", "declined")}:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_night_decision")
        key_hash = _digest(key)
        fingerprint = _digest(f"night-decision:{request_id}:{decision}:{reason_code}")
        async with self._store.booking_transaction(staff, key_hash):
            repeated = await self._store.night_repeat(staff, key_hash, fingerprint)
            if repeated is not None:
                return repeated
            request = await self._load(request_id, None, lock=True)
            self._require_pending(request, self._clock.now())
            if decision == "reject":
                result = replace(request, status=NightStatus.REJECTED, reason_code=reason_code)
            else:
                async with self._store.lock_workstation(request.pc.id):
                    now = self._clock.now()
                    self._require_pending(request, now)
                    result = await self._approve(request, now)
            await self._store.save_night_result(
                result, staff, key_hash, fingerprint, correlation_id, self._clock.now()
            )
            # Roll back any booking/event if the cutoff passed during the checks or writes.
            self._require_pending(request, self._clock.now())
            return result

    async def cancel_booking(
        self,
        staff: MaxStaff,
        key: str,
        correlation_id: uuid.UUID,
        reservation_id: uuid.UUID,
        reason: str,
    ) -> Booking:
        if not self.staff_allowed(staff):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "max_staff_forbidden")
        # A single printable line; consumers must send it without markup parsing.
        if (
            not 1 <= len(reason) <= 240
            or not reason.isprintable()
            or "<" in reason
            or ">" in reason
        ):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_cancellation_reason")
        reason = reason.strip()
        if not reason:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_cancellation_reason")
        key_hash = _digest(key)
        fingerprint = _digest(f"staff-cancel:{reservation_id}:{reason}")
        async with self._store.booking_transaction(staff, key_hash):
            repeated = await self._store.staff_cancel_repeat(staff, key_hash, fingerprint)
            if repeated is not None:
                return repeated
            origin = await self._store.lock_origin_booking(reservation_id)
            if origin is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "reservation_not_found")
            reservation, owner = origin
            if reservation.status is not ReservationStatus.CONFIRMED:
                raise ApplicationError(ErrorCode.CONFLICT, "cancellation_unavailable")
            now = self._clock.now()
            cancelled = await self._store.save(reservation.cancel(now), expected=reservation)
            booking = Booking.from_reservation(cancelled)
            await self._store.record_booking_event(
                BookingEvent(
                    uuid.uuid4(),
                    replace(owner, bot_id=staff.audit_id),
                    owner.bot_id,
                    key_hash,
                    fingerprint,
                    correlation_id,
                    now,
                    booking,
                    staff.chat_id,
                    staff.user_id,
                    reason,
                )
            )
            return booking

    async def _approve(self, request: NightRequest, now: dt.datetime) -> NightRequest:
        if await self._pcs(now, request.pc.id):
            try:
                reservation = await self._reservations.create(
                    [request.pc.id],
                    request.start,
                    request.end,
                    "bot:max-staff",
                    client_id=request.owner.client_id,
                )
            except ApplicationError as error:
                if error.code is not ErrorCode.CONFLICT:
                    raise ApplicationError(
                        ErrorCode.DEPENDENCY_UNAVAILABLE, "night_decision_failed"
                    ) from error
            else:
                return replace(request, status=NightStatus.APPROVED, reservation_id=reservation.id)
        return replace(
            request, status=NightStatus.UNAVAILABLE, reason_code="workstation_unavailable"
        )

    async def _load(
        self, request_id: uuid.UUID, actor: BookingOwner | None, *, lock: bool = False
    ) -> NightRequest:
        request = await self._store.night_request(request_id, actor, lock=lock)
        if request is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "reservation_request_not_found")
        return request

    @staticmethod
    def _require_pending(request: NightRequest, now: dt.datetime) -> None:
        current = request.at(now)
        if current.status is NightStatus.PENDING:
            return
        code = (
            "reservation_request_expired"
            if current.status is NightStatus.EXPIRED
            else "reservation_request_already_resolved"
        )
        raise NightRequestConflict(code, current)
