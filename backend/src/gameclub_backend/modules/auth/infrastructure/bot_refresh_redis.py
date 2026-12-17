import hashlib
import secrets
import uuid

from redis.asyncio import Redis
from redis.exceptions import DataError

_REFRESH_TTL = 30 * 24 * 60 * 60

# The previous token stays valid until its replacement is committed.
_REPLACE = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == '' then
    return redis.call('DEL', KEYS[1])
end
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
return 1
"""


class BotRefreshTokens:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @staticmethod
    def _key(bot_id: str, token: str) -> str:
        # A digest of the random selector is stable for the refresh session.
        selector = hashlib.sha256(token.split(".")[0].encode("ascii")).hexdigest()
        return f"gameclub:bot:refresh:{bot_id}:{selector}"

    @staticmethod
    def _record(client_id: uuid.UUID, token: str) -> str:
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        return f"{client_id}:{digest}"

    async def issue(self, bot_id: str, client_id: uuid.UUID) -> str | None:
        token = f"hsbr_{secrets.token_urlsafe(16)}.{secrets.token_urlsafe(32)}"
        if not await self._redis.set(
            self._key(bot_id, token), self._record(client_id, token), ex=_REFRESH_TTL, nx=True
        ):
            return None
        return token

    async def identify(self, bot_id: str, token: str) -> uuid.UUID | None:
        record = await self._redis.get(self._key(bot_id, token))
        if record is None:
            return None
        try:
            client_id = uuid.UUID(record.partition(":")[0])
        except (TypeError, ValueError):
            raise DataError("Invalid bot refresh record") from None
        return client_id if secrets.compare_digest(record, self._record(client_id, token)) else None

    async def rotate(self, bot_id: str, token: str, client_id: uuid.UUID) -> str | None:
        replacement = f"{token.split('.')[0]}.{secrets.token_urlsafe(32)}"
        changed = await self._redis.eval(
            _REPLACE,
            1,
            self._key(bot_id, token),
            self._record(client_id, token),
            self._record(client_id, replacement),
        )
        return replacement if changed else None

    async def revoke(self, bot_id: str, token: str) -> None:
        client_id = await self.identify(bot_id, token)
        if client_id is not None:
            await self._redis.eval(
                _REPLACE, 1, self._key(bot_id, token), self._record(client_id, token), ""
            )
