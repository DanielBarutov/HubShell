import asyncio
import re
import secrets
import uuid
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Security
from fastapi.security import APIKeyHeader
from pydantic import Field
from redis.asyncio import Redis

from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.rate_limit import FixedWindowRateLimit
from gameclub_backend.modules.bot_api.auth_http import _BOT_AUTH, AuthError, BotCredentials
from gameclub_backend.modules.bot_api.booking_http import (
    BookingsQuery,
    IdempotencyKey,
    NightConflictResponse,
    NightRequestsPage,
    NightRequestView,
    _booking_result,
    _BotBookingRoute,
    _command_id,
    _parse_cursor,
    _Query,
    night_page,
    night_result,
)
from gameclub_backend.modules.reservations.application.bot_bookings import (
    Booking,
    BotBookings,
    ClientBotEvent,
    StaffBotEvent,
)
from gameclub_backend.modules.reservations.application.night_requests import (
    MaxStaff,
    NightRequests,
)

_STAFF_TOKEN = re.compile(r"hsbot_max_staff_[A-Za-z0-9_-]{43}")
_STAFF = APIKeyHeader(name="X-Max-Staff-Token", scheme_name="MaxStaffToken", auto_error=False)
_MAX_ID = 2**63 - 1


class StaffQueueQuery(BookingsQuery):
    status: Literal["pending"] = "pending"


class MaxActor(_Query):
    chat_id: Annotated[int, Field(strict=True, ge=-_MAX_ID - 1, le=_MAX_ID)]
    user_id: Annotated[int, Field(strict=True, ge=1, le=_MAX_ID)]


class MaxDecision(MaxActor):
    decision: Literal["approve", "reject"]
    reason_code: Literal["declined"] | None = None


class MaxCancellation(MaxActor):
    reason: Annotated[
        str, Field(strict=True, min_length=1, max_length=240, description="One plain-text line")
    ]


class EventsQuery(_Query):
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, pattern=r"^v1\.[a-f0-9]{64}\.[a-f0-9-]{36}$")


class EventsPage(_Query):
    items: list[StaffBotEvent | ClientBotEvent]
    next_cursor: str | None
    has_more: bool


