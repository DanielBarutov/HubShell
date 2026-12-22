import dataclasses
import datetime
import enum
import uuid
from collections.abc import Iterable

MAX_CENTS = 9_223_372_036_854_775_807
MAX_REWARD_CENTS = 1_000_000_000_000

GAME_CATALOG: dict[str, str] = {
    "cs2": "CS2",
    "dota2": "Dota 2",
}


class PromotionCondition(enum.StrEnum):
    GAME_TIME = "game_time"
    TOTAL_TIME = "total_time"
    VISITS = "visits"
    STREAK = "streak"
    SPEND = "spend"


@dataclasses.dataclass(frozen=True)
class LoyaltyGame:
    key: str
    title: str


PROMOTION_DATA_FIELDS = (
    "title",
    "starts_at",
    "ends_at",
    "condition",
    "game_key",
    "threshold",
    "reward_cents",
    "repeatable",
    "active",
)


def promotion_data_equal(left: "LoyaltyPromotion", right: "LoyaltyPromotion") -> bool:
    return all(getattr(left, field) == getattr(right, field) for field in PROMOTION_DATA_FIELDS)


def loyalty_games() -> list[LoyaltyGame]:
    return [LoyaltyGame(key, title) for key, title in GAME_CATALOG.items()]


def _aware_utc(value: object, field: str) -> datetime.datetime:
    if not isinstance(value, datetime.datetime) or value.utcoffset() is None:
        raise ValueError(f"{field} must be an aware datetime")
    return value.astimezone(datetime.UTC)


def _strict_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _threshold_limit(condition: PromotionCondition) -> int:
    if condition in (PromotionCondition.GAME_TIME, PromotionCondition.TOTAL_TIME):
        return 10 * 365 * 24 * 60
    if condition in (PromotionCondition.VISITS, PromotionCondition.STREAK):
        return 1_000_000
    return MAX_CENTS


@dataclasses.dataclass(frozen=True)
class LoyaltyPromotion:
    id: uuid.UUID
    title: str
    starts_at: datetime.datetime
    ends_at: datetime.datetime
    condition: PromotionCondition
    game_key: str | None
    threshold: int
    reward_cents: int
    repeatable: bool
    active: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime

    def __post_init__(self) -> None:
        if not isinstance(self.id, uuid.UUID):
            raise ValueError("Promotion id must be a UUID")
        if not isinstance(self.title, str):
            raise ValueError("Promotion title is required")
        title = self.title.strip()
        if not 1 <= len(title) <= 128:
            raise ValueError("Promotion title must contain from 1 to 128 characters")
        try:
            condition = (
                self.condition
                if isinstance(self.condition, PromotionCondition)
                else PromotionCondition(self.condition)
            )
        except ValueError as error:
            raise ValueError("Unknown promotion condition") from error
        starts_at = _aware_utc(self.starts_at, "starts_at")
        ends_at = _aware_utc(self.ends_at, "ends_at")
        if ends_at <= starts_at:
            raise ValueError("Promotion end must be after start")
        if condition is PromotionCondition.GAME_TIME:
            if not isinstance(self.game_key, str) or self.game_key not in GAME_CATALOG:
                raise ValueError("Unknown game key")
        elif self.game_key is not None:
            raise ValueError("game_key is allowed only for game_time")
        threshold = _strict_int(self.threshold, "threshold")
        if threshold <= 0:
            raise ValueError("Promotion threshold must be positive")
        if threshold > _threshold_limit(condition):
            raise ValueError("Promotion threshold exceeds the allowed limit")
        reward_cents = _strict_int(self.reward_cents, "reward_cents")
        if not 1 <= reward_cents <= MAX_REWARD_CENTS:
            raise ValueError("Promotion reward must be between 1 and 1000000000000")
        if not isinstance(self.repeatable, bool) or not isinstance(self.active, bool):
            raise ValueError("Promotion repeatable and active must be booleans")
        created_at = _aware_utc(self.created_at, "created_at")
        updated_at = _aware_utc(self.updated_at, "updated_at")
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "condition", condition)
        object.__setattr__(self, "starts_at", starts_at)
        object.__setattr__(self, "ends_at", ends_at)
        object.__setattr__(self, "threshold", threshold)
        object.__setattr__(self, "reward_cents", reward_cents)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)

    def status_at(self, now: datetime.datetime) -> str:
        if now < self.starts_at:
            return "upcoming"
        if now >= self.ends_at:
            return "ended"
        return "active"


