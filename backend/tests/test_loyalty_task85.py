import asyncio
import dataclasses
import datetime
import uuid
from collections.abc import Callable

import pytest

from gameclub_backend.bootstrap import LoyaltyGameIntervalsAdapter
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.client_groups.application.service import ClientGroupService
from gameclub_backend.modules.client_groups.infrastructure.memory import (
    InMemoryClientGroupRepository,
)
from gameclub_backend.modules.clients.application.bonus import BonusCommand
from gameclub_backend.modules.clients.application.loyalty import LoyaltyService
from gameclub_backend.modules.clients.application.portal import ClientPortalService
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.bonus import BonusOperationKind
from gameclub_backend.modules.clients.infrastructure.loyalty_memory import (
    InMemoryLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.clients.loyalty import (
    ActiveSession,
    ClientSessions,
    CompletedSession,
    PromotionCondition,
    loyalty_reward_key,
    loyalty_reward_reason,
)
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    Session,
    SessionStatus,
)
from gameclub_backend.modules.sessions.infrastructure.memory import (
    InMemoryGameLaunchIntervalRepository,
    InMemorySessionRepository,
)

pytestmark = pytest.mark.unit

PRINCIPAL = Principal(
    subject_id="tester",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage", "clients.manage"}),
)


class FixedClock:
    def __init__(self, current: datetime.datetime) -> None:
        self.current = current

    def now(self) -> datetime.datetime:
        return self.current


class PausablePromotionSnapshotRepository(InMemoryLoyaltyRepository):
    def __init__(self, clients: InMemoryClientRepository) -> None:
        super().__init__(clients)
        self.pause_next_list = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def list_promotions(self):
        snapshot = await super().list_promotions()
        if self.pause_next_list:
            self.pause_next_list = False
            self.entered.set()
            await self.release.wait()
        return snapshot


class FailingIssueRepository(InMemoryLoyaltyRepository):
    def __init__(self, clients: InMemoryClientRepository) -> None:
        super().__init__(clients)
        self.fail_next_issue = False

    async def issue_reward_if_active(self, client_id, promotion_id, achievement_number, now):
        if self.fail_next_issue:
            self.fail_next_issue = False
            raise RuntimeError("atomic reward issue failed")
        return await super().issue_reward_if_active(
            client_id, promotion_id, achievement_number, now
        )


class CompletedSessionHistory:
    def __init__(self, repository: InMemorySessionRepository) -> None:
        self._repository = repository

    async def read_client_sessions(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> ClientSessions:
        rows = await self._repository.read_client_session_history(client_id, start_at, end_at)
        return ClientSessions(
            completed=[
                CompletedSession(row.started_at, row.ended_at)
                for row in rows
                if row.status is SessionStatus.COMPLETED and row.ended_at is not None
            ],
            active=[
                ActiveSession(row.started_at) for row in rows if row.status is SessionStatus.ACTIVE
            ],
        )


class EmptyPortalSessions:
    async def list_for_client(self, client_id, limit):
        return []

    async def list(self, workstation_id=None, active_only=False):
        return []

    async def read_client_sessions(self, client_id, start_at, end_at):
        return ClientSessions(completed=[], active=[])


class EmptyPortalCharges:
    async def list_charges_for_client(self, client_id, limit):
        return []


class EmptyPortalSales:
    async def list_sales(self, start_at=None, end_at=None, client_id=None, limit=100):
        return []


class EmptyPortalTariffs:
    async def list_tariffs(self):
        return []


@dataclasses.dataclass
class LoyaltyEnv:
    service: LoyaltyService
    clients: ClientService
    sessions: InMemorySessionRepository
    intervals: LoyaltyGameIntervalsAdapter
    clock: FixedClock
    audit: InMemoryAuditRepository | None
    repository: InMemoryLoyaltyRepository


async def _env(
    now: datetime.datetime,
    *,
    audit: InMemoryAuditRepository | None = None,
    debt_limit: int | None = None,
    repository_factory: Callable[
        [InMemoryClientRepository], InMemoryLoyaltyRepository
    ] = InMemoryLoyaltyRepository,
) -> LoyaltyEnv:
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    groups = None
    if debt_limit is not None:
        groups = InMemoryClientGroupRepository()
        group_service = ClientGroupService(groups, clock=clock)
        await group_service.create(
            "debt",
            "Debt group",
            allow_negative_balance=True,
            negative_balance_limit_cents=debt_limit,
            is_default=True,
        )
    clients = ClientService(client_repository, clock=clock, groups=groups)
    sessions = InMemorySessionRepository()
    intervals = LoyaltyGameIntervalsAdapter(InMemoryGameLaunchIntervalRepository(sessions))
    repository = repository_factory(client_repository)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=CompletedSessionHistory(sessions),
        intervals=intervals,
        clock=clock,
        audit=audit,
    )
    return LoyaltyEnv(service, clients, sessions, intervals, clock, audit, repository)


def _portal(env: LoyaltyEnv) -> ClientPortalService:
    return ClientPortalService(
        clients=env.clients,
        sessions=EmptyPortalSessions(),
        charges=EmptyPortalCharges(),
        sales=EmptyPortalSales(),
        tariffs=EmptyPortalTariffs(),
        tasks=env.service,
        clock=env.clock,
    )


def _completed_session(
    client_id: uuid.UUID,
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
    session_id: uuid.UUID | None = None,
) -> Session:
    return Session(
        id=session_id or uuid.uuid4(),
        workstation_id=uuid.uuid4(),
        client_id=client_id,
        guest_name=None,
        status=SessionStatus.COMPLETED,
        started_at=started_at,
        ended_at=ended_at,
        source="operator",
        created_by="operator",
        created_at=started_at,
    )


def _active_session(
    client_id: uuid.UUID,
    started_at: datetime.datetime,
    session_id: uuid.UUID | None = None,
) -> Session:
    return Session(
        id=session_id or uuid.uuid4(),
        workstation_id=uuid.uuid4(),
        client_id=client_id,
        guest_name=None,
        status=SessionStatus.ACTIVE,
        started_at=started_at,
        ended_at=None,
        source="operator",
        created_by="operator",
        created_at=started_at,
    )


