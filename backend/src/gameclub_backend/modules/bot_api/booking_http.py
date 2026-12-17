import asyncio
import datetime as dt
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request, Security
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.rate_limit import FixedWindowRateLimit
from gameclub_backend.modules.bot_api.account_http import (
    _ACCESS,
    _BOTH_TOKENS,
    validate_client_access,
)
from gameclub_backend.modules.bot_api.auth_http import AuthError, BotCredentials, BotSecureRoute
from gameclub_backend.modules.reservations.application.bot_bookings import (
    Booking,
    BookingActor,
    BookingDuration,
    BookingStatus,
    BotBookings,
    GuestBookingActor,
    Position,
)
from gameclub_backend.modules.reservations.application.night_requests import (
    NightRequest,
    NightRequestConflict,
    NightRequests,
    NightStatus,
)
from gameclub_backend.modules.workstations.application.ports import BookingPc

_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def _read_time(value: object) -> dt.datetime:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise ValueError("Expected RFC 3339 timestamp")
    # Normalize before using instants as idempotency input and comparing periods.
    try:
        return dt.datetime.fromisoformat(value.upper()).astimezone(dt.UTC)
    except (ValueError, OverflowError):
        raise ValueError("Invalid timestamp") from None


Timestamp = Annotated[AwareDatetime, BeforeValidator(_read_time)]
IdempotencyKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"),
]
GuestRef = Annotated[str, Header(alias="X-Bot-Guest-Ref", pattern=r"^[0-9a-f]{64}$")]
_AVAILABILITY_TOKENS = {"security": ({"BotAuthToken": []}, _BOTH_TOKENS["security"][0])}


class _Query(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _ZoneQuery(_Query):
    zone_id: str | None = Field(default=None, min_length=1, max_length=64)


def _read_date(value: object) -> dt.date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Expected YYYY-MM-DD")
    return dt.date.fromisoformat(value)


class StartsQuery(_ZoneQuery):
    date: Annotated[dt.date, BeforeValidator(_read_date)]


class DurationsQuery(_ZoneQuery):
    start: Timestamp


class AvailabilityQuery(DurationsQuery):
    end: Timestamp


class BookingsQuery(_Query):
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=69)


class CreateBooking(_Query):
    workstation_id: uuid.UUID
    start: Timestamp
    end: Timestamp


class SubmitNightRequest(_Query):
    workstation_id: uuid.UUID
    start: Timestamp


@dataclass(frozen=True)
class NightRequestView:
    id: uuid.UUID
    workstation_id: uuid.UUID
    workstation_name: str
    zone_id: str
    start: dt.datetime
    end: dt.datetime
    created_at: dt.datetime
    expires_at: dt.datetime
    status: NightStatus
    reservation_id: uuid.UUID | None
    reason_code: str | None

    @classmethod
    def from_request(cls, request: NightRequest) -> "NightRequestView":
        return cls(
            request.id,
            request.pc.id,
            request.pc.name,
            request.pc.zone_id,
            request.start,
            request.end,
            request.created_at,
            request.start,
            request.status,
            request.reservation_id,
            request.reason_code,
        )


@dataclass(frozen=True)
class NightRequestsPage:
    items: list[NightRequestView]
    next_cursor: str | None


class NightConflictDetail(BaseModel):
    code: str
    request: NightRequestView


class NightConflictResponse(BaseModel):
    detail: str | NightConflictDetail


@dataclass(frozen=True)
class Starts:
    items: list[dt.datetime]


@dataclass(frozen=True)
class Durations:
    items: list[BookingDuration]


@dataclass(frozen=True)
class AvailablePcs:
    items: list[BookingPc]


@dataclass(frozen=True)
class BookingsPage:
    items: list[Booking]
    next_cursor: str | None


class _BotBookingRoute(BotSecureRoute):
    invalid_request = "invalid_booking_request"
    unavailable = "Bot booking temporarily unavailable"
    log_operation = "bot_booking"


def _cursor(position: Position) -> str:
    return f"{position[0].astimezone(dt.UTC).isoformat()}|{position[1]}"


