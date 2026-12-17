import datetime
import secrets
import uuid

import jwt

from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.application.ports import BOT_ACCESS_TTL
from gameclub_backend.modules.auth.infrastructure.jwt import InvalidTokenError

_AUDIENCE = "gameclub-bot-api"
_SUBJECT_TYPE = "bot_client"


class BotAccessTokens:
    def __init__(self, settings: Settings) -> None:
        secret = (
            settings.bot_auth_jwt_secret.get_secret_value() if settings.bot_auth_jwt_secret else ""
        )
        if (
            not secret.isascii()
            or len(secret) < 32
            or secret
            in (
                settings.jwt_secret,
                settings.device_bootstrap_token,
                settings.dev_operator_password,
            )
            or any(
                secret == token.get_secret_value()
                for tokens in (settings.bot_auth_tokens, settings.bot_occupancy_tokens)
                for token in tokens.values()
            )
        ):
            raise ValueError(
                "GAMECLUB_BOT_AUTH_JWT_SECRET must be a separate ASCII secret of at least 32 bytes"
            )
        self._secret = secret
        self._issuer = settings.jwt_issuer

    def issue(self, client_id: uuid.UUID, bot_id: str) -> str:
        now = datetime.datetime.now(datetime.UTC)
        return jwt.encode(
            {
                "iss": self._issuer,
                "aud": _AUDIENCE,
                "sub": str(client_id),
                "subject_type": _SUBJECT_TYPE,
                "bot_id": bot_id,
                "iat": now,
                "exp": now + datetime.timedelta(seconds=BOT_ACCESS_TTL),
                "jti": secrets.token_urlsafe(16),
            },
            self._secret,
            algorithm="HS256",
        )

    def validate(self, token: str, bot_id: str) -> uuid.UUID:
        """Return the client UUID only for the already authenticated bot."""
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=_AUDIENCE,
                options={
                    "strict_aud": True,
                    "require": ["sub", "subject_type", "bot_id", "iat", "exp", "jti"],
                },
            )
            client_id = uuid.UUID(claims["sub"])
            if (
                str(client_id) == claims["sub"]
                and claims["subject_type"] == _SUBJECT_TYPE
                and claims["bot_id"] == bot_id
                and type(claims["iat"]) is int
                and type(claims["exp"]) is int
                and 0 < claims["exp"] - claims["iat"] <= BOT_ACCESS_TTL
            ):
                return client_id
        except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
            pass
        raise InvalidTokenError("Invalid bot access token")