async def _seed_interval(
    intervals: LoyaltyGameIntervalsAdapter,
    client_id: uuid.UUID,
    session_id: uuid.UUID,
    game_key: str,
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
    *,
    confirmed_at: datetime.datetime | None = None,
) -> None:
    sessions = getattr(intervals.repository, "_sessions", None)
    if sessions is not None and await sessions.get(session_id) is None:
        await sessions.save(_completed_session(client_id, started_at, ended_at, session_id))
    await intervals.repository.save(
        None,
        GameLaunchInterval(
            event_id=uuid.uuid4(),
            operation_id=uuid.uuid4(),
            session_id=session_id,
            client_id=client_id,
            device_id="task85-test-device",
            game_key=game_key,
            started_at=started_at,
            ended_at=ended_at,
            occurred_at=ended_at,
            confirmed_at=confirmed_at or ended_at,
        ),
    )


async def _create_promotion(
    service: LoyaltyService,
    now: datetime.datetime,
    **overrides,
):
    values = {
        "title": "Promotion",
        "starts_at": now - datetime.timedelta(days=1),
        "ends_at": now + datetime.timedelta(days=1),
        "condition": PromotionCondition.GAME_TIME,
        "game_key": "cs2",
        "threshold": 60,
        "reward_cents": 10000,
        "repeatable": False,
        "active": True,
    }
    values.update(overrides)
    return await service.create_promotion(PRINCIPAL, **values)


async def _update_promotion(service: LoyaltyService, promotion, **overrides):
    values = {
        "title": promotion.title,
        "starts_at": promotion.starts_at,
        "ends_at": promotion.ends_at,
        "condition": promotion.condition,
        "game_key": promotion.game_key,
        "threshold": promotion.threshold,
        "reward_cents": promotion.reward_cents,
        "repeatable": promotion.repeatable,
        "active": promotion.active,
    }
    values.update(overrides)
    return await service.update_promotion(promotion.id, PRINCIPAL, **values)


def _promotion_by_title(card, title: str):
    return next(item for item in card.promotions if item.promotion.title == title)


def _rewards_by_number(rewards, promotion_id: uuid.UUID):
    return {
        reward.achievement_number: reward
        for reward in rewards
        if reward.promotion_id == promotion_id
    }


async def test_period_boundaries_clip_time_and_ignore_visits_started_at_end():
    """
    Проверяет полуоткрытый срок акции [starts_at, ends_at): сессия до начала
    не даёт визит, но её часть входит во время; сессия, пересекающая конец,
    обрезается; сессия, начавшаяся ровно в ends_at, не входит.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85BoundaryFox")
    starts_at = datetime.datetime(2026, 12, 22, 10, tzinfo=datetime.UTC)
    ends_at = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)

    await _create_promotion(
        env.service,
        now,
        title="Game",
        starts_at=starts_at,
        ends_at=ends_at,
        threshold=100,
    )
    await _create_promotion(
        env.service,
        now,
        title="Total",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=100,
    )
    await _create_promotion(
        env.service,
        now,
        title="Visits",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=10,
    )

    first_session_id = uuid.uuid4()
    await env.sessions.save(
        _completed_session(
            client.id,
            datetime.datetime(2026, 12, 22, 9, 30, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 10, 40, tzinfo=datetime.UTC),
            first_session_id,
        )
    )
    await _seed_interval(
        env.intervals,
        client.id,
        first_session_id,
        "cs2",
        datetime.datetime(2026, 12, 22, 9, 50, tzinfo=datetime.UTC),
        datetime.datetime(2026, 12, 22, 10, 30, tzinfo=datetime.UTC),
    )
    second_session_id = uuid.uuid4()
    await env.sessions.save(
        _completed_session(
            client.id,
            datetime.datetime(2026, 12, 22, 11, 40, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 12, 30, tzinfo=datetime.UTC),
            second_session_id,
        )
    )
    await _seed_interval(
        env.intervals,
        client.id,
        second_session_id,
        "cs2",
        datetime.datetime(2026, 12, 22, 11, 40, tzinfo=datetime.UTC),
        datetime.datetime(2026, 12, 22, 12, 30, tzinfo=datetime.UTC),
    )
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.UTC),
        datetime.datetime(2026, 12, 22, 12, 30, tzinfo=datetime.UTC),
    )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _promotion_by_title(card, "Game").progress == 50
    assert _promotion_by_title(card, "Total").progress == 60
    assert _promotion_by_title(card, "Visits").progress == 1
    assert all(item.awarded_count == 0 for item in card.promotions)
    assert card.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0


async def test_game_intervals_merge_overlap_and_adjacent_before_flooring_minutes():
    """
    Проверяет, что перекрывающиеся и соседние интервалы одной игры
    объединяются до суммирования, а точные секунды переводятся в минуты
    округлением вниз один раз: 640 + 640 секунд дают 21 минуту, а не 31/30.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85MergeFox")
    period_start = datetime.datetime(2026, 12, 22, 10, tzinfo=datetime.UTC)
    period_end = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    await _create_promotion(
        env.service,
        now,
        title="Merge",
        starts_at=period_start,
        ends_at=period_end,
        threshold=100,
    )
    session_id = uuid.uuid4()
    await env.sessions.save(
        _completed_session(
            client.id,
            datetime.datetime(2026, 12, 22, 10, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 10, 30, tzinfo=datetime.UTC),
            session_id,
        )
    )
    for started_at, ended_at in [
        (
            datetime.datetime(2026, 12, 22, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 10, 10, 40, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 22, 10, 10, 40, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 10, 21, 20, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 22, 10, 5, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 10, 15, tzinfo=datetime.UTC),
        ),
    ]:
        await _seed_interval(env.intervals, client.id, session_id, "cs2", started_at, ended_at)

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _promotion_by_title(card, "Merge").progress == 21
    assert [(game.game_key, game.minutes) for game in card.games] == [("cs2", 21)]
    assert card.rewards == []