@dataclasses.dataclass(frozen=True)
class LoyaltyGameInterval:
    id: uuid.UUID
    client_id: uuid.UUID
    session_id: uuid.UUID
    game_key: str
    started_at: datetime.datetime
    ended_at: datetime.datetime
    confirmed_at: datetime.datetime

    def __post_init__(self) -> None:
        if not isinstance(self.id, uuid.UUID):
            raise ValueError("Interval id must be a UUID")
        if not isinstance(self.client_id, uuid.UUID) or not isinstance(self.session_id, uuid.UUID):
            raise ValueError("Interval client and session ids must be UUIDs")
        if self.game_key not in GAME_CATALOG:
            raise ValueError("Unknown game key")
        started_at = _aware_utc(self.started_at, "started_at")
        ended_at = _aware_utc(self.ended_at, "ended_at")
        if ended_at <= started_at:
            raise ValueError("Interval end must be after start")
        confirmed_at = _aware_utc(self.confirmed_at, "confirmed_at")
        object.__setattr__(self, "started_at", started_at)
        object.__setattr__(self, "ended_at", ended_at)
        object.__setattr__(self, "confirmed_at", confirmed_at)


@dataclasses.dataclass(frozen=True)
class CompletedSession:
    started_at: datetime.datetime
    ended_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class LoyaltyReward:
    id: uuid.UUID
    client_id: uuid.UUID
    promotion_id: uuid.UUID
    promotion_title: str
    achievement_number: int
    reward_cents: int
    issued_at: datetime.datetime
    bonus_operation_id: uuid.UUID

    def __post_init__(self) -> None:
        if not isinstance(self.id, uuid.UUID):
            raise ValueError("Reward id must be a UUID")
        if not isinstance(self.client_id, uuid.UUID) or not isinstance(
            self.promotion_id, uuid.UUID
        ):
            raise ValueError("Reward client and promotion ids must be UUIDs")
        if not isinstance(self.bonus_operation_id, uuid.UUID):
            raise ValueError("Reward bonus operation id must be a UUID")
        if not isinstance(self.promotion_title, str) or not self.promotion_title.strip():
            raise ValueError("Reward promotion title is required")
        number = _strict_int(self.achievement_number, "achievement_number")
        if number <= 0:
            raise ValueError("Achievement number must be positive")
        reward_cents = _strict_int(self.reward_cents, "reward_cents")
        if not 1 <= reward_cents <= MAX_CENTS:
            raise ValueError("Reward amount must be a positive bigint-safe amount")
        issued_at = _aware_utc(self.issued_at, "issued_at")
        object.__setattr__(self, "achievement_number", number)
        object.__setattr__(self, "reward_cents", reward_cents)
        object.__setattr__(self, "issued_at", issued_at)


@dataclasses.dataclass(frozen=True)
class LoyaltyGameSummary:
    game_key: str
    title: str
    minutes: int


@dataclasses.dataclass(frozen=True)
class LoyaltyPromotionProgress:
    promotion: LoyaltyPromotion
    progress: int
    awarded_count: int
    rewarded_cents: int
    status: str


@dataclasses.dataclass(frozen=True)
class ClientLoyalty:
    games: list[LoyaltyGameSummary]
    promotions: list[LoyaltyPromotionProgress]
    rewards: list[LoyaltyReward]


def merged_intervals(
    intervals: Iterable[tuple[datetime.datetime, datetime.datetime]],
    period_start: datetime.datetime | None = None,
    period_end: datetime.datetime | None = None,
) -> list[tuple[datetime.datetime, datetime.datetime]]:
    clipped: list[tuple[datetime.datetime, datetime.datetime]] = []
    for started_at, ended_at in intervals:
        if period_start is not None:
            started_at = max(started_at, period_start)
        if period_end is not None:
            ended_at = min(ended_at, period_end)
        if ended_at > started_at:
            clipped.append((started_at, ended_at))
    clipped.sort()
    merged: list[tuple[datetime.datetime, datetime.datetime]] = []
    for started_at, ended_at in clipped:
        if merged and started_at <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], ended_at))
        else:
            merged.append((started_at, ended_at))
    return merged


def total_seconds(
    intervals: Iterable[tuple[datetime.datetime, datetime.datetime]],
    period_start: datetime.datetime | None = None,
    period_end: datetime.datetime | None = None,
) -> int:
    total = datetime.timedelta()
    for started_at, ended_at in merged_intervals(intervals, period_start, period_end):
        total += ended_at - started_at
    return total // datetime.timedelta(seconds=1)


def total_minutes(
    intervals: Iterable[tuple[datetime.datetime, datetime.datetime]],
    period_start: datetime.datetime,
    period_end: datetime.datetime,
) -> int:
    return total_seconds(intervals, period_start, period_end) // 60


def visit_dates(
    sessions: Iterable[CompletedSession],
    period_start: datetime.datetime,
    period_end: datetime.datetime,
) -> list[datetime.date]:
    return sorted(
        {
            session.started_at.astimezone(datetime.UTC).date()
            for session in sessions
            if period_start <= session.started_at < period_end
        }
    )


def max_streak(dates: list[datetime.date]) -> int:
    best = current = 0
    previous: datetime.date | None = None
    for day in dates:
        current = current + 1 if previous and (day - previous).days == 1 else 1
        best = max(best, current)
        previous = day
    return best