def _parse_cursor(cursor: str | None) -> Position | None:
    if cursor is None:
        return None
    try:
        timestamp, _, reservation_id = cursor.partition("|")
        position = (_read_time(timestamp), uuid.UUID(reservation_id))
        if _cursor(position) == cursor:
            return position
    except ValueError:
        pass
    raise HTTPException(422, _BotBookingRoute.invalid_request)


def _command_id(request: Request) -> uuid.UUID:
    if request.query_params or len(request.headers.getlist("idempotency-key")) != 1:
        raise HTTPException(422, _BotBookingRoute.invalid_request)
    request_id = getattr(request.state, "request_id", "")
    if re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", request_id):
        return uuid.UUID(request_id)
    return uuid.uuid4()


async def _booking_result[T](operation: Awaitable[T]) -> T:
    try:
        return await operation
    except ApplicationError as error:
        status = {
            ErrorCode.INVALID_ARGUMENT: 422,
            ErrorCode.UNAUTHENTICATED: 401,
            ErrorCode.PERMISSION_DENIED: 403,
            ErrorCode.NOT_FOUND: 404,
            ErrorCode.CONFLICT: 409,
        }.get(error.code)
        if status is None:
            raise HTTPException(503, _BotBookingRoute.unavailable) from None
        raise HTTPException(status, error.message) from None


async def night_result(operation: Awaitable[NightRequest]) -> NightRequestView:
    try:
        return NightRequestView.from_request(await _booking_result(operation))
    except NightRequestConflict as error:
        conflict = NightConflictDetail(
            code=error.code, request=NightRequestView.from_request(error.current)
        )
        raise HTTPException(409, conflict.model_dump(mode="json")) from None


async def night_page(
    operation: Awaitable[tuple[list[NightRequest], Position | None]],
) -> NightRequestsPage:
    rows, position = await _booking_result(operation)
    return NightRequestsPage(
        [NightRequestView.from_request(row) for row in rows],
        _cursor(position) if position is not None else None,
    )


