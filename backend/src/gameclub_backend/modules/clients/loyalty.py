import dataclasses
import datetime
import enum
import uuid
from collections.abc import Iterable, Mapping
from zoneinfo import ZoneInfo

from gameclub_backend.game_catalog import (
    GAME_PROCESS_NAMES,
    is_custom_game_key,
    new_custom_game_key,
)

MAX_CENTS = 9_223_372_036_854_775_807
MAX_REWARD_CENTS = 1_000_000_000_000
CLUB_TIMEZONE = ZoneInfo("Europe/Moscow")

GAME_CATALOG: dict[str, str] = {
    "cs2": "CS2",
    "dota2": "Dota 2",
}

_FORBIDDEN_PROCESS_CHARS = frozenset("/\\\"'*?<>|:")
_KNOWN_PROCESS_NAMES = frozenset(name.lower() for name in GAME_PROCESS_NAMES)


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


class LoyaltyGameProcessConflict(ValueError):
    """Имя процесса совпадает с известной игрой или существующим процессом."""


@dataclasses.dataclass(frozen=True)
class LoyaltyGameProcess:
    id: uuid.UUID
    key: str
    title: str
    process_name: str
    active: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime
    revision: int = 1

    def __post_init__(self) -> None:
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("Ревизия процесса должна быть целым числом не менее 1")
        if not isinstance(self.id, uuid.UUID):
            raise ValueError("Идентификатор процесса должен быть UUID")
        if not isinstance(self.title, str):
            raise ValueError("Укажите название процесса")
        title = self.title.strip()
        if not 1 <= len(title) <= 128:
            raise ValueError("Название процесса должно содержать от 1 до 128 символов")
        if not is_custom_game_key(self.key):
            raise ValueError("Ключ процесса задаётся сервером")
        if not isinstance(self.process_name, str):
            raise ValueError("Укажите имя процесса")
        if any(not char.isprintable() for char in self.process_name):
            raise ValueError("Имя процесса содержит недопустимые символы")
        process_name = self.process_name.strip().lower()
        if not process_name:
            raise ValueError("Имя процесса не может быть пустым")
        if "." not in process_name:
            process_name += ".exe"
        elif not process_name.endswith(".exe"):
            raise ValueError("Имя процесса должно заканчиваться на .exe")
        if len(process_name) > 128:
            raise ValueError("Имя процесса не длиннее 128 символов")
        if ".." in process_name or any(char in _FORBIDDEN_PROCESS_CHARS for char in process_name):
            raise ValueError("Имя процесса содержит недопустимые символы")
        if process_name in _KNOWN_PROCESS_NAMES:
            raise LoyaltyGameProcessConflict("Имя процесса совпадает с известной игрой")
        if not isinstance(self.active, bool):
            raise ValueError("Поле активности процесса должно быть логическим")
        created_at = _aware_utc(self.created_at, "created_at")
        updated_at = _aware_utc(self.updated_at, "updated_at")
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "process_name", process_name)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


GAME_PROCESS_DATA_FIELDS = ("key", "title", "process_name", "active", "revision")


def game_process_data_equal(left: LoyaltyGameProcess, right: LoyaltyGameProcess) -> bool:
    return all(getattr(left, field) == getattr(right, field) for field in GAME_PROCESS_DATA_FIELDS)


def make_game_process(
    *,
    title: str,
    process_name: str,
    created_at: datetime.datetime,
    active: bool = True,
) -> LoyaltyGameProcess:
    now = _aware_utc(created_at, "created_at")
    return LoyaltyGameProcess(
        id=uuid.uuid4(),
        key=new_custom_game_key(),
        title=title,
        process_name=process_name,
        active=active,
        created_at=now,
        updated_at=now,
    )


LOYALTY_REWARD_PREFIX = "loyalty-reward"


def loyalty_reward_prefix(client_id: uuid.UUID) -> str:
    return f"{LOYALTY_REWARD_PREFIX}:{client_id}:"


def loyalty_reward_key(
    client_id: uuid.UUID, promotion_id: uuid.UUID, achievement_number: int
) -> str:
    return f"{LOYALTY_REWARD_PREFIX}:{client_id}:{promotion_id}:{achievement_number}"


def loyalty_reward_reason(promotion_id: uuid.UUID, achievement_number: int) -> str:
    return f"Награда за задание {promotion_id} #{achievement_number}"


def is_loyalty_reward_reason(reason: str, promotion_id: uuid.UUID, achievement_number: int) -> bool:
    # Historical operations keep the pre-rename "акцию" reason; recognize both.
    return reason in (
        loyalty_reward_reason(promotion_id, achievement_number),
        f"Награда за акцию {promotion_id} #{achievement_number}",
    )


def display_reward_promotion_title(
    title: str, promotion_id: uuid.UUID, *, promotion_exists: bool
) -> str:
    # Legacy fallback titles keep the old "Акция {id}" wording; show the new one on read
    # only when the promotion no longer exists, so a real title is never rewritten.
    if not promotion_exists and title == f"Акция {promotion_id}":
        return f"Задание {promotion_id}"
    return title