async def test_visits_and_streak_use_moscow_local_dates():
    """
    Проверяет, что визиты и серии считаются по локальной дате Europe/Moscow:
    две сессии с разными UTC-датами, но одним московским днём дают один визит.
    """
    now = datetime.datetime(2026, 12, 23, 6, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85MoscowFox")
    await _create_promotion(
        env.service,
        now,
        title="Visits",
        starts_at=datetime.datetime(2026, 12, 22, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 24, tzinfo=datetime.UTC),
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=10,
    )
    await _create_promotion(
        env.service,
        now,
        title="Streak",
        starts_at=datetime.datetime(2026, 12, 22, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 24, tzinfo=datetime.UTC),
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=10,
    )
    for started_at in (
        datetime.datetime(2026, 12, 22, 22, 30, tzinfo=datetime.UTC),
        datetime.datetime(2026, 12, 23, 0, 30, tzinfo=datetime.UTC),
    ):
        await env.sessions.save(
            _completed_session(client.id, started_at, started_at + datetime.timedelta(minutes=30))
        )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _promotion_by_title(card, "Visits").progress == 1
    assert _promotion_by_title(card, "Streak").progress == 1
    assert card.rewards == []


async def test_repeatable_streak_awards_per_series_and_shows_latest_remainder():
    """
    Проверяет повторяемую серию с порогом 3 дня: серии 1–3 и 5–7 декабря дают
    две награды, визит 8 декабря показывает остаток 1 день, семь дней подряд
    дают две награды и остаток 1 день.
    """
    now = datetime.datetime(2026, 12, 15, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    first = await env.clients.create("Task85RepeatStreakFirstFox")
    second = await env.clients.create("Task85RepeatStreakSecondFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Streak repeatable",
        starts_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=3,
        reward_cents=10000,
        repeatable=True,
    )

    async def add_days(client_id: uuid.UUID, days: tuple[int, ...]) -> None:
        for day in days:
            started_at = datetime.datetime(2026, 12, day, 10, tzinfo=datetime.UTC)
            await env.sessions.save(
                _completed_session(
                    client_id, started_at, started_at + datetime.timedelta(minutes=30)
                )
            )

    await add_days(first.id, (1, 2, 3))
    card = await env.service.get_client_loyalty(first.id, PRINCIPAL)
    progress = _promotion_by_title(card, "Streak repeatable")
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert progress.progress == 0
    assert _rewards_by_number(card.rewards, promotion.id).keys() == {1}

    await add_days(first.id, (5, 6, 7))
    card = await env.service.get_client_loyalty(first.id, PRINCIPAL)
    progress = _promotion_by_title(card, "Streak repeatable")
    assert progress.awarded_count == 2
    assert progress.rewarded_cents == 20000
    assert progress.progress == 0
    assert _rewards_by_number(card.rewards, promotion.id).keys() == {1, 2}

    await add_days(first.id, (8,))
    card = await env.service.get_client_loyalty(first.id, PRINCIPAL)
    progress = _promotion_by_title(card, "Streak repeatable")
    assert progress.awarded_count == 2
    assert progress.rewarded_cents == 20000
    assert progress.progress == 1
    assert (await env.clients.get_bonus_wallet(first.id)).total_cents == 20000

    await add_days(second.id, (1, 2, 3, 4, 5, 6, 7))
    card = await env.service.get_client_loyalty(second.id, PRINCIPAL)
    progress = _promotion_by_title(card, "Streak repeatable")
    assert progress.awarded_count == 2
    assert progress.rewarded_cents == 20000
    assert progress.progress == 1
    assert _rewards_by_number(card.rewards, promotion.id).keys() == {1, 2}
    assert (await env.clients.get_bonus_wallet(second.id)).total_cents == 20000


async def test_single_streak_awards_once_and_caps_progress_at_threshold():
    """
    Проверяет разовую серию с порогом 3: серии 1–3 и 5–7 декабря дают одну
    награду, показывают прогресс 3 дня и не выдают награду повторно.
    """
    now = datetime.datetime(2026, 12, 15, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85OnceStreakFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Streak once",
        starts_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=3,
        reward_cents=10000,
        repeatable=False,
    )
    for day in (1, 2, 3, 5, 6, 7):
        started_at = datetime.datetime(2026, 12, day, 10, tzinfo=datetime.UTC)
        await env.sessions.save(
            _completed_session(client.id, started_at, started_at + datetime.timedelta(minutes=30))
        )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(card, "Streak once")
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert progress.progress == 3
    assert _rewards_by_number(card.rewards, promotion.id).keys() == {1}

    started_at = datetime.datetime(2026, 12, 8, 10, tzinfo=datetime.UTC)
    await env.sessions.save(
        _completed_session(client.id, started_at, started_at + datetime.timedelta(minutes=30))
    )
    repeated = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(repeated, "Streak once")
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert progress.progress == 3
    assert _rewards_by_number(repeated.rewards, promotion.id).keys() == {1}
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_active_session_game_intervals_are_live_but_reward_waits_for_completion():
    """
    Проверяет, что интервалы игры активной сессии сразу входят в live-прогресс
    и games, но награда не выдаётся до перевода сессии в COMPLETED.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85ActiveGameFox")
    await _create_promotion(
        env.service,
        now,
        title="Game active",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=30,
        reward_cents=10000,
    )
    session_id = uuid.uuid4()
    started_at = now - datetime.timedelta(minutes=50)
    active = _active_session(client.id, started_at, session_id)
    await env.sessions.save(active)
    await _seed_interval(
        env.intervals,
        client.id,
        session_id,
        "cs2",
        started_at,
        now - datetime.timedelta(minutes=20),
    )

    before = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(before, "Game active")
    assert progress.progress == 30
    assert progress.awarded_count == 0
    assert [(game.game_key, game.minutes) for game in before.games] == [("cs2", 30)]
    assert before.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now - datetime.timedelta(minutes=10)))
    after = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = _promotion_by_title(after, "Game active")
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 10000
    assert len(after.rewards) == 1
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_spend_during_active_session_is_live_but_reward_waits_for_completion():
    """
    Проверяет, что списание во время активной сессии сразу входит в live-прогресс,
    но награда за него выдаётся только после завершения сессии; списание до
    сессии считается всегда.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85ActiveSpendFox")
    await _create_promotion(
        env.service,
        now,
        title="Spend active",
        starts_at=now - datetime.timedelta(hours=3),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=700,
        reward_cents=10000,
    )

    env.clock.current = now - datetime.timedelta(hours=2)
    await env.clients.top_up(client.id, 10000, 0, "Opening", "operator", "task85-spend-top-up")
    session_started = now - datetime.timedelta(minutes=50)
    session_id = uuid.uuid4()
    active = _active_session(client.id, session_started, session_id)
    await env.sessions.save(active)

    env.clock.current = now - datetime.timedelta(minutes=55)
    await env.clients.debit(client.id, 300, "Before session", "operator", "task85-debit-before")
    env.clock.current = now - datetime.timedelta(minutes=40)
    await env.clients.debit(client.id, 400, "During session", "operator", "task85-debit-during")

    env.clock.current = now
    before = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(before, "Spend active")
    assert progress.progress == 700
    assert progress.awarded_count == 0
    assert before.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now - datetime.timedelta(minutes=20)))
    after = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(after, "Spend active")
    assert progress.progress == 700
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert len(after.rewards) == 1
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_total_time_repeatable_shows_threshold_while_active_and_remainder_after():
    """
    Проверяет total_time: активная сессия даёт live-время до now, но награда
    выдаётся только после COMPLETED; пока лимит не выдан, показывается порог,
    после выдачи — остаток.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85LiveTotalFox")
    await _create_promotion(
        env.service,
        now,
        title="Total live",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=60,
        reward_cents=10000,
        repeatable=True,
    )
    await env.sessions.save(
        _completed_session(
            client.id,
            now - datetime.timedelta(minutes=90),
            now - datetime.timedelta(minutes=50),
        )
    )
    session_id = uuid.uuid4()
    active = _active_session(client.id, now - datetime.timedelta(minutes=20), session_id)
    await env.sessions.save(active)

    before = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(before, "Total live")
    assert progress.progress == 60
    assert progress.awarded_count == 0
    assert before.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    after = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(after, "Total live")
    assert progress.progress == 0
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert len(after.rewards) == 1
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_visits_and_streak_include_active_session_date_but_award_after_completion():
    """
    Проверяет visits и repeatable streak: дата старта активной сессии входит в
    live-прогресс и доводит его до порога, но награды выдаются только после
    COMPLETED завершённой сессии, после чего показывается остаток.
    """
    now = datetime.datetime(2026, 12, 23, 6, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85LiveVisitStreakFox")
    await _create_promotion(
        env.service,
        now,
        title="Visits live",
        starts_at=datetime.datetime(2026, 12, 20, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 25, tzinfo=datetime.UTC),
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=3,
        reward_cents=10000,
        repeatable=True,
    )
    await _create_promotion(
        env.service,
        now,
        title="Streak live",
        starts_at=datetime.datetime(2026, 12, 20, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 25, tzinfo=datetime.UTC),
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=3,
        reward_cents=10000,
        repeatable=True,
    )
    for day in (21, 22):
        started_at = datetime.datetime(2026, 12, day, 10, tzinfo=datetime.UTC)
        await env.sessions.save(
            _completed_session(client.id, started_at, started_at + datetime.timedelta(minutes=30))
        )
    active = _active_session(client.id, datetime.datetime(2026, 12, 23, 5, tzinfo=datetime.UTC))
    await env.sessions.save(active)

    before = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _promotion_by_title(before, "Visits live").progress == 3
    assert _promotion_by_title(before, "Streak live").progress == 3
    assert all(item.awarded_count == 0 for item in before.promotions)
    assert before.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    after = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    for title in ("Visits live", "Streak live"):
        progress = _promotion_by_title(after, title)
        assert progress.progress == 0
        assert progress.awarded_count == 1
        assert progress.rewarded_cents == 10000
    assert len(after.rewards) == 2
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 20000


async def test_portal_tasks_show_active_session_live_progress_without_early_reward():
    """
    Проверяет portal tasks: подтверждённые интервалы активной сессии поднимают
    live-прогресс до порога, но награда не выдаётся до COMPLETED; после
    завершения snapshot показывает выданную награду и остаток.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("Task85PortalLiveFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Portal live",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=30,
        reward_cents=10000,
        repeatable=True,
    )
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(minutes=80),
        now - datetime.timedelta(minutes=70),
    )
    session_id = uuid.uuid4()
    active = _active_session(client.id, now - datetime.timedelta(minutes=60), session_id)
    await env.sessions.save(active)
    await _seed_interval(
        env.intervals,
        client.id,
        session_id,
        "cs2",
        now - datetime.timedelta(minutes=40),
        now - datetime.timedelta(minutes=15),
    )

    before = await portal.snapshot(client.id)
    task = {item.id: item for item in before.tasks}[str(promotion.id)]
    assert task.progress_value == 30
    assert task.award_count == 0
    assert task.awarded_bonus_cents == 0
    assert before.bonus_wallet.total_cents == 0
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    after = await portal.snapshot(client.id)
    task = {item.id: item for item in after.tasks}[str(promotion.id)]
    assert task.progress_value == 5
    assert task.award_count == 1
    assert task.awarded_bonus_cents == 10000
    assert after.bonus_wallet.total_cents == 10000


