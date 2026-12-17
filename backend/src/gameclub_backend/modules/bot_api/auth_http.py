import asyncio
import logging
import re
import secrets
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse
from starlette.types import Message

from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.rate_limit import FixedWindowRateLimit
from gameclub_backend.modules.auth.application.ports import BOT_ACCESS_TTL, BotRefreshTokenStore

_BOT_ID = re.compile(r"(?:telegram|vk|max):[a-z0-9][a-z0-9_-]{0,62}")
_SERVICE_TOKEN = re.compile(r"hsbot_auth_[A-Za-z0-9_-]{43}")
_REFRESH_TOKEN = re.compile(r"^hsbr_[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}$")
_BOT_AUTH = APIKeyHeader(name="X-Bot-Token", scheme_name="BotAuthToken", auto_error=False)
_logger = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    identifier: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(max_length=128)

    @field_validator("identifier")
    @classmethod
    def _text_identifier(cls, value: str) -> str:
        if "\0" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ValueError("Invalid text identifier")
        return value


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    refresh_token: SecretStr = Field(
        json_schema_extra={"pattern": _REFRESH_TOKEN.pattern}, min_length=71, max_length=71
    )

    @field_validator("refresh_token")
    @classmethod
    def _refresh_format(cls, value: SecretStr) -> SecretStr:
        if not _REFRESH_TOKEN.fullmatch(value.get_secret_value()):
            raise ValueError("Invalid refresh token format")
        return value


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int = BOT_ACCESS_TTL


class AuthError(BaseModel):
    detail: str


class BotSecureRoute(APIRoute):
    invalid_request = "Invalid request body"
    unavailable = "Bot authentication temporarily unavailable"
    log_operation = "bot_auth"

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            size = 0
            deadline = asyncio.get_running_loop().time() + 5

            async def receive() -> Message:
                nonlocal size
                try:
                    async with asyncio.timeout_at(deadline):
                        message = await request.receive()
                except TimeoutError:
                    raise HTTPException(408, "Request body timed out") from None
                size += len(message.get("body", b""))
                if size > 8192:
                    raise HTTPException(413, "Request body too large")
                return message

            try:
                # Uvicorn may set the scheme only for explicitly trusted proxy peers.
                if request.url.scheme != "https":
                    raise HTTPException(403, "HTTPS required")
                async with asyncio.timeout(8):
                    response = await handler(Request(request.scope, receive))
            except RequestValidationError:
                response = JSONResponse({"detail": self.invalid_request}, status_code=422)
            except HTTPException as error:
                response = JSONResponse(
                    {"detail": error.detail}, status_code=error.status_code, headers=error.headers
                )
            except (TimeoutError, RedisError, SQLAlchemyError, OSError):
                response = JSONResponse({"detail": self.unavailable}, status_code=503)
            response.headers["Cache-Control"] = "no-store"
            request_id = getattr(request.state, "request_id", "")
            _logger.info(
                "%s action=%s bot=%s status=%s request_id=%s",
                self.log_operation,
                self.name,
                getattr(request.state, "bot_auth_id", "-"),
                response.status_code,
                request_id if re.fullmatch(r"[a-fA-F0-9-]{36}", request_id) else "-",
            )
            return response

        return guarded


class BotCredentials:
    def __init__(self, settings: Settings) -> None:
        credentials = {
            bot_id: secret.get_secret_value() for bot_id, secret in settings.bot_auth_tokens.items()
        }
        if (
            any(not _BOT_ID.fullmatch(identity) for identity in credentials)
            or any(
                not _SERVICE_TOKEN.fullmatch(value)
                or value
                in (
                    settings.jwt_secret,
                    settings.device_bootstrap_token,
                    settings.dev_operator_password,
                )
                for value in credentials.values()
            )
            or len(set(credentials.values())) != len(credentials)
        ):
            raise ValueError("Invalid GAMECLUB_BOT_AUTH_TOKENS configuration")
        self._credentials = credentials

    async def __call__(
        self, request: Request, token: Annotated[str | None, Security(_BOT_AUTH)]
    ) -> str:
        bot_id = None
        if (
            token
            and _SERVICE_TOKEN.fullmatch(token)
            and len(request.headers.getlist("x-bot-token")) == 1
        ):
            for identity, credential in self._credentials.items():
                if secrets.compare_digest(credential, token):
                    bot_id = identity
        if bot_id is None:
            raise HTTPException(401, "Invalid bot credentials")
        request.state.bot_auth_id = bot_id
        return bot_id