def create_booking_router(
    credentials: BotCredentials,
    validate_access: Callable[[str, str], uuid.UUID] | None,
    bookings: BotBookings | None,
    read_limit: FixedWindowRateLimit,
    write_limit: FixedWindowRateLimit,
    night_requests: NightRequests | None,
    *,
    guest_read_limit: FixedWindowRateLimit,
    guest_write_limit: FixedWindowRateLimit,
) -> APIRouter:
    router = APIRouter(
        prefix="/api/bot/v1",
        tags=["bot"],
        route_class=_BotBookingRoute,
        responses={
            401: {"model": AuthError, "description": "Invalid authentication"},
            403: {"model": AuthError, "description": "HTTPS required"},
            404: {"model": AuthError, "description": "Reservation not found"},
            409: {"model": AuthError, "description": "Booking conflict"},
            422: {"model": AuthError, "description": "Invalid booking request"},
            429: {
                "model": AuthError,
                "description": "Bot quota exceeded",
                "headers": {"Retry-After": {"schema": {"type": "integer"}}},
            },
            503: {"model": AuthError, "description": "Bot booking unavailable"},
        },
    )

    async def require_service(
        request: Request, bot_id: str, guest: GuestBookingActor | None = None
    ) -> BotBookings:
        if bookings is None:
            raise HTTPException(503, _BotBookingRoute.unavailable)
        if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise HTTPException(422, _BotBookingRoute.invalid_request)
        limiter = read_limit if request.method == "GET" else write_limit
        retry_after = 0
        async with asyncio.timeout(1):
            if guest is not None:
                sender_limit = guest_read_limit if request.method == "GET" else guest_write_limit
                retry_after = await sender_limit.reserve(f"{bot_id}:{guest.owner_key}")
            if not retry_after:
                retry_after = await limiter.reserve(bot_id)
        if retry_after:
            raise HTTPException(
                429, "Bot booking rate limit exceeded", headers={"Retry-After": str(retry_after)}
            )
        return bookings

    async def require_actor(
        request: Request,
        bot_id: Annotated[str, Security(credentials)],
        access: Annotated[HTTPAuthorizationCredentials | None, Security(_ACCESS)],
    ) -> tuple[BookingActor, BotBookings]:
        client_id = validate_client_access(
            request, access, bot_id, validate_access, _BotBookingRoute.unavailable
        )
        return BookingActor(client_id, bot_id), await require_service(request, bot_id)

    async def require_search(
        request: Request,
        bot_id: Annotated[str, Security(credentials)],
        access: Annotated[HTTPAuthorizationCredentials | None, Security(_ACCESS)],
    ) -> tuple[BookingActor | None, BotBookings]:
        actor = None
        if "authorization" in request.headers:
            client_id = validate_client_access(
                request, access, bot_id, validate_access, _BotBookingRoute.unavailable
            )
            actor = BookingActor(client_id, bot_id)
        return actor, await require_service(request, bot_id)

    async def require_guest(
        request: Request,
        bot_id: Annotated[str, Security(credentials)],
        sender: GuestRef,
    ) -> tuple[GuestBookingActor, BotBookings]:
        if "authorization" in request.headers or "x-max-staff-token" in request.headers:
            raise HTTPException(401, "Supply only the client bot service credential")
        if len(request.headers.getlist("x-bot-guest-ref")) != 1:
            raise HTTPException(422, _BotBookingRoute.invalid_request)
        actor = GuestBookingActor(bot_id, sha256(bytes.fromhex(sender)).hexdigest())
        return actor, await require_service(request, bot_id, actor)

    Context = Annotated[tuple[BookingActor, BotBookings], Security(require_actor)]
    SearchContext = Annotated[tuple[BookingActor | None, BotBookings], Security(require_search)]
    GuestContext = Annotated[tuple[GuestBookingActor, BotBookings], Security(require_guest)]

    @router.get("/availability/starts", openapi_extra=_AVAILABILITY_TOKENS)
    async def availability_starts(
        query: Annotated[StartsQuery, Query()], context: SearchContext
    ) -> Starts:
        actor, service = context
        return Starts(await _booking_result(service.starts(actor, query.date, query.zone_id)))

    @router.get("/availability/durations", openapi_extra=_AVAILABILITY_TOKENS)
    async def availability_durations(
        query: Annotated[DurationsQuery, Query()], context: SearchContext
    ) -> Durations:
        actor, service = context
        return Durations(
            await _booking_result(service.durations(actor, query.start, query.zone_id))
        )

    @router.get("/availability", openapi_extra=_AVAILABILITY_TOKENS)
    async def availability(
        query: Annotated[AvailabilityQuery, Query()], context: SearchContext
    ) -> AvailablePcs:
        actor, service = context
        return AvailablePcs(
            await _booking_result(
                service.available_pcs(actor, query.start, query.end, query.zone_id)
            )
        )

    @router.get("/me/reservations", openapi_extra=_BOTH_TOKENS)
    async def list_bookings(
        query: Annotated[BookingsQuery, Query()], context: Context
    ) -> BookingsPage:
        actor, service = context
        items, position = await _booking_result(
            service.list_owned(actor, _parse_cursor(query.cursor), query.limit)
        )
        return BookingsPage(items, _cursor(position) if position is not None else None)

    @router.get(
        "/me/reservations/{reservation_id}",
        openapi_extra=_BOTH_TOKENS,
        description=(
            "Reconcile a known booking as its authenticated owner. A staff cancellation "
            "reason is shown only via the originating client bot, including when a cancelled "
            "booking was deleted but its cancellation remains in the journal."
        ),
    )
    async def get_booking(
        reservation_id: uuid.UUID, query: Annotated[_Query, Query()], context: Context
    ) -> BookingStatus:
        actor, service = context
        return await _booking_result(service.get(actor, reservation_id))

    @router.post("/me/reservations", status_code=201, openapi_extra=_BOTH_TOKENS)
    async def create_booking(
        request: Request, body: CreateBooking, key: IdempotencyKey, context: Context
    ) -> Booking:
        actor, service = context
        return await _booking_result(
            service.create(
                actor, key, _command_id(request), body.workstation_id, body.start, body.end
            )
        )

    @router.post("/me/reservations/{reservation_id}/cancel", openapi_extra=_BOTH_TOKENS)
    async def cancel_booking(
        request: Request,
        reservation_id: uuid.UUID,
        key: IdempotencyKey,
        context: Context,
        body: _Query | None = None,
    ) -> Booking:
        actor, service = context
        return await _booking_result(
            service.cancel(actor, key, _command_id(request), reservation_id)
        )

    def night_service() -> NightRequests:
        if night_requests is None:
            raise HTTPException(503, _BotBookingRoute.unavailable)
        return night_requests

    @router.get("/me/reservation-requests", openapi_extra=_BOTH_TOKENS)
    async def list_night_requests(
        query: Annotated[BookingsQuery, Query()], context: Context
    ) -> NightRequestsPage:
        return await night_page(
            night_service().list(context[0], _parse_cursor(query.cursor), query.limit)
        )

    @router.post(
        "/me/reservation-requests",
        status_code=201,
        openapi_extra=_BOTH_TOKENS,
    )
    async def submit_night_request(
        request: Request, body: SubmitNightRequest, key: IdempotencyKey, context: Context
    ) -> NightRequestView:
        return await night_result(
            night_service().submit(
                context[0], key, _command_id(request), body.workstation_id, body.start
            )
        )

    @router.get("/me/reservation-requests/{request_id}", openapi_extra=_BOTH_TOKENS)
    async def get_night_request(
        request: Request, request_id: uuid.UUID, context: Context
    ) -> NightRequestView:
        if request.query_params:
            raise HTTPException(422, _BotBookingRoute.invalid_request)
        return await night_result(night_service().get(context[0], request_id))

    @router.post(
        "/me/reservation-requests/{request_id}/withdraw",
        openapi_extra=_BOTH_TOKENS,
        responses={409: {"model": NightConflictResponse, "description": "Request conflict"}},
    )
    async def withdraw_night_request(
        request: Request,
        request_id: uuid.UUID,
        key: IdempotencyKey,
        context: Context,
        body: _Query | None = None,
    ) -> NightRequestView:
        return await night_result(
            night_service().withdraw(context[0], key, _command_id(request), request_id)
        )

    @router.post("/guest/reservations", status_code=201)
    async def create_guest_booking(
        request: Request, body: CreateBooking, key: IdempotencyKey, context: GuestContext
    ) -> Booking:
        actor, service = context
        return await _booking_result(
            service.create(
                actor, key, _command_id(request), body.workstation_id, body.start, body.end
            )
        )

    @router.get("/guest/reservations/{reservation_id}")
    async def get_guest_booking(
        reservation_id: uuid.UUID, query: Annotated[_Query, Query()], context: GuestContext
    ) -> BookingStatus:
        actor, service = context
        return await _booking_result(service.get(actor, reservation_id))

    @router.post("/guest/reservations/{reservation_id}/cancel")
    async def cancel_guest_booking(
        request: Request,
        reservation_id: uuid.UUID,
        key: IdempotencyKey,
        context: GuestContext,
        body: _Query | None = None,
    ) -> Booking:
        actor, service = context
        return await _booking_result(
            service.cancel(actor, key, _command_id(request), reservation_id)
        )

    @router.post("/guest/reservation-requests", status_code=201)
    async def submit_guest_night_request(
        request: Request, body: SubmitNightRequest, key: IdempotencyKey, context: GuestContext
    ) -> NightRequestView:
        return await night_result(
            night_service().submit(
                context[0], key, _command_id(request), body.workstation_id, body.start
            )
        )

    @router.get("/guest/reservation-requests/{request_id}")
    async def get_guest_night_request(
        request_id: uuid.UUID, query: Annotated[_Query, Query()], context: GuestContext
    ) -> NightRequestView:
        return await night_result(night_service().get(context[0], request_id))

    @router.post(
        "/guest/reservation-requests/{request_id}/withdraw",
        responses={409: {"model": NightConflictResponse, "description": "Request conflict"}},
    )
    async def withdraw_guest_night_request(
        request: Request,
        request_id: uuid.UUID,
        key: IdempotencyKey,
        context: GuestContext,
        body: _Query | None = None,
    ) -> NightRequestView:
        return await night_result(
            night_service().withdraw(context[0], key, _command_id(request), request_id)
        )

    return router