async def test_spend_counts_paid_debt_and_repayment_retroactively_in_original_window():
    """
    Проверяет, что в расходы входит только оплаченная часть долга: списание
    1000 ₽ с оплатой 400 ₽ даёт 400 ₽, а погашение 600 ₽ после окончания окна
    увеличивает прогресс до 1000 ₽ по дате исходного списания; пополнения не
    считаются расходом.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now, debt_limit=1000)
    client = await env.clients.create("Task85DebtFox")
    period_start = now - datetime.timedelta(hours=4)
    period_end = now - datetime.timedelta(hours=2)
    env.clock.current = now - datetime.timedelta(hours=5)
    await _create_promotion(
        env.service,
        now,
        title="Debt spend",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=1000,
        reward_cents=5000,
    )

    env.clock.current = now - datetime.timedelta(hours=3)
    await env.clients.top_up(client.id, 400, 0, "Partial", "operator", "task85-debt-partial")
    env.clock.current = now - datetime.timedelta(hours=2, minutes=30)
    await env.clients.debit(
        client.id,
        1000,
        "Debt debit",
        "operator",
        "task85-debt-debit",
        allow_negative_balance=True,
    )

    env.clock.current = now
    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = _promotion_by_title(first, "Debt spend")
    assert promotion.progress == 400
    assert promotion.awarded_count == 0
    assert first.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.clients.top_up(client.id, 600, 0, "Repay", "operator", "task85-debt-repay")
    second = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = _promotion_by_title(second, "Debt spend")
    assert promotion.progress == 1000
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 5000
    assert len(second.rewards) == 1
    assert second.rewards[0].achievement_number == 1
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 5000


async def test_spend_ignores_top_ups_and_bonus_part():
    """
    Проверяет, что расходы учитывают только оплаченную денежную часть
    списания и игнорируют пополнения и бонусные списания.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85BonusSpendFox")
    await _create_promotion(
        env.service,
        now,
        title="Money only",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=1000,
        reward_cents=10000,
    )
    env.clock.current = now - datetime.timedelta(hours=1)
    await env.clients.top_up(client.id, 10000, 0, "Opening", "operator", "task85-bonus-top-up")
    await env.clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            5000,
            "operator",
            "Bonus balance",
            "task85-bonus-fill",
        )
    )
    await env.clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.DEBIT,
            3000,
            "operator",
            "Bonus part",
            "task85-bonus-part",
        )
    )
    env.clock.current = now - datetime.timedelta(minutes=30)
    await env.clients.debit(client.id, 700, "Money part", "operator", "task85-money-part")

    env.clock.current = now
    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = _promotion_by_title(card, "Money only")
    assert promotion.progress == 700
    assert promotion.awarded_count == 0
    assert card.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 2000