def create_staff_router(
    settings: Settings,
    service: NightRequests | None,
    redis: Redis | None,
    credentials: BotCredentials,
    bookings: BotBookings | None,
) -> APIRouter:
    token = settings.bot_max_staff_token
    configured = (
        token is not None
        or settings.bot_max_staff_chat_id is not None
        or bool(settings.bot_max_staff_user_ids)
    )
    credential = token.get_secret_value() if token is not None else ""
    chat_id = settings.bot_max_staff_chat_id
    if configured and (
        not _STAFF_TOKEN.fullmatch(credential)
        or chat_id is None
        or chat_id == 0
        or not -_MAX_ID - 1 <= chat_id <= _MAX_ID
        or not settings.bot_max_staff_user_ids
        or any(not 1 <= user_id <= _MAX_ID for user_id in settings.bot_max_staff_user_ids)
        or credential
        in (settings.jwt_secret, settings.device_bootstrap_token, settings.dev_operator_password)
        or (
            settings.bot_auth_jwt_secret is not None
            and credential == settings.bot_auth_jwt_secret.get_secret_value()
        )
    ):
        raise ValueError("Invalid GAMECLUB_BOT_MAX_STAFF configuration")

    router = APIRouter(
        prefix="/api/bot/v1",
        tags=["bot"],
        route_class=_BotBookingRoute,
        responses={
            401: {"model": AuthError, "description": "Invalid staff credential"},
            403: {"model": AuthError, "description": "HTTPS or allowed MAX identity required"},
            404: {"model": AuthError, "description": "Request not found"},
            409: {"model": NightConflictResponse, "description": "Request conflict"},
            422: {"model": AuthError, "description": "Invalid booking request"},
            429: {
                "model": AuthError,
                "description": "Staff quota exceeded",
                "headers": {"Retry-After": {"schema": {"type": "integer"}}},
            },
            503: {"model": AuthError, "description": "Bot booking unavailable"},
        },
    )
    read_limit = FixedWindowRateLimit(
        redis, prefix="gameclub:bot:max-staff:read", limit=60, window_seconds=60
    )
    write_limit = FixedWindowRateLimit(
        redis, prefix="gameclub:bot:max-staff:write", limit=20, window_seconds=60
    )
    user_limit = FixedWindowRateLimit(
        redis, prefix="gameclub:bot:max-staff:user", limit=20, window_seconds=60
    )
    event_limit = FixedWindowRateLimit(
        redis, prefix="gameclub:bot:events", limit=60, window_seconds=60
    )

    def check_staff_token(request: Request, supplied: str | None) -> None:
        if (
            not credential
            or not supplied
            or not _STAFF_TOKEN.fullmatch(supplied)
            or len(request.headers.getlist("x-max-staff-token")) != 1
            or not secrets.compare_digest(supplied, credential)
        ):
            raise HTTPException(401, "Invalid MAX staff credentials")
        request.state.bot_auth_id = "max:staff"

    async def require_staff(
        request: Request, supplied: Annotated[str | None, Security(_STAFF)]
    ) -> NightRequests:
        check_staff_token(request, supplied)
        if service is None or redis is None:
            raise HTTPException(503, _BotBookingRoute.unavailable)
        if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise HTTPException(422, _BotBookingRoute.invalid_request)
        limiter = read_limit if request.method == "GET" else write_limit
        async with asyncio.timeout(1):
            _check_limit(await limiter.reserve("max"))
        return service

    async def require_allowed_staff(service: NightRequests, body: MaxActor) -> MaxStaff:
        staff = MaxStaff(body.chat_id, body.user_id)
        if not service.staff_allowed(staff):
            raise HTTPException(403, "max_staff_forbidden")
        async with asyncio.timeout(1):
            _check_limit(await user_limit.reserve(staff.audit_id))
        return staff

    @router.get("/staff/reservation-requests")
    async def pending_queue(
        query: Annotated[StaffQueueQuery, Query()],
        service: Annotated[NightRequests, Security(require_staff)],
    ) -> NightRequestsPage:
        return await night_page(service.list(None, _parse_cursor(query.cursor), query.limit))

    @router.post("/staff/reservation-requests/{request_id}/decision")
    async def decide(
        request: Request,
        request_id: uuid.UUID,
        body: MaxDecision,
        key: IdempotencyKey,
        service: Annotated[NightRequests, Security(require_staff)],
    ) -> NightRequestView:
        correlation_id = _command_id(request)
        staff = await require_allowed_staff(service, body)
        return await night_result(
            service.decide(staff, key, correlation_id, request_id, body.decision, body.reason_code)
        )

    @router.post(
        "/staff/reservations/{reservation_id}/cancel",
        responses={
            409: {"model": AuthError, "description": "Cancellation or idempotency conflict"}
        },
        description=(
            "HTTPS and the MAX staff token are required. The chat and actor must come from "
            "a verified MAX event and match the configured allowlist. Only confirmed bot "
            "bookings can be cancelled, including after start. The reason is never returned "
            "here. Reusing the same key and payload returns the original result."
        ),
    )
    async def staff_cancel_booking(
        request: Request,
        reservation_id: uuid.UUID,
        body: MaxCancellation,
        key: IdempotencyKey,
        service: Annotated[NightRequests, Security(require_staff)],
    ) -> Booking:
        correlation_id = _command_id(request)
        staff = await require_allowed_staff(service, body)
        return await _booking_result(
            service.cancel_booking(staff, key, correlation_id, reservation_id, body.reason)
        )

    @router.get(
        "/events",
        responses={
            200: {"headers": {"Cache-Control": {"schema": {"type": "string", "const": "no-store"}}}}
        },
        description=(
            "Read-only HTTPS polling. Supply exactly one service token (no client JWT needed): "
            "MAX staff receives card events without free text; client bots receive their own "
            "origin stream. No client, guest sender or chat identifiers are returned. "
            "Before sending, verify the booking or request still maps to the original "
            "private dialog and account or guest sender. If unverified, do not send. "
            "Render reasons as plain text. "
            "Omit cursor to replay retained history; limit 1–100, default 20. Use next_cursor "
            "only after durable processing and deduplicate by event ID. The cursor is exclusive, "
            "stream-scoped and has no TTL; unknown/cross-stream cursors return 422. An empty "
            "page returns the supplied cursor or null if omitted; has_more means another "
            "event was visible when this page was read. The journal is not automatically "
            "deleted. There is no exactly-once delivery. On cursor "
            "loss, replay and reconcile known bookings and requests via /me or /guest. "
            "Night expiry is computed, not a feed event; "
            "MAX must rebuild its active queue via /staff/reservation-requests and must not "
            "recreate expired pending cards during replay."
        ),
    )
    async def events(
        request: Request,
        query: Annotated[EventsQuery, Query()],
        staff_token: Annotated[str | None, Security(_STAFF)],
        bot_token: Annotated[str | None, Security(_BOT_AUTH)],
    ) -> EventsPage:
        staff_header = "x-max-staff-token" in request.headers
        if staff_header and "x-bot-token" in request.headers:
            raise HTTPException(401, "Supply one event feed credential")
        if staff_header:
            check_staff_token(request, staff_token)
            origin = None
        else:
            origin = await credentials(request, bot_token)
        if bookings is None or redis is None:
            raise HTTPException(503, _BotBookingRoute.unavailable)
        if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise HTTPException(422, _BotBookingRoute.invalid_request)

        scope = "staff" if origin is None else f"client:{origin}"
        prefix = f"v1.{sha256(scope.encode('ascii')).hexdigest()}."
        cursor = None
        if query.cursor is not None:
            try:
                cursor = uuid.UUID(query.cursor.removeprefix(prefix))
            except ValueError:
                raise HTTPException(422, "invalid_event_cursor") from None
            if query.cursor != f"{prefix}{cursor}":
                raise HTTPException(422, "invalid_event_cursor")
        async with asyncio.timeout(1):
            _check_limit(await event_limit.reserve(scope))
        page = await _booking_result(bookings.events(origin, cursor, query.limit))
        return EventsPage(
            items=page.items,
            next_cursor=f"{prefix}{page.next_cursor}" if page.next_cursor is not None else None,
            has_more=page.has_more,
        )

    return router


def _check_limit(retry_after: int) -> None:
    if retry_after:
        raise HTTPException(
            429, "MAX staff rate limit exceeded", headers={"Retry-After": str(retry_after)}
        )