def create_auth_router(
    credentials: BotCredentials,
    redis: Redis | None,
    verify_password: Callable[[str, str], Awaitable[uuid.UUID | None]],
    password_enabled: Callable[[uuid.UUID], Awaitable[bool]],
    issue_access: Callable[[uuid.UUID, str], str] | None,
    refresh: BotRefreshTokenStore | None,
) -> APIRouter:
    login_limit = FixedWindowRateLimit(
        redis, prefix="gameclub:bot:auth:login", limit=10, window_seconds=60
    )
    session_limit = FixedWindowRateLimit(
        redis, prefix="gameclub:bot:auth:session", limit=60, window_seconds=60
    )
    router = APIRouter(
        prefix="/api/bot/v1/auth",
        tags=["bot"],
        route_class=BotSecureRoute,
        responses={
            400: {"model": AuthError, "description": "Malformed request"},
            401: {"model": AuthError, "description": "Invalid authentication"},
            403: {"model": AuthError, "description": "HTTPS required"},
            408: {"model": AuthError, "description": "Request body timed out"},
            413: {"model": AuthError, "description": "Request body too large"},
            422: {"model": AuthError, "description": "Invalid request body"},
            429: {
                "model": AuthError,
                "description": "Bot quota exceeded",
                "headers": {"Retry-After": {"schema": {"type": "integer"}}},
            },
            503: {"model": AuthError, "description": "Bot authentication unavailable"},
        },
    )

    async def require_bot(bot_id: Annotated[str, Security(credentials)]) -> str:
        if redis is None or refresh is None:
            raise HTTPException(503, "Bot authentication temporarily unavailable")
        return bot_id

    async def reserve(bot_id: str, limiter: FixedWindowRateLimit) -> None:
        async with asyncio.timeout(1):
            retry_after = await limiter.reserve(bot_id)
        if retry_after:
            raise HTTPException(
                429,
                "Bot authentication rate limit exceeded",
                headers={"Retry-After": str(retry_after)},
            )

    @router.post("/login")
    async def bot_login(
        body: LoginRequest, bot_id: Annotated[str, Security(require_bot)]
    ) -> TokenPair:
        if issue_access is None or refresh is None:
            raise HTTPException(503, "Bot authentication temporarily unavailable")
        await reserve(bot_id, login_limit)
        async with asyncio.timeout(3):
            client_id = await verify_password(body.identifier, body.password.get_secret_value())
        if client_id is None:
            raise HTTPException(401, "Invalid client credentials")
        access_token = issue_access(client_id, bot_id)
        async with asyncio.timeout(1):
            refresh_token = await refresh.issue(bot_id, client_id)
        if refresh_token is None:
            raise HTTPException(503, "Bot authentication temporarily unavailable")
        return TokenPair(access_token=access_token, refresh_token=refresh_token)

    @router.post("/refresh")
    async def bot_refresh(
        body: RefreshRequest, bot_id: Annotated[str, Security(require_bot)]
    ) -> TokenPair:
        if issue_access is None or refresh is None:
            raise HTTPException(503, "Bot authentication temporarily unavailable")
        await reserve(bot_id, session_limit)
        token = body.refresh_token.get_secret_value()
        async with asyncio.timeout(1):
            client_id = await refresh.identify(bot_id, token)
        async with asyncio.timeout(3):
            if client_id is None or not await password_enabled(client_id):
                raise HTTPException(401, "Invalid refresh token")
        access_token = issue_access(client_id, bot_id)
        async with asyncio.timeout(1):
            replacement = await refresh.rotate(bot_id, token, client_id)
        if replacement is None:
            raise HTTPException(401, "Invalid refresh token")
        return TokenPair(access_token=access_token, refresh_token=replacement)

    @router.post("/logout", status_code=204)
    async def bot_logout(
        body: RefreshRequest, bot_id: Annotated[str, Security(require_bot)]
    ) -> Response:
        if refresh is None:
            raise HTTPException(503, "Bot authentication temporarily unavailable")
        await reserve(bot_id, session_limit)
        async with asyncio.timeout(1):
            await refresh.revoke(bot_id, body.refresh_token.get_secret_value())
        return Response(status_code=204)

    return router