async def test_late_event_after_period_end_awards_on_active_promotion_with_issue_time():
    """
    Проверяет, что поздний подтверждённый факт со временем внутри срока
    учитывается после ends_at при active=true, награда получает фактическое
    время выдачи, а повторное чтение идемпотентно.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85LateEventFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Late game",
        starts_at=datetime.datetime(2026, 12, 22, 8, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.UTC),
        threshold=30,
        reward_cents=10000,
    )
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        datetime.datetime(2026, 12, 22, 8, 20, tzinfo=datetime.UTC),
        datetime.datetime(2026, 12, 22, 8, 50, tzinfo=datetime.UTC),
        confirmed_at=datetime.datetime(2026, 12, 22, 11, tzinfo=datetime.UTC),
    )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(card, "Late game")
    assert progress.promotion.status_at(now) == "ended"
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert len(card.rewards) == 1
    assert card.rewards[0].achievement_number == 1
    assert card.rewards[0].issued_at == now
    assert card.rewards[0].promotion_id == promotion.id
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000

    repeated = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(repeated.rewards) == 1
    assert repeated.rewards[0].id == card.rewards[0].id
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000
    operations = await env.clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 1


async def test_inactive_promotion_holds_late_event_and_resumes_once_after_reenable():
    """
    Проверяет, что при active=false новые выдачи не происходят, повторное
    включение продолжает выдачу по позднему факту один раз без дублей номеров.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85PausedFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Paused game",
        starts_at=datetime.datetime(2026, 12, 22, 8, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.UTC),
        threshold=30,
        reward_cents=10000,
    )
    stopped = await _update_promotion(env.service, promotion, active=False)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        datetime.datetime(2026, 12, 22, 8, 20, tzinfo=datetime.UTC),
        datetime.datetime(2026, 12, 22, 8, 50, tzinfo=datetime.UTC),
        confirmed_at=datetime.datetime(2026, 12, 22, 11, tzinfo=datetime.UTC),
    )

    paused = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert paused.promotions == []
    assert paused.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await _update_promotion(env.service, stopped, active=True)
    resumed = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(resumed, "Paused game")
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert len(resumed.rewards) == 1
    assert resumed.rewards[0].achievement_number == 1
    assert resumed.rewards[0].issued_at == now
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000

    repeated = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(repeated.rewards) == 1
    assert repeated.rewards[0].id == resumed.rewards[0].id
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000
    operations = await env.clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 1


