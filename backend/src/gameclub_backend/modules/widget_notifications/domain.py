from __future__ import annotations

import dataclasses
import datetime
import uuid
from urllib.parse import urlsplit

MAX_TEXT_LENGTH = 512
MAX_QR_URL_LENGTH = 1024
# 1024 байт UTF-8 помещаются в байтовый режим QR при стандартной коррекции ошибок.
MAX_QR_URL_BYTES = 1024
MIN_DURATION_SECONDS = 1
MAX_DURATION_SECONDS = 86400
MIGRATION_DURATION_SECONDS = 20
HEARTBEAT_BUDGET_BYTES = 1_000_000
HEARTBEAT_OVERHEAD_BYTES = 256


def _validate_text(value: str, field: str) -> None:
    if len(value) > MAX_TEXT_LENGTH:
        raise ValueError(f"{field} is too long")
    if any(char != "\n" and not char.isprintable() for char in value):
        raise ValueError(f"{field} must not contain control characters")


def validate_qr_url(value: str) -> None:
    if len(value) > MAX_QR_URL_LENGTH:
        raise ValueError("qr_url is too long")
    if len(value.encode("utf-8")) > MAX_QR_URL_BYTES:
        raise ValueError("qr_url exceeds 1024 UTF-8 bytes")
    if any(char.isspace() or not char.isprintable() for char in value):
        raise ValueError("qr_url must not contain spaces or control characters")
    if value:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("qr_url must be an absolute HTTP or HTTPS URL with a host")
        try:
            _ = parsed.port
        except ValueError as error:
            raise ValueError("qr_url has an invalid port") from error


@dataclasses.dataclass(frozen=True)
class WidgetNotification:
    id: uuid.UUID
    enabled: bool
    audience_clients: bool
    audience_guests: bool
    duration_seconds: int
    text: str
    qr_url: str
    revision: int
    created_at: datetime.datetime
    updated_at: datetime.datetime

    def __post_init__(self) -> None:
        for field in ("enabled", "audience_clients", "audience_guests"):
            if type(getattr(self, field)) is not bool:
                raise ValueError(f"{field} must be a boolean")
        if not (self.audience_clients or self.audience_guests):
            raise ValueError("at least one audience must be selected")
        if (
            type(self.duration_seconds) is not int
            or not MIN_DURATION_SECONDS <= self.duration_seconds <= MAX_DURATION_SECONDS
        ):
            raise ValueError("duration_seconds must be an integer between 1 and 86400")
        if not isinstance(self.text, str) or not isinstance(self.qr_url, str):
            raise ValueError("text and qr_url must be strings")
        text = self.text.strip()
        qr_url = self.qr_url.strip()
        _validate_text(text, "text")
        if not text:
            raise ValueError("text is required")
        validate_qr_url(qr_url)
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be a positive integer")
        for field in ("created_at", "updated_at"):
            value = getattr(self, field)
            if not isinstance(value, datetime.datetime) or value.tzinfo is None:
                raise ValueError(f"{field} must include timezone")
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "qr_url", qr_url)

    def data_equal(self, other: WidgetNotification) -> bool:
        return (
            self.enabled == other.enabled
            and self.audience_clients == other.audience_clients
            and self.audience_guests == other.audience_guests
            and self.duration_seconds == other.duration_seconds
            and self.text == other.text
            and self.qr_url == other.qr_url
        )


def from_stored(
    *,
    id: uuid.UUID,
    enabled: bool,
    audience_clients: bool,
    audience_guests: bool,
    duration_seconds: int,
    text: str,
    qr_url: str,
    revision: int,
    created_at: datetime.datetime,
    updated_at: datetime.datetime,
) -> WidgetNotification:
    """Читает сохранённую запись, сбрасывая невалидный legacy qr_url."""
    try:
        validate_qr_url((qr_url or "").strip())
    except (TypeError, ValueError, AttributeError):
        qr_url = ""
    return WidgetNotification(
        id=id,
        enabled=enabled,
        audience_clients=audience_clients,
        audience_guests=audience_guests,
        duration_seconds=duration_seconds,
        text=text,
        qr_url=qr_url,
        revision=revision,
        created_at=created_at,
        updated_at=updated_at,
    )
