import asyncio
import datetime
import re
import secrets
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError

from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.rate_limit import FixedWindowRateLimit
from gameclub_backend.modules.bot_api.occupancy import OccupancyReader, OccupancySnapshot

_BOT_ID = re.compile(r"(?:telegram|vk|max):[a-z0-9][a-z0-9_-]{0,62}")
_TOKEN = re.compile(r"hsbot_[A-Za-z0-9_-]{43}")
_BEARER = HTTPBearer(scheme_name="BotOccupancyToken", bearerFormat="Opaque", auto_error=False)


def create_router(
    reader: OccupancyReader, settings: Settings, rate_limit: FixedWindowRateLimit | None
) -> APIRouter:
    credentials = {
        bot_id: secret.get_secret_value()
        for bot_id, secret in settings.bot_occupancy_tokens.items()
    }
    if (
        any(not _BOT_ID.fullmatch(bot_id) for bot_id in credentials)
        or any(
            not _TOKEN.fullmatch(value) or value == settings.device_bootstrap_token
            for value in credentials.values()
        )
        or len(set(credentials.values())) != len(credentials)
    ):
        raise ValueError("Invalid GAMECLUB_BOT_OCCUPANCY_TOKENS configuration")

    router = APIRouter(prefix="/api/bot/v1", tags=["bot"])

    async def require_occupancy_access(
        request: Request,
        authorization: Annotated[HTTPAuthorizationCredentials | None, Security(_BEARER)],
    ) -> None:
        bot_id = None
        if (
            authorization
            and len(request.headers.getlist("authorization")) == 1
            and _TOKEN.fullmatch(authorization.credentials)
        ):
            for identity, token in credentials.items():
                if secrets.compare_digest(token, authorization.credentials):
                    bot_id = identity
        if bot_id is None:
            raise HTTPException(
                401, "Invalid bot credentials", headers={"WWW-Authenticate": "Bearer"}
            )
        if rate_limit is None:
            raise HTTPException(503, "Bot occupancy temporarily unavailable")
        try:
            async with asyncio.timeout(1):
                retry_after = await rate_limit.reserve(bot_id)
        except (TimeoutError, RedisError) as error:
            raise HTTPException(503, "Bot occupancy temporarily unavailable") from error
        if retry_after:
            raise HTTPException(
                429, "Bot occupancy rate limit exceeded", headers={"Retry-After": str(retry_after)}
            )

    @router.get(
        "/occupancy",
        dependencies=[Security(require_occupancy_access)],
        responses={
            401: {"description": "Missing or invalid bot credentials"},
            429: {
                "description": "Bot quota exceeded",
                "headers": {"Retry-After": {"schema": {"type": "integer"}}},
            },
            503: {"description": "Bot rate limiter unavailable"},
        },
    )
    async def occupancy(response: Response) -> OccupancySnapshot:
        response.headers["Cache-Control"] = "no-store"
        return await reader.read(datetime.datetime.now(datetime.UTC))

    return router