async def test_raise_threshold_and_amount_preserves_rewards_and_issues_next_number():
    """
    Проверяет пример редактирования: на 20 ч выдан №1 (100); после поднятия
    порога до 25 ч и суммы до 150 на 20 и 25 ч новых выдач нет, №1 сохраняет
    название и сумму; на 50 ч выдаётся №2 (150) с текущим названием.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    audit = InMemoryAuditRepository()
    env = await _env(now, audit=audit)
    client = await env.clients.create("Task85RaiseFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="CS2 20h",
        starts_at=now - datetime.timedelta(days=5),
        ends_at=now + datetime.timedelta(days=1),
        threshold=1200,
        reward_cents=10000,
        repeatable=True,
    )
    start = now - datetime.timedelta(days=2)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(hours=20),
    )

    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(first, "CS2 20h")
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert _rewards_by_number(first.rewards, promotion.id)[1].reward_cents == 10000
    assert _rewards_by_number(first.rewards, promotion.id)[1].promotion_title == "CS2 20h"

    updated = await _update_promotion(
        env.service,
        promotion,
        title="CS2 25h",
        threshold=1500,
        reward_cents=15000,
    )
    assert updated.id == promotion.id
    updated_events = [
        event for event in audit.events if event.action == "loyalty_promotion.updated"
    ]
    assert len(updated_events) == 1
    assert updated_events[0].actor_id == "tester"
    assert updated_events[0].resource_path == f"/api/v1/loyalty/promotions/{promotion.id}"
    assert updated_events[0].status_code == 200

    at_twenty = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(at_twenty, "CS2 25h")
    assert progress.progress == 1200
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    reward_one = _rewards_by_number(at_twenty.rewards, promotion.id)[1]
    assert reward_one.promotion_title == "CS2 20h"
    assert reward_one.reward_cents == 10000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000

    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start + datetime.timedelta(hours=20),
        start + datetime.timedelta(hours=25),
    )
    at_twenty_five = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(at_twenty_five, "CS2 25h")
    assert progress.progress == 0
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    assert len(at_twenty_five.rewards) == 1

    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start + datetime.timedelta(hours=25),
        start + datetime.timedelta(hours=50),
    )
    at_fifty = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(at_fifty, "CS2 25h")
    assert progress.progress == 0
    assert progress.awarded_count == 2
    assert progress.rewarded_cents == 25000
    rewards = _rewards_by_number(at_fifty.rewards, promotion.id)
    assert rewards.keys() == {1, 2}
    assert rewards[1].promotion_title == "CS2 20h"
    assert rewards[1].reward_cents == 10000
    assert rewards[2].promotion_title == "CS2 25h"
    assert rewards[2].reward_cents == 15000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 25000


async def test_lower_threshold_issues_next_number_at_current_amount():
    """
    Проверяет снижение порога до 10 ч при прогрессе 25 ч: уже выданный №1
    сохраняет старую сумму и название, а №2 выдаётся по текущей сумме.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85LowerFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Lower 20h",
        starts_at=now - datetime.timedelta(days=5),
        ends_at=now + datetime.timedelta(days=1),
        threshold=1200,
        reward_cents=10000,
        repeatable=True,
    )
    start = now - datetime.timedelta(days=3)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(hours=25),
    )
    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(first, "Lower 20h")
    assert progress.progress == 300
    assert progress.awarded_count == 1
    reward_one = _rewards_by_number(first.rewards, promotion.id)[1]
    assert reward_one.reward_cents == 10000
    assert reward_one.promotion_title == "Lower 20h"

    await _update_promotion(
        env.service,
        promotion,
        title="Lower 10h",
        threshold=600,
        reward_cents=15000,
    )
    second = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(second, "Lower 10h")
    assert progress.progress == 300
    assert progress.awarded_count == 2
    assert progress.rewarded_cents == 25000
    rewards = _rewards_by_number(second.rewards, promotion.id)
    assert rewards.keys() == {1, 2}
    assert rewards[1].promotion_title == "Lower 20h"
    assert rewards[1].reward_cents == 10000
    assert rewards[2].promotion_title == "Lower 10h"
    assert rewards[2].reward_cents == 15000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 25000


async def test_condition_and_game_key_changes_recalculate_without_reusing_numbers():
    """
    Проверяет, что смена игры и условия пересчитывает прогресс по новому
    источнику, сохраняет прежние награды и выдаёт только новые номера достижений.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85SwitchFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Switch",
        starts_at=now - datetime.timedelta(days=1),
        ends_at=now + datetime.timedelta(days=1),
        threshold=60,
        reward_cents=10000,
        repeatable=True,
    )
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(hours=5),
        now - datetime.timedelta(hours=4),
    )
    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _promotion_by_title(first, "Switch").awarded_count == 1
    reward_one = _rewards_by_number(first.rewards, promotion.id)[1]
    assert reward_one.reward_cents == 10000
    assert reward_one.promotion_title == "Switch"

    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "dota2",
        now - datetime.timedelta(hours=3),
        now - datetime.timedelta(hours=1),
    )
    still_cs2 = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _promotion_by_title(still_cs2, "Switch").awarded_count == 1

    await _update_promotion(
        env.service,
        promotion,
        title="Switch dota2",
        game_key="dota2",
        reward_cents=12000,
    )
    by_game = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(by_game, "Switch dota2")
    assert progress.progress == 0
    assert progress.awarded_count == 2
    assert progress.rewarded_cents == 22000
    rewards = _rewards_by_number(by_game.rewards, promotion.id)
    assert rewards.keys() == {1, 2}
    assert rewards[1].promotion_title == "Switch"
    assert rewards[1].reward_cents == 10000
    assert rewards[2].promotion_title == "Switch dota2"
    assert rewards[2].reward_cents == 12000

    await _update_promotion(
        env.service,
        promotion,
        title="Switch total",
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=60,
        reward_cents=15000,
    )
    by_total = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(by_total, "Switch total")
    assert progress.progress == 0
    assert progress.awarded_count == 3
    assert progress.rewarded_cents == 37000
    rewards = _rewards_by_number(by_total.rewards, promotion.id)
    assert rewards.keys() == {1, 2, 3}
    assert rewards[1].promotion_title == "Switch"
    assert rewards[2].promotion_title == "Switch dota2"
    assert rewards[3].promotion_title == "Switch total"
    assert rewards[3].reward_cents == 15000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 37000


async def test_stopped_promotion_hidden_from_card_and_portal_but_keeps_history():
    """
    Проверяет остановку через active=false: акция скрывается из карточки и
    заданий портала, история выдач остаётся; статусы upcoming/active/ended
    определяются по now и сроку, портал показывает только active и текущие.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("Task85StopFox")

    env.clock.current = now - datetime.timedelta(minutes=5)
    active = await _create_promotion(
        env.service,
        now,
        title="Active",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=2),
        threshold=60,
        reward_cents=10000,
    )
    env.clock.current = now - datetime.timedelta(minutes=4)
    upcoming = await _create_promotion(
        env.service,
        now,
        title="Upcoming",
        starts_at=now + datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=2),
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
        reward_cents=500,
    )
    env.clock.current = now - datetime.timedelta(minutes=3)
    ended = await _create_promotion(
        env.service,
        now,
        title="Ended",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now - datetime.timedelta(hours=1),
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
        reward_cents=700,
    )
    env.clock.current = now - datetime.timedelta(minutes=2)
    stopped = await _create_promotion(
        env.service,
        now,
        title="Stopped",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=2),
        threshold=60,
        reward_cents=20000,
    )
    env.clock.current = now

    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(hours=1),
        now,
    )
    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    statuses = {
        item.promotion.title: item.status
        for item in card.promotions
        if item.promotion.id in {active.id, upcoming.id, ended.id, stopped.id}
    }
    assert statuses == {
        "Active": "active",
        "Upcoming": "upcoming",
        "Ended": "ended",
        "Stopped": "active",
    }
    rewards = _rewards_by_number(card.rewards, stopped.id)
    assert rewards.keys() == {1}
    assert rewards[1].reward_cents == 20000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 30000
    snapshot = await portal.snapshot(client.id)
    assert [task.id for task in snapshot.tasks] == [str(stopped.id), str(active.id)]

    await _update_promotion(env.service, stopped, active=False)
    after_stop = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    visible = {
        item.promotion.title: item.status
        for item in after_stop.promotions
        if item.promotion.id in {active.id, upcoming.id, ended.id, stopped.id}
    }
    assert visible == {
        "Active": "active",
        "Upcoming": "upcoming",
        "Ended": "ended",
    }
    assert _rewards_by_number(after_stop.rewards, stopped.id)[1].reward_cents == 20000
    assert _rewards_by_number(after_stop.rewards, active.id)[1].reward_cents == 10000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 30000
    snapshot = await portal.snapshot(client.id)
    assert [task.id for task in snapshot.tasks] == [str(active.id)]
    managed = {item.id: item for item in await env.service.list_promotions(PRINCIPAL)}
    assert managed[stopped.id].active is False