def parse_loyalty_reward_key(key: str) -> tuple[uuid.UUID, int] | None:
    parts = key.split(":")
    if len(parts) != 4 or parts[0] != LOYALTY_REWARD_PREFIX:
        return None
    try:
        promotion_id = uuid.UUID(parts[2])
        achievement_number = int(parts[3])
    except (TypeError, ValueError):
        return None
    if achievement_number <= 0:
        return None
    return promotion_id, achievement_number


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
            raise ValueError("Идентификатор задания должен быть UUID")
        if not isinstance(self.title, str):
            raise ValueError("Укажите название задания")
        title = self.title.strip()
        if not 1 <= len(title) <= 128:
            raise ValueError("Название задания должно содержать от 1 до 128 символов")
        try:
            condition = (
                self.condition
                if isinstance(self.condition, PromotionCondition)
                else PromotionCondition(self.condition)
            )
        except ValueError as error:
            raise ValueError("Условие задания неизвестно") from error
        starts_at = _aware_utc(self.starts_at, "starts_at")
        ends_at = _aware_utc(self.ends_at, "ends_at")
        if ends_at <= starts_at:
            raise ValueError("Окончание задания должно быть позже начала")
        if condition is PromotionCondition.GAME_TIME:
            if not isinstance(self.game_key, str) or (
                self.game_key not in GAME_CATALOG and not is_custom_game_key(self.game_key)
            ):
                raise ValueError("Игра задания неизвестна")
        elif self.game_key is not None:
            raise ValueError("Игру задания можно указать только для условия «Время в игре»")
        threshold = _strict_int(self.threshold, "threshold")
        if threshold <= 0:
            raise ValueError("Порог задания должен быть положительным")
        if threshold > _threshold_limit(condition):
            raise ValueError("Порог задания превышает допустимый предел")
        reward_cents = _strict_int(self.reward_cents, "reward_cents")
        if not 1 <= reward_cents <= MAX_REWARD_CENTS:
            raise ValueError("Награда задания должна быть от 1 до 1000000000000")
        if not isinstance(self.repeatable, bool) or not isinstance(self.active, bool):
            raise ValueError("Поля повторяемости и активности задания должны быть логическими")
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


def promotion_condition_summary(
    promotion: LoyaltyPromotion, game_titles: Mapping[str, str] | None = None
) -> str:
    threshold = promotion.threshold
    if promotion.condition is PromotionCondition.GAME_TIME:
        key = promotion.game_key or ""
        titles = game_titles or {}
        title = titles.get(key) or GAME_CATALOG.get(key) or key
        return f"Время в игре {title}: {threshold} мин"
    if promotion.condition is PromotionCondition.TOTAL_TIME:
        return f"Общее игровое время: {threshold} мин"
    if promotion.condition is PromotionCondition.VISITS:
        return f"Визиты: {threshold}"
    if promotion.condition is PromotionCondition.STREAK:
        return f"Серия дней подряд: {threshold}"
    return f"Расходы: {threshold // 100},{threshold % 100:02d} ₽"


def promotion_progress_unit(condition: PromotionCondition) -> str:
    if condition in (PromotionCondition.GAME_TIME, PromotionCondition.TOTAL_TIME):
        return "minutes"
    if condition is PromotionCondition.VISITS:
        return "visits"
    if condition is PromotionCondition.STREAK:
        return "days"
    return "cents"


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
        if (
            not isinstance(self.game_key, str)
            or not self.game_key.strip()
            or len(self.game_key) > 64
        ):
            raise ValueError("Ключ игры интервала должен быть непустым и не длиннее 64 символов")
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
class ActiveSession:
    started_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class ClientSessions:
    completed: list[CompletedSession]
    active: list[ActiveSession]


@dataclasses.dataclass(frozen=True)
class MonetaryDebit:
    created_at: datetime.datetime
    paid_cents: int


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
            session.started_at.astimezone(CLUB_TIMEZONE).date()
            for session in sessions
            if period_start <= session.started_at < period_end
        }
    )


def streak_lengths(dates: Iterable[datetime.date]) -> list[int]:
    lengths: list[int] = []
    previous: datetime.date | None = None
    for day in sorted(set(dates)):
        if previous is not None and (day - previous).days == 1:
            lengths[-1] += 1
        else:
            lengths.append(1)
        previous = day
    return lengths


def max_streak(dates: Iterable[datetime.date]) -> int:
    return max(streak_lengths(dates), default=0)


def streak_progress(
    dates: Iterable[datetime.date], threshold: int, repeatable: bool
) -> tuple[int, int]:
    """Return (achievement count, visible progress) for the streak condition."""
    lengths = streak_lengths(dates)
    if not lengths:
        return 0, 0
    if not repeatable:
        longest = max(lengths)
        return (1 if longest >= threshold else 0), min(longest, threshold)
    return sum(length // threshold for length in lengths), lengths[-1] % threshold
