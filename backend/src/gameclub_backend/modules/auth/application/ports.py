import datetime
import typing
import uuid

from gameclub_backend.modules.auth.domain import Principal, RefreshTokenRecord

BOT_ACCESS_TTL = 300


class TokenService(typing.Protocol):
    def issue_access_token(self, principal: Principal) -> tuple[str, int]:
        """Issue an access token and return it with its lifetime in seconds."""

    def validate_access_token(self, token: str) -> Principal:
        """Validate a token and return its principal."""


class RefreshTokenRepository(typing.Protocol):
    async def save(
        self,
        token_hash: str,
        principal: Principal,
        expires_at: datetime.datetime,
    ) -> None:
        """Store a refresh token hash until its expiration."""

    async def consume(
        self,
        token_hash: str,
        now: datetime.datetime,
    ) -> RefreshTokenRecord | None:
        """Atomically consume a refresh token for rotation."""

    async def revoke(self, token_hash: str) -> None:
        """Revoke a refresh token hash."""


class BotRefreshTokenStore(typing.Protocol):
    async def issue(self, bot_id: str, client_id: uuid.UUID) -> str | None:
        """Store only hashed credentials and return an opaque refresh token."""

    async def identify(self, bot_id: str, token: str) -> uuid.UUID | None:
        """Read the client ID for a current token held by the same bot."""

    async def rotate(self, bot_id: str, token: str, client_id: uuid.UUID) -> str | None:
        """Atomically replace a current refresh token without extending its expiry."""

    async def revoke(self, bot_id: str, token: str) -> None:
        """Revoke a current refresh token held by the same bot."""