async def test_existing_actions_are_compatible_on_same_session_and_sum_in_wallet():
    """
    Проверяет пример совместимости: одна сессия 45 ч в CS2 даёт CS2-акции
    2 награды по 10000 и остаток 5 ч, акции общего времени — 1 награду 5000
    и прогресс 30 ч (cap порогом); суммарно 25000 попадает в кошелёк.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85CompatFox")
    cs2_promotion = await _create_promotion(
        env.service,
        now,
        title="CS2 20h",
        starts_at=now - datetime.timedelta(days=5),
        ends_at=now + datetime.timedelta(days=1),
        threshold=1200,
        reward_cents=10000,
        repeatable=True,
    )
    total_promotion = await _create_promotion(
        env.service,
        now,
        title="Total 30h",
        starts_at=now - datetime.timedelta(days=5),
        ends_at=now + datetime.timedelta(days=1),
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=1800,
        reward_cents=5000,
        repeatable=False,
    )
    start = now - datetime.timedelta(days=3)
    session_id = uuid.uuid4()
    await _seed_interval(
        env.intervals,
        client.id,
        session_id,
        "cs2",
        start,
        start + datetime.timedelta(hours=45),
    )
    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    cs2_progress = _promotion_by_title(card, "CS2 20h")
    total_progress = _promotion_by_title(card, "Total 30h")
    assert cs2_progress.progress == 300
    assert cs2_progress.awarded_count == 2
    assert cs2_progress.rewarded_cents == 20000
    assert _rewards_by_number(card.rewards, cs2_promotion.id).keys() == {1, 2}
    assert total_progress.awarded_count == 1
    assert total_progress.rewarded_cents == 5000
    assert _rewards_by_number(card.rewards, total_promotion.id).keys() == {1}
    assert len(card.rewards) == 3
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 25000
    assert (await env.clients.get(client.id)).balance_bonus == 250
    assert total_progress.progress == 1800


async def test_cs2_threshold_boundary_1199_and_1200_minutes():
    """
    Проверяет границу порога CS2: 1199 минут не дают наград, а ровно 1200
    минут выдают одну награду.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85ThresholdFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="CS2 1200",
        starts_at=now - datetime.timedelta(days=2),
        ends_at=now + datetime.timedelta(days=1),
        threshold=1200,
        reward_cents=10000,
        repeatable=False,
    )
    start = now - datetime.timedelta(days=1)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=1199),
    )
    before = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(before, "CS2 1200")
    assert progress.progress == 1199
    assert progress.awarded_count == 0
    assert before.rewards == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start + datetime.timedelta(minutes=1199),
        start + datetime.timedelta(minutes=1200),
    )
    after = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    progress = _promotion_by_title(after, "CS2 1200")
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 10000
    rewards = _rewards_by_number(after.rewards, promotion.id)
    assert rewards.keys() == {1}
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_shared_limit_100_new_rewards_per_evaluation_and_catch_up():
    """
    Проверяет общий лимит 100 новых наград за одну оценку на несколько акций
    и добор остатка последующими чтениями без дублей: 150+150 наград выдаются
    за 100, 200 и 300 суммарно на трёх чтениях.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task85LimitFox")
    period_start = now - datetime.timedelta(hours=6)
    period_end = now + datetime.timedelta(hours=3)
    env.clock.current = now - datetime.timedelta(minutes=2)
    first = await _create_promotion(
        env.service,
        now,
        title="Limit A",
        starts_at=period_start,
        ends_at=period_end,
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    env.clock.current = now - datetime.timedelta(minutes=1)
    second = await _create_promotion(
        env.service,
        now,
        title="Limit B",
        starts_at=period_start,
        ends_at=period_end,
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    env.clock.current = now
    start = now - datetime.timedelta(hours=4)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=150),
    )

    expected_by_read = [
        (100, 0, 10000),
        (150, 50, 20000),
        (150, 150, 30000),
        (150, 150, 30000),
    ]
    for second_count, first_count, wallet_total in expected_by_read:
        card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
        assert [item.promotion.id for item in card.promotions] == [
            second.id,
            first.id,
        ]
        by_id = {item.promotion.id: item for item in card.promotions}
        assert by_id[second.id].awarded_count == second_count
        assert by_id[first.id].awarded_count == first_count
        assert all(item.progress == 0 for item in card.promotions)
        assert by_id[second.id].rewarded_cents == second_count * 100
        assert by_id[first.id].rewarded_cents == first_count * 100
        assert len(card.rewards) == second_count + first_count
        assert (await env.clients.get_bonus_wallet(client.id)).total_cents == wallet_total

    operations = await env.clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 300
    assert len({operation.command.idempotency_key for operation in operations}) == 300
    final = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    for promotion in (first, second):
        assert _rewards_by_number(final.rewards, promotion.id).keys() == set(range(1, 151))


async def test_stop_between_promotion_snapshot_and_issue_skips_reward_atomically():
    """
    Проверяет гонку «остановка до выдачи»: чтение получило снимок активной
    акции, затем акция остановлена до выдачи награды; после возобновления нет
    награды, бонусной операции и изменения кошелька.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now, repository_factory=PausablePromotionSnapshotRepository)
    repository = env.repository
    assert isinstance(repository, PausablePromotionSnapshotRepository)
    client = await env.clients.create("Task85StopRaceFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Stop race",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=10000,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=60),
    )
    repository.pause_next_list = True
    read_task = asyncio.create_task(env.service.get_client_loyalty(client.id, PRINCIPAL))
    await repository.entered.wait()
    await _update_promotion(env.service, promotion, active=False)
    repository.release.set()
    card = await read_task
    assert card.rewards == []
    assert await repository.list_rewards(client.id) == []
    assert await env.clients.list_bonus_operations(client.id) == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    after_stop = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert after_stop.promotions == []
    assert after_stop.rewards == []
    assert await env.clients.list_bonus_operations(client.id) == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0


