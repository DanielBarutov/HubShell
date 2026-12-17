import asyncio
import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from gameclub_backend.infrastructure.rate_limit import FixedWindowRateLimit
from gameclub_backend.modules.auth.infrastructure.jwt import InvalidTokenError
from gameclub_backend.modules.bot_api.account import (
    AccountBalance,
    AccountReader,
    VisitsPage,
    parse_visit_cursor,
)
from gameclub_backend.modules.bot_api.auth_http import AuthError, BotCredentials, BotSecureRoute

_ACCESS = HTTPBearer(scheme_name="BotClientAccess", bearerFormat="JWT", auto_error=False)
_INVALID_ACCESS = "Invalid bot access token"
# shortcut: use a tuple to replace FastAPI's generated OR requirements until it supports AND.
_BOTH_TOKENS = {"security": ({"BotAuthToken": [], "BotClientAccess": []},)}


def validate_client_access(
    request: Request,
    access: HTTPAuthorizationCredentials | None,
    bot_id: str,
    validate_access: Callable[[str, str], uuid.UUID] | None,
    unavailable: str,
) -> uuid.UUID:
    if (
        access is None
        or len(access.credentials) > 2048
        or len(request.headers.getlist("authorization")) != 1
    ):
        raise HTTPException(401, _INVALID_ACCESS)
    if validate_access is None:
        raise HTTPException(503, unavailable)
    try:
        return validate_access(access.credentials, bot_id)
    except InvalidTokenError:
        raise HTTPException(401, _INVALID_ACCESS) from None


class VisitsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=69)


class _BotAccountRoute(BotSecureRoute):
    invalid_request = "Invalid query parameters"
    unavailable = "Bot account temporarily unavailable"
    log_operation = "bot_account"


def create_account_router(
    credentials: BotCredentials,
    validate_access: Callable[[str, str], uuid.UUID] | None,
    reader: AccountReader,
    rate_limit: FixedWindowRateLimit | None,
) -> APIRouter:
    router = APIRouter(
        prefix="/api/bot/v1/me",
        tags=["bot"],
        route_class=_BotAccountRoute,
        responses={
            401: {"model": AuthError, "description": "Invalid authentication"},
            403: {"model": AuthError, "description": "HTTPS required"},
            422: {"model": AuthError, "description": "Invalid query parameters"},
            429: {
                "model": AuthError,
                "description": "Bot quota exceeded",
                "headers": {"Retry-After": {"schema": {"type": "integer"}}},
            },
            503: {"model": AuthError, "description": "Bot account unavailable"},
        },
    )

    async def require_client(
        request: Request,
        bot_id: Annotated[str, Security(credentials)],
        access: Annotated[HTTPAuthorizationCredentials | None, Security(_ACCESS)],
    ) -> uuid.UUID:
        client_id = validate_client_access(
            request,
            access,
            bot_id,
            validate_access if rate_limit is not None else None,
            _BotAccountRoute.unavailable,
        )
        assert rate_limit is not None
        async with asyncio.timeout(1):
            retry_after = await rate_limit.reserve(bot_id)
        if retry_after:
            raise HTTPException(
                429, "Bot account rate limit exceeded", headers={"Retry-After": str(retry_after)}
            )
        return client_id

    @router.get("/balance", openapi_extra=_BOTH_TOKENS)
    async def bot_balance(
        request: Request, client_id: Annotated[uuid.UUID, Security(require_client)]
    ) -> AccountBalance:
        if request.query_params:
            raise HTTPException(422, _BotAccountRoute.invalid_request)
        balance = await reader.balance(client_id)
        if balance is None:
            raise HTTPException(401, _INVALID_ACCESS)
        return balance

    @router.get("/visits", openapi_extra=_BOTH_TOKENS)
    async def bot_visits(
        request: Request,
        client_id: Annotated[uuid.UUID, Security(require_client)],
        query: Annotated[VisitsQuery, Query()],
    ) -> VisitsPage:
        if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise HTTPException(422, _BotAccountRoute.invalid_request)
        try:
            before = parse_visit_cursor(query.cursor) if query.cursor is not None else None
        except (ValueError, OverflowError):
            raise HTTPException(422, _BotAccountRoute.invalid_request) from None
        page = await reader.visits(client_id, before, query.limit)
        if page is None:
            raise HTTPException(401, _INVALID_ACCESS)
        return page

    return router
