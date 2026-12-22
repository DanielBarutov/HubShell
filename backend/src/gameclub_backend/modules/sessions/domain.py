import dataclasses
import datetime
import enum
import typing
import uuid

if typing.TYPE_CHECKING:
    from gameclub_backend.modules.billing.domain import SessionMeter
    from gameclub_backend.modules.entitlements.domain import Entitlement


class SessionStatus(enum.StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"


class TransferStatus(enum.StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"
    REJECTED = "rejected"


@dataclasses.dataclass(frozen=True)
class Session:
    id: uuid.UUID
    workstation_id: uuid.UUID
    client_id: uuid.UUID | None
    guest_name: str | None
    status: SessionStatus
    started_at: datetime.datetime
    ended_at: datetime.datetime | None
    source: str
    created_by: str
    created_at: datetime.datetime
    reservation_id: uuid.UUID | None = None
    idempotency_key: str | None = None
    guest_id: uuid.UUID | None = None
    tariff_id: uuid.UUID | None = None
    tariff_quantity: int = 1
    guest_payment_id: uuid.UUID | None = None
    login_grant_minutes: int = 0
    entitlement_id: uuid.UUID | None = None
    expires_at: datetime.datetime | None = None
    applied_payment_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.tariff_quantity <= 0:
            raise ValueError("Tariff quantity must be positive")
        if self.login_grant_minutes < 0:
            raise ValueError("Login grant minutes cannot be negative")

    def stop(self, now: datetime.datetime) -> "Session":
        if self.status is SessionStatus.COMPLETED:
            return self
        if self.status is not SessionStatus.ACTIVE:
            raise ValueError("Session is not active")
        if now.tzinfo is None:
            raise ValueError("Session end time must include timezone")
        return dataclasses.replace(
            self,
            status=SessionStatus.COMPLETED,
            ended_at=now,
        )

    def interrupt(self, now: datetime.datetime) -> "Session":
        """Finish an active session early while keeping the first-slice lifecycle."""
        return self.stop(now)

    def transfer(self, workstation_id: uuid.UUID) -> "Session":
        if self.source == "xbox":
            raise ValueError("Xbox sessions cannot be transferred")
        if self.status is not SessionStatus.ACTIVE:
            raise ValueError("Only an active session can be transferred")
        if self.workstation_id == workstation_id:
            raise ValueError("Transfer target must be another workstation")
        return dataclasses.replace(self, workstation_id=workstation_id)


@dataclasses.dataclass(frozen=True)
class GameLaunchInterval:
    """Подтверждённый сервером интервал запуска известной игры в сессии."""

    event_id: uuid.UUID
    operation_id: uuid.UUID
    session_id: uuid.UUID
    client_id: uuid.UUID
    device_id: str
    game_key: str
    started_at: datetime.datetime
    ended_at: datetime.datetime
    occurred_at: datetime.datetime
    confirmed_at: datetime.datetime

    def __post_init__(self) -> None:
        if not self.game_key.strip():
            raise ValueError("Game launch interval game key is required")
        for name in ("started_at", "ended_at", "occurred_at", "confirmed_at"):
            if getattr(self, name).tzinfo is None:
                raise ValueError(f"Game launch interval {name} must include timezone")
        if self.started_at >= self.ended_at:
            raise ValueError("Game launch interval must start before it ends")


def game_launch_bounds(
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
    *,
    session_started_at: datetime.datetime,
    session_ended_at: datetime.datetime | None,
    occurred_at: datetime.datetime,
) -> tuple[datetime.datetime, datetime.datetime] | None:
    """Ограничить интервал игры границами сессии и моментом подтверждения факта."""
    start = max(started_at, session_started_at)
    end = min(
        ended_at,
        session_ended_at if session_ended_at is not None else occurred_at,
        occurred_at,
    )
    return (start, end) if start < end else None


def clip_intervals(
    intervals: typing.Iterable[tuple[datetime.datetime, datetime.datetime]],
    start_at: datetime.datetime,
    end_at: datetime.datetime,
) -> tuple[tuple[datetime.datetime, datetime.datetime], ...]:
    """Обрезать интервалы полуоткрытым периодом [start_at, end_at)."""
    clipped = []
    for start, end in intervals:
        clipped_start = max(start, start_at)
        clipped_end = min(end, end_at)
        if clipped_start < clipped_end:
            clipped.append((clipped_start, clipped_end))
    return tuple(clipped)


def merge_intervals(
    intervals: typing.Iterable[tuple[datetime.datetime, datetime.datetime]],
) -> tuple[tuple[datetime.datetime, datetime.datetime], ...]:
    """Объединить пересекающиеся и соседние интервалы."""
    ordered = sorted((start, end) for start, end in intervals if start < end)
    if not ordered:
        return ()
    merged: list[tuple[datetime.datetime, datetime.datetime]] = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def interval_duration(
    intervals: typing.Iterable[tuple[datetime.datetime, datetime.datetime]],
    start_at: datetime.datetime,
    end_at: datetime.datetime,
) -> datetime.timedelta:
    """Точная суммарная длительность объединённых интервалов внутри периода."""
    merged = merge_intervals(clip_intervals(intervals, start_at, end_at))
    return sum((end - start for start, end in merged), datetime.timedelta())


def interval_seconds(
    intervals: typing.Iterable[tuple[datetime.datetime, datetime.datetime]],
    start_at: datetime.datetime,
    end_at: datetime.datetime,
) -> int:
    """Сумма секунд объединённых интервалов внутри периода."""
    return int(interval_duration(intervals, start_at, end_at).total_seconds())


def unique_client_count(
    intervals_by_client: typing.Iterable[
        tuple[uuid.UUID, typing.Iterable[tuple[datetime.datetime, datetime.datetime]]]
    ],
    start_at: datetime.datetime,
    end_at: datetime.datetime,
) -> int:
    """Число клиентов с ненулевым временем игры за период."""
    return sum(
        1
        for _, intervals in intervals_by_client
        if interval_duration(intervals, start_at, end_at) > datetime.timedelta()
    )


@dataclasses.dataclass(frozen=True)
class SessionTariffSnapshot:
    """Server-calculated tariff state for the currently running session."""

    id: uuid.UUID
    name: str
    billing_mode: str
    duration_minutes: int
    quantity: int
    elapsed_minutes: int
    remaining_minutes: int
    price_per_minute_cents: int = 0
    free_minutes: int = 0

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Session tariff name is required")
        if self.duration_minutes <= 0 or self.quantity <= 0:
            raise ValueError("Session tariff duration and quantity must be positive")
        if self.elapsed_minutes < 0 or self.remaining_minutes < 0:
            raise ValueError("Session tariff time cannot be negative")
        if self.price_per_minute_cents < 0 or self.free_minutes < 0:
            raise ValueError("Session tariff pricing cannot be negative")


@dataclasses.dataclass(frozen=True)
class SessionTimeNotification:
    """Server-owned notification candidate delivered with a session snapshot."""

    id: str
    threshold_minutes: int
    message: str
    play_sound: bool
    sound: str
    custom_sound_path: str | None
    show_system_notification: bool

    def __post_init__(self) -> None:
        if not self.id.strip() or self.threshold_minutes <= 0:
            raise ValueError("Session notification identity and threshold are required")
        if not self.message.strip():
            raise ValueError("Session notification message is required")


@dataclasses.dataclass(frozen=True)
class GuestPackageSnapshot:
    id: uuid.UUID
    tariff_id: uuid.UUID
    tariff_name: str
    duration_minutes: int
    remaining_minutes: int
    status: str


@dataclasses.dataclass(frozen=True)
class SessionSnapshot:
    """Server-owned, versioned state sent to operator and device consumers."""

    schema_version: int
    server_time: datetime.datetime
    session: Session
    workstation_id: uuid.UUID
    device_id: str | None
    zone_id: str | None
    client_id: uuid.UUID | None
    balance_cents: int | None
    balance_bonus: int | None
    active_entitlement: "Entitlement | None"
    entitlements: tuple["Entitlement", ...]
    meter: "SessionMeter | None"
    active_tariff: SessionTariffSnapshot | None
    login_grant_remaining_minutes: int
    allowed_actions: tuple[str, ...]
    tariff_names: dict[uuid.UUID, str] = dataclasses.field(default_factory=dict)
    balance_remaining_minutes: int | None = None
    time_notifications: tuple[SessionTimeNotification, ...] = ()
    guest_packages: tuple[GuestPackageSnapshot, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version < 1:
            raise ValueError("Session snapshot schema version is invalid")
        if self.server_time.tzinfo is None:
            raise ValueError("Session snapshot server time must include timezone")
        if self.login_grant_remaining_minutes < 0:
            raise ValueError("Session login grant remaining minutes cannot be negative")
        if self.balance_remaining_minutes is not None and self.balance_remaining_minutes < 0:
            raise ValueError("Session balance remaining minutes cannot be negative")


@dataclasses.dataclass(frozen=True)
class SessionTransferOffer:
    id: uuid.UUID
    session_id: uuid.UUID
    client_id: uuid.UUID
    source_workstation_id: uuid.UUID
    target_workstation_id: uuid.UUID | None
    token: str
    status: TransferStatus
    requires_package_burn: bool
    warning: str | None
    idempotency_key: str
    confirm_idempotency_key: str | None
    created_at: datetime.datetime
    expires_at: datetime.datetime
    confirmed_at: datetime.datetime | None = None

    def __post_init__(self) -> None:
        if not self.token.strip() or not self.idempotency_key.strip():
            raise ValueError("Transfer token and idempotency key are required")
        if self.expires_at <= self.created_at:
            raise ValueError("Transfer offer expiry must be after creation")
        if self.created_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("Transfer offer timestamps must include timezone")

    def expire_if_needed(self, now: datetime.datetime) -> "SessionTransferOffer":
        if self.status is TransferStatus.PENDING and now >= self.expires_at:
            return dataclasses.replace(self, status=TransferStatus.EXPIRED)
        return self

    def confirm(self, idempotency_key: str, now: datetime.datetime) -> "SessionTransferOffer":
        key = idempotency_key.strip()
        if not key:
            raise ValueError("Transfer confirmation key is required")
        if self.status is TransferStatus.CONFIRMED:
            if self.confirm_idempotency_key != key:
                raise ValueError("Transfer offer was confirmed by another request")
            return self
        if self.status is not TransferStatus.PENDING:
            raise ValueError("Transfer offer is no longer pending")
        if now.tzinfo is None or now >= self.expires_at:
            raise ValueError("Transfer offer has expired")
        return dataclasses.replace(
            self,
            status=TransferStatus.CONFIRMED,
            confirm_idempotency_key=key,
            confirmed_at=now,
        )