async def test_atomic_reward_failure_leaves_no_operation_reward_or_wallet_change():
    """
    Проверяет сбой атомарной выдачи: при ошибке не остаётся бонусной операции,
    строки награды и изменения кошелька; следующая выдача проходит один раз.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now, repository_factory=FailingIssueRepository)
    repository = env.repository
    assert isinstance(repository, FailingIssueRepository)
    client = await env.clients.create("Task85AtomicFailFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Atomic",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=10000,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=60),
    )
    repository.fail_next_issue = True
    with pytest.raises(RuntimeError):
        await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert await env.clients.list_bonus_operations(client.id) == []
    assert await repository.list_rewards(client.id) == []
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    rewards = _rewards_by_number(card.rewards, promotion.id)
    assert rewards.keys() == {1}
    assert rewards[1].promotion_title == "Atomic"
    assert rewards[1].reward_cents == 10000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000
    assert len(await env.clients.list_bonus_operations(client.id)) == 1


async def test_reward_title_snapshot_and_orphan_recovery_uses_current_title():
    """
    Проверяет, что успешная выдача сохраняет название акции на момент выдачи
    после переименования, а восстановление сиротской бонусной операции без
    строки награды использует текущее название акции.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    success = await env.clients.create("Task85SnapshotSuccessFox")
    orphan = await env.clients.create("Task85SnapshotOrphanFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Original",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
    )
    start = now - datetime.timedelta(minutes=30)
    for client in (success, orphan):
        await _seed_interval(
            env.intervals,
            client.id,
            uuid.uuid4(),
            "cs2",
            start,
            start + datetime.timedelta(minutes=60),
        )
    operation = await env.clients.apply_bonus_operation(
        BonusCommand(
            orphan.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            loyalty_reward_reason(promotion.id, 1),
            loyalty_reward_key(orphan.id, promotion.id, 1),
        )
    )

    first = await env.service.get_client_loyalty(success.id, PRINCIPAL)
    assert len(first.rewards) == 1
    assert first.rewards[0].promotion_title == "Original"
    assert first.rewards[0].reward_cents == 100

    await _update_promotion(env.service, promotion, title="Renamed")
    after_rename = await env.service.get_client_loyalty(success.id, PRINCIPAL)
    assert len(after_rename.rewards) == 1
    assert after_rename.rewards[0].promotion_title == "Original"
    assert after_rename.rewards[0].reward_cents == 100
    assert after_rename.promotions[0].awarded_count == 1
    assert (await env.clients.get_bonus_wallet(success.id)).total_cents == 100

    recovered = await env.service.get_client_loyalty(orphan.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    reward = recovered.rewards[0]
    assert reward.promotion_title == "Renamed"
    assert reward.reward_cents == 100
    assert reward.achievement_number == 1
    assert reward.bonus_operation_id == operation.id
    assert recovered.promotions[0].awarded_count == 1
    assert recovered.promotions[0].rewarded_cents == 100
    operations = await env.clients.list_bonus_operations(orphan.id)
    assert len(operations) == 1
    assert operations[0].id == operation.id
    assert (await env.clients.get_bonus_wallet(orphan.id)).total_cents == 100


async def test_zero_duration_completed_session_at_start_gives_visit_but_not_time():
    """
    Проверяет нижнюю границу срока: нулевая завершённая сессия
    started_at == ended_at == starts_at даёт визит и награду, а сессия,
    начавшаяся до срока и закончившаяся ровно в starts_at, не даёт ни визита,
    ни времени.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    period_start = now
    period_end = now + datetime.timedelta(hours=1)
    env = await _env(now)
    client = await env.clients.create("Task85ZeroVisitFox")
    await _create_promotion(
        env.service,
        now,
        title="Visit",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
        reward_cents=10000,
    )
    await _create_promotion(
        env.service,
        now,
        title="Time",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=1,
        reward_cents=5000,
    )
    await env.sessions.save(
        _completed_session(
            client.id,
            period_start - datetime.timedelta(hours=1),
            period_start,
        )
    )
    await env.sessions.save(_completed_session(client.id, period_start, period_start))

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    visit = _promotion_by_title(card, "Visit")
    total = _promotion_by_title(card, "Time")
    assert visit.progress == 1
    assert visit.awarded_count == 1
    assert visit.rewarded_cents == 10000
    assert total.progress == 0
    assert total.awarded_count == 0
    assert total.rewarded_cents == 0
    assert len(card.rewards) == 1
    assert card.rewards[0].promotion_title == "Visit"
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000
