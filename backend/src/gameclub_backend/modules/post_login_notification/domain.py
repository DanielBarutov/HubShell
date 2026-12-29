from __future__ import annotations

import dataclasses
import datetime
from urllib.parse import urlsplit

MAX_TEXT_LENGTH = 512
MAX_QR_URL_LENGTH = 1024
# 1024 байт UTF-8 помещаются в байтовый режим QR при стандартной коррекции ошибок.
# Проверяется только при записи: ранее сохранённые строки могут быть длиннее.
MAX_QR_URL_BYTES = 1024


def _validate_text(value: str, field: str) -> None:
    if len(value) > MAX_TEXT_LENGTH:
        raise ValueError(f"{field} is too long")
    if any(char != "\n" and not char.isprintable() for char in value):
        raise ValueError(f"{field} must not contain control characters")


def _validate_qr_url(value: str) -> None:
    if len(value) > MAX_QR_URL_LENGTH:
        raise ValueError("qr_url is too long")
    if any(char.isspace() or not char.isprintable() for char in value):
        raise ValueError("qr_url must not contain spaces or control characters")
    if value:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("qr_url must be an absolute HTTP or HTTPS URL with a host")


def validate_qr_url_bytes(value: str) -> None:
    """Проверяет UTF-8 длину QR-ссылки при записи новых настроек."""
    if len(value.encode("utf-8")) > MAX_QR_URL_BYTES:
        raise ValueError("qr_url exceeds 1024 UTF-8 bytes")


@dataclasses.dataclass(frozen=True)
class PostLoginNotificationSettings:
    enabled: bool
    account_text: str
    guest_text: str
    qr_url: str
    revision: int = 0
    updated_at: datetime.datetime | None = None

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        if self.revision < 0:
            raise ValueError("revision must be non-negative")
        if self.updated_at is not None and self.updated_at.tzinfo is None:
            raise ValueError("updated_at must include timezone")
        if not isinstance(self.account_text, str) or not isinstance(self.guest_text, str):
            raise ValueError("text fields must be strings")
        if not isinstance(self.qr_url, str):
            raise ValueError("qr_url must be a string")
        object.__setattr__(self, "account_text", self.account_text.strip())
        object.__setattr__(self, "guest_text", self.guest_text.strip())
        _validate_text(self.account_text, "account_text")
        _validate_text(self.guest_text, "guest_text")
        _validate_qr_url(self.qr_url)
        if self.enabled and not (self.account_text and self.guest_text):
            raise ValueError("account_text and guest_text are required when enabled")

    def data_equal(self, other: PostLoginNotificationSettings) -> bool:
        return (
            self.enabled == other.enabled
            and self.account_text == other.account_text
            and self.guest_text == other.guest_text
            and self.qr_url == other.qr_url
        )


def from_stored(
    *,
    enabled: bool,
    account_text: str,
    guest_text: str,
    qr_url: str,
    revision: int = 0,
    updated_at: datetime.datetime | None = None,
) -> PostLoginNotificationSettings:
    """Читает сохранённые настройки, сбрасывая невалидный legacy qr_url."""
    try:
        _validate_qr_url(qr_url)
    except (TypeError, ValueError):
        qr_url = ""
    return PostLoginNotificationSettings(
        enabled=enabled,
        account_text=account_text,
        guest_text=guest_text,
        qr_url=qr_url,
        revision=revision,
        updated_at=updated_at,
    )


def disabled_settings() -> PostLoginNotificationSettings:
    return PostLoginNotificationSettings(
        enabled=False,
        account_text="",
        guest_text="",
        qr_url="",
        revision=0,
        updated_at=None,
    )
