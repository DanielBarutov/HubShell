import datetime
import uuid
from types import SimpleNamespace

import pytest

from gameclub_backend.modules.clients.application.portal import ClientPortalService
from gameclub_backend.modules.clients.loyalty import PromotionCondition
from test_loyalty_task85 import (
    PRINCIPAL,
    CompletedSessionHistory,
    EmptyPortalCharges,
    EmptyPortalSales,
    EmptyPortalSessions,
    EmptyPortalTariffs,
    _active_session,
    _completed_session,
    _create_promotion,
    _env,
    _portal,
    _rewards_by_number,
    _seed_interval,
)

pytestmark = pytest.mark.unit


class _CompletingSessionHistory(CompletedSessionHistory):
    """Stops the active session after the first snapshot, like a concurrent COMPLETED."""

    def __init__(self, repository, active, stopped_at):
        super().__init__(repository)
        self._active = active
        self._stopped_at = stopped_at
        self.reads = 0

    async def read_client_sessions(self, client_id, start_at, end_at):
        sessions = await super().read_client_sessions(client_id, start_at, end_at)
        self.reads += 1
        if self.reads == 1:
            await self._repository.save(self._active.stop(self._stopped_at))
        return sessions


class _NoEntitlements:
    async def list_for_client(self, client_id):
        return []


class _MainHallWorkstations:
    async def get_by_device_id(self, device_id):
        return SimpleNamespace(group_id="main")


class _NoPerMinuteTariffs(EmptyPortalTariffs):
    async def find_per_minute_tariff(self, group_id, moment):
        return None


def _card_progress(card, promotion):
    return next(item for item in card.promotions if item.promotion.id == promotion.id)


def _portal_task(snapshot, promotion):
    return next(item for item in snapshot.tasks if item.id == str(promotion.id))


def _assert_card_and_portal_live_progress(
    card,
    snapshot,
    promotion,
    *,
    progress: int,
    awarded_count: int,
    rewarded_cents: int,
) -> None:
    card_progress = _card_progress(card, promotion)
    task = _portal_task(snapshot, promotion)
    assert card_progress.progress == progress
    assert card_progress.awarded_count == awarded_count
    assert card_progress.rewarded_cents == rewarded_cents
    assert task.progress_value == progress
    assert task.award_count == awarded_count
    assert task.awarded_bonus_cents == rewarded_cents


async def test_session_completed_between_reads_keeps_progress_and_issues_on_next_read():
    """
    Проверяет гонку перехода ACTIVE→COMPLETED: сессия читается одним снимком,
    поэтому завершение активной 25-минутной сессии сразу после чтения не теряет её
    вклад в total_time, visits и streak (порог 20 минут не показывает 0/20), а
    награда и прогресс выдаются по завершённой сессии на следующем чтении.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    cases = (
        (PromotionCondition.TOTAL_TIME, "Total race", 20),
        (PromotionCondition.VISITS, "Visits race", 1),
        (PromotionCondition.STREAK, "Streak race", 1),
    )
    for condition, title, threshold in cases:
        env = await _env(now)
        portal = _portal(env)
        client = await env.clients.create(f"TesterRace{title.replace(' ', '')}Fox")
        promotion = await _create_promotion(
            env.service,
            now,
            title=title,
            condition=condition,
            game_key=None,
            threshold=threshold,
            reward_cents=1000,
        )
        active = _active_session(client.id, now - datetime.timedelta(minutes=25))
        await env.sessions.save(active)
        history = _CompletingSessionHistory(env.sessions, active, now)
        env.service._sessions = history

        live = await env.service.get_client_loyalty(client.id, PRINCIPAL)
        assert history.reads == 1
        live_progress = _card_progress(live, promotion)
        assert live_progress.progress == threshold
        assert live_progress.awarded_count == 0
        assert live_progress.rewarded_cents == 0
        assert live.rewards == []
        assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

        completed = await env.service.get_client_loyalty(client.id, PRINCIPAL)
        completed_progress = _card_progress(completed, promotion)
        assert completed_progress.progress == threshold
        assert completed_progress.awarded_count == 1
        assert completed_progress.rewarded_cents == 1000
        assert _rewards_by_number(completed.rewards, promotion.id).keys() == {1}

        snapshot = await portal.snapshot(client.id)
        task = _portal_task(snapshot, promotion)
        assert task.progress_value == threshold
        assert task.award_count == 1
        assert task.awarded_bonus_cents == 1000
        assert snapshot.bonus_wallet.total_cents == 1000


async def test_portal_read_at_session_completion_transition_keeps_live_progress():
    """
    Проверяет переход ACTIVE→COMPLETED во время первого чтения портала: снимок
    сессий для total_time, visits и streak не теряет активную сессию, портал
    показывает live-прогресс без награды, а награда появляется после завершения
    на следующем чтении карточки и портала.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    cases = (
        (PromotionCondition.TOTAL_TIME, "Portal total race", 20),
        (PromotionCondition.VISITS, "Portal visits race", 1),
        (PromotionCondition.STREAK, "Portal streak race", 1),
    )
    for condition, title, threshold in cases:
        env = await _env(now)
        portal = _portal(env)
        client = await env.clients.create(f"TesterPortalRace{title.replace(' ', '')}Fox")
        promotion = await _create_promotion(
            env.service,
            now,
            title=title,
            condition=condition,
            game_key=None,
            threshold=threshold,
            reward_cents=1000,
        )
        active = _active_session(client.id, now - datetime.timedelta(minutes=25))
        await env.sessions.save(active)
        history = _CompletingSessionHistory(env.sessions, active, now)
        env.service._sessions = history

        live_snapshot = await portal.snapshot(client.id)
        assert history.reads == 1
        live_task = _portal_task(live_snapshot, promotion)
        assert live_task.progress_value == threshold
        assert live_task.award_count == 0
        assert live_task.awarded_bonus_cents == 0
        assert live_snapshot.bonus_wallet.total_cents == 0
        assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

        completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
        completed_progress = _card_progress(completed_card, promotion)
        assert completed_progress.progress == threshold
        assert completed_progress.awarded_count == 1
        assert completed_progress.rewarded_cents == 1000
        assert _rewards_by_number(completed_card.rewards, promotion.id).keys() == {1}
        assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 1000

        completed_snapshot = await portal.snapshot(client.id)
        completed_task = _portal_task(completed_snapshot, promotion)
        assert completed_task.progress_value == threshold
        assert completed_task.award_count == 1
        assert completed_task.awarded_bonus_cents == 1000
        assert completed_snapshot.bonus_wallet.total_cents == 1000


async def test_active_game_time_is_live_in_card_games_and_portal_without_reward():
    """
    Проверяет, что подтверждённые интервалы активной сессии сразу дают live-прогресс
    по игре и в games карточки, совпадают в карточке и заданиях портала, но награда
    и кошелёк не меняются до перевода сессии в COMPLETED; повторное чтение идемпотентно.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterActiveGameFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Active game live",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=30,
        reward_cents=10000,
    )
    session_id = uuid.uuid4()
    active = _active_session(client.id, now - datetime.timedelta(minutes=50), session_id)
    await env.sessions.save(active)
    await _seed_interval(
        env.intervals,
        client.id,
        session_id,
        "cs2",
        now - datetime.timedelta(minutes=50),
        now - datetime.timedelta(minutes=20),
    )
    await _seed_interval(
        env.intervals,
        client.id,
        session_id,
        "dota2",
        now - datetime.timedelta(minutes=15),
        now - datetime.timedelta(minutes=5),
    )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        promotion,
        progress=30,
        awarded_count=0,
        rewarded_cents=0,
    )
    assert [(game.game_key, game.minutes) for game in card.games] == [
        ("cs2", 30),
        ("dota2", 10),
    ]
    assert card.rewards == []
    assert snapshot.bonus_wallet.total_cents == 0
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    completed_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        promotion,
        progress=30,
        awarded_count=1,
        rewarded_cents=10000,
    )
    assert _rewards_by_number(completed_card.rewards, promotion.id).keys() == {1}
    assert completed_snapshot.bonus_wallet.total_cents == 10000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000

    repeated_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    repeated_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        repeated_card,
        repeated_snapshot,
        promotion,
        progress=30,
        awarded_count=1,
        rewarded_cents=10000,
    )
    assert _rewards_by_number(repeated_card.rewards, promotion.id).keys() == {1}
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_active_session_before_period_counts_time_only_not_visit_or_streak():
    """
    Проверяет активную сессию, начавшуюся до starts_at: её часть внутри срока входит
    в total_time и обрезается началом срока (даже та же локальная дата не даёт визит),
    visits и streak остаются нулевыми, награды выдаются только после COMPLETED.
    """
    now = datetime.datetime(2026, 12, 23, 0, 20, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterBeforeStartFox")
    starts_at = datetime.datetime(2026, 12, 23, 0, tzinfo=datetime.UTC)
    ends_at = datetime.datetime(2026, 12, 23, 2, tzinfo=datetime.UTC)
    total_clipped = await _create_promotion(
        env.service,
        now,
        title="Total clipped",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=90,
        reward_cents=1000,
    )
    total_reached = await _create_promotion(
        env.service,
        now,
        title="Total reached",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=20,
        reward_cents=1000,
    )
    visits = await _create_promotion(
        env.service,
        now,
        title="Visits",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
        reward_cents=1000,
    )
    streak = await _create_promotion(
        env.service,
        now,
        title="Streak",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=1,
        reward_cents=1000,
        repeatable=True,
    )
    active = _active_session(
        client.id,
        datetime.datetime(2026, 12, 22, 22, 30, tzinfo=datetime.UTC),
    )
    await env.sessions.save(active)

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        total_clipped,
        progress=20,
        awarded_count=0,
        rewarded_cents=0,
    )
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        total_reached,
        progress=20,
        awarded_count=0,
        rewarded_cents=0,
    )
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        visits,
        progress=0,
        awarded_count=0,
        rewarded_cents=0,
    )
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        streak,
        progress=0,
        awarded_count=0,
        rewarded_cents=0,
    )
    assert card.rewards == []
    assert snapshot.bonus_wallet.total_cents == 0
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    completed_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        total_clipped,
        progress=20,
        awarded_count=0,
        rewarded_cents=0,
    )
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        total_reached,
        progress=20,
        awarded_count=1,
        rewarded_cents=1000,
    )
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        visits,
        progress=0,
        awarded_count=0,
        rewarded_cents=0,
    )
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        streak,
        progress=0,
        awarded_count=0,
        rewarded_cents=0,
    )
    assert len(completed_card.rewards) == 1
    assert completed_snapshot.bonus_wallet.total_cents == 1000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 1000


async def test_active_session_crossing_period_end_clips_time_and_portal_hides_ended():
    """
    Проверяет активную сессию, которая продолжается после ends_at: total_time в
    карточке обрезается концом срока, портал скрывает завершившуюся акцию, а награда
    выдаётся только после COMPLETED активной сессии.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterAfterEndFox")
    starts_at = datetime.datetime(2026, 12, 22, 10, tzinfo=datetime.UTC)
    ends_at = datetime.datetime(2026, 12, 22, 11, tzinfo=datetime.UTC)
    clipped = await _create_promotion(
        env.service,
        now,
        title="Ended clipped",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=60,
        reward_cents=500,
    )
    reached = await _create_promotion(
        env.service,
        now,
        title="Ended reached",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=20,
        reward_cents=500,
    )
    active = _active_session(
        client.id,
        datetime.datetime(2026, 12, 22, 10, 20, tzinfo=datetime.UTC),
    )
    await env.sessions.save(active)

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot = await portal.snapshot(client.id)
    assert _card_progress(card, clipped).progress == 40
    assert _card_progress(card, reached).progress == 20
    assert all(item.awarded_count == 0 for item in card.promotions)
    assert card.rewards == []
    assert snapshot.tasks == ()
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _card_progress(completed_card, clipped).progress == 40
    assert _card_progress(completed_card, clipped).awarded_count == 0
    assert _card_progress(completed_card, reached).progress == 20
    assert _card_progress(completed_card, reached).awarded_count == 1
    assert _card_progress(completed_card, reached).rewarded_cents == 500
    assert _rewards_by_number(completed_card.rewards, reached.id).keys() == {1}
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 500


async def test_active_session_moscow_date_drives_visits_and_streak_then_rewards_after_completed():
    """
    Проверяет, что дата старта активной сессии в Europe/Moscow входит в live-прогресс
    visits и streak (включая порог pending по streak), награды не выдаются до
    COMPLETED, а карточка и задания портала совпадают до и после завершения.
    """
    now = datetime.datetime(2026, 12, 23, 6, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterMoscowActiveFox")
    starts_at = datetime.datetime(2026, 12, 22, tzinfo=datetime.UTC)
    ends_at = datetime.datetime(2026, 12, 25, tzinfo=datetime.UTC)
    visits = await _create_promotion(
        env.service,
        now,
        title="Visits active date",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=2,
        reward_cents=1000,
    )
    streak = await _create_promotion(
        env.service,
        now,
        title="Streak active date",
        starts_at=starts_at,
        ends_at=ends_at,
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=2,
        reward_cents=2000,
        repeatable=True,
    )
    completed_start = datetime.datetime(2026, 12, 22, 10, tzinfo=datetime.UTC)
    await env.sessions.save(
        _completed_session(
            client.id,
            completed_start,
            completed_start + datetime.timedelta(minutes=30),
        )
    )
    active = _active_session(
        client.id,
        datetime.datetime(2026, 12, 22, 22, 30, tzinfo=datetime.UTC),
    )
    await env.sessions.save(active)

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        visits,
        progress=2,
        awarded_count=0,
        rewarded_cents=0,
    )
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        streak,
        progress=2,
        awarded_count=0,
        rewarded_cents=0,
    )
    assert card.rewards == []
    assert snapshot.bonus_wallet.total_cents == 0
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    completed_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        visits,
        progress=2,
        awarded_count=1,
        rewarded_cents=1000,
    )
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        streak,
        progress=0,
        awarded_count=1,
        rewarded_cents=2000,
    )
    assert len(completed_card.rewards) == 2
    assert completed_snapshot.bonus_wallet.total_cents == 3000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 3000


async def test_repeatable_total_time_pending_shows_threshold_then_nonzero_remainder():
    """
    Проверяет повторяемое total_time: первая награда выдаётся по завершённым минутам,
    активная сессия пересекает следующий порог, но до COMPLETED показывается порог,
    а после COMPLETED и второй выдачи — ненулевой остаток.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterTotalRepeatFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Total repeat",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=30,
        reward_cents=1000,
        repeatable=True,
    )
    await env.sessions.save(
        _completed_session(
            client.id,
            now - datetime.timedelta(minutes=90),
            now - datetime.timedelta(minutes=50),
        )
    )
    active = _active_session(client.id, now - datetime.timedelta(minutes=25))
    await env.sessions.save(active)

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        promotion,
        progress=30,
        awarded_count=1,
        rewarded_cents=1000,
    )
    assert _rewards_by_number(card.rewards, promotion.id).keys() == {1}
    assert snapshot.bonus_wallet.total_cents == 1000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 1000

    await env.sessions.save(active.stop(now))
    completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    completed_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        promotion,
        progress=5,
        awarded_count=2,
        rewarded_cents=2000,
    )
    assert _rewards_by_number(completed_card.rewards, promotion.id).keys() == {1, 2}
    assert completed_snapshot.bonus_wallet.total_cents == 2000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 2000

    repeated = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed_card,
        repeated,
        promotion,
        progress=5,
        awarded_count=2,
        rewarded_cents=2000,
    )
    assert repeated.bonus_wallet.total_cents == 2000


async def test_repeatable_spend_at_active_start_boundary_is_pending_then_remainder():
    """
    Проверяет повторяемый spend: списание ровно в момент старта активной сессии
    входит в live-прогресс, но не в расчёт выдачи до COMPLETED; пока следующий порог
    не выдан, показывается порог, а после COMPLETED и выдачи — остаток; карточка и
    портал совпадают.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterSpendBoundaryFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Spend repeat",
        starts_at=now - datetime.timedelta(hours=3),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=500,
        reward_cents=1000,
        repeatable=True,
    )
    env.clock.current = now - datetime.timedelta(hours=2)
    await env.clients.top_up(client.id, 10000, 0, "Opening", "operator", "tester-spend-top-up")
    env.clock.current = now - datetime.timedelta(hours=1)
    await env.clients.debit(client.id, 600, "Before session", "operator", "tester-spend-before")
    session_started = now - datetime.timedelta(minutes=30)
    active = _active_session(client.id, session_started)
    await env.sessions.save(active)
    env.clock.current = session_started
    await env.clients.debit(client.id, 450, "At active start", "operator", "tester-spend-at-start")
    env.clock.current = now

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        promotion,
        progress=500,
        awarded_count=1,
        rewarded_cents=1000,
    )
    assert _rewards_by_number(card.rewards, promotion.id).keys() == {1}
    assert snapshot.bonus_wallet.total_cents == 1000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 1000

    await env.sessions.save(active.stop(now))
    completed_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    completed_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed_card,
        completed_snapshot,
        promotion,
        progress=50,
        awarded_count=2,
        rewarded_cents=2000,
    )
    assert _rewards_by_number(completed_card.rewards, promotion.id).keys() == {1, 2}
    assert completed_snapshot.bonus_wallet.total_cents == 2000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 2000


async def test_repeatable_streak_shows_live_remainder_and_pending_threshold():
    """
    Проверяет повторяемую серию: дата старта активной сессии сначала даёт видимый
    остаток без награды, затем при пересечении следующего порога показывается порог
    и награда не выдаётся до COMPLETED; после COMPLETED выдаётся вторая награда.
    """
    base_now = datetime.datetime(2026, 12, 3, 12, tzinfo=datetime.UTC)
    env = await _env(base_now)
    portal = _portal(env)
    client = await env.clients.create("TesterStreakLiveFox")
    promotion = await _create_promotion(
        env.service,
        base_now,
        title="Streak live",
        starts_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC),
        ends_at=datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=3,
        reward_cents=1000,
        repeatable=True,
    )
    for day in (1, 2, 3):
        started_at = datetime.datetime(2026, 12, day, 10, tzinfo=datetime.UTC)
        await env.sessions.save(
            _completed_session(client.id, started_at, started_at + datetime.timedelta(minutes=30))
        )
    env.clock.current = base_now
    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert _card_progress(first, promotion).progress == 0
    assert _card_progress(first, promotion).awarded_count == 1
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 1000

    dec4_start = datetime.datetime(2026, 12, 4, 10, tzinfo=datetime.UTC)
    active4 = _active_session(client.id, dec4_start)
    await env.sessions.save(active4)
    env.clock.current = dec4_start + datetime.timedelta(minutes=30)
    card4 = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot4 = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card4,
        snapshot4,
        promotion,
        progress=1,
        awarded_count=1,
        rewarded_cents=1000,
    )
    assert _rewards_by_number(card4.rewards, promotion.id).keys() == {1}
    assert snapshot4.bonus_wallet.total_cents == 1000
    await env.sessions.save(active4.stop(dec4_start + datetime.timedelta(hours=1)))

    dec5_start = datetime.datetime(2026, 12, 5, 10, tzinfo=datetime.UTC)
    active5 = _active_session(client.id, dec5_start)
    await env.sessions.save(active5)
    env.clock.current = dec5_start + datetime.timedelta(minutes=30)
    card5 = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot5 = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card5,
        snapshot5,
        promotion,
        progress=2,
        awarded_count=1,
        rewarded_cents=1000,
    )
    assert snapshot5.bonus_wallet.total_cents == 1000
    await env.sessions.save(active5.stop(dec5_start + datetime.timedelta(hours=1)))

    dec6_start = datetime.datetime(2026, 12, 6, 10, tzinfo=datetime.UTC)
    active6 = _active_session(client.id, dec6_start)
    await env.sessions.save(active6)
    env.clock.current = dec6_start + datetime.timedelta(minutes=30)
    card6 = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    snapshot6 = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        card6,
        snapshot6,
        promotion,
        progress=3,
        awarded_count=1,
        rewarded_cents=1000,
    )
    assert _rewards_by_number(card6.rewards, promotion.id).keys() == {1}
    assert snapshot6.bonus_wallet.total_cents == 1000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 1000

    await env.sessions.save(active6.stop(dec6_start + datetime.timedelta(hours=1)))
    env.clock.current = dec6_start + datetime.timedelta(hours=2)
    completed = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    completed_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        completed,
        completed_snapshot,
        promotion,
        progress=0,
        awarded_count=2,
        rewarded_cents=2000,
    )
    assert _rewards_by_number(completed.rewards, promotion.id).keys() == {1, 2}
    assert completed_snapshot.bonus_wallet.total_cents == 2000
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 2000


async def test_active_session_repeatable_crossing_many_thresholds_waits_for_completed_and_limit():
    """
    Проверяет, что активная сессия, пересёкшая много порогов повторяемой акции, не
    начисляет награды до COMPLETED, а после завершения ленивая выдача соблюдает лимит
    100 новых наград за чтение, добирает остаток следующим чтением без дублей и
    отражается в карточке и портале.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    portal = _portal(env)
    client = await env.clients.create("TesterLimitLiveFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Limit live",
        starts_at=now - datetime.timedelta(hours=3),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    active = _active_session(client.id, now - datetime.timedelta(minutes=150))
    await env.sessions.save(active)

    during_card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    during_snapshot = await portal.snapshot(client.id)
    _assert_card_and_portal_live_progress(
        during_card,
        during_snapshot,
        promotion,
        progress=1,
        awarded_count=0,
        rewarded_cents=0,
    )
    assert during_card.rewards == []
    assert during_snapshot.bonus_wallet.total_cents == 0
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0

    await env.sessions.save(active.stop(now))
    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    first_progress = _card_progress(first, promotion)
    assert first_progress.progress == 0
    assert first_progress.awarded_count == 100
    assert first_progress.rewarded_cents == 10000
    assert len(first.rewards) == 100
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 10000

    second = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    second_progress = _card_progress(second, promotion)
    assert second_progress.progress == 0
    assert second_progress.awarded_count == 150
    assert second_progress.rewarded_cents == 15000
    assert len(second.rewards) == 150
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 15000

    final_snapshot = await portal.snapshot(client.id)
    task = _portal_task(final_snapshot, promotion)
    assert task.progress_value == 0
    assert task.award_count == 150
    assert task.awarded_bonus_cents == 15000
    assert final_snapshot.bonus_wallet.total_cents == 15000
    operations = await env.clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 150
    assert len({operation.command.idempotency_key for operation in operations}) == 150


async def test_v2_offline_snapshot_for_device_keeps_tasks_empty_with_active_live_progress():
    """
    Проверяет, что live-прогресс активной сессии виден в карточке и обычном снимке
    портала, но офлайн-снимок V2 для ПК остаётся без заданий лояльности и не выдаёт
    награду до завершения сессии.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("TesterOfflineLiveFox")
    promotion = await _create_promotion(
        env.service,
        now,
        title="Offline live",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=30,
        reward_cents=1000,
    )
    session_id = uuid.uuid4()
    active = _active_session(client.id, now - datetime.timedelta(minutes=50), session_id)
    await env.sessions.save(active)
    await _seed_interval(
        env.intervals,
        client.id,
        session_id,
        "cs2",
        now - datetime.timedelta(minutes=50),
        now - datetime.timedelta(minutes=20),
    )
    portal = ClientPortalService(
        clients=env.clients,
        sessions=EmptyPortalSessions(),
        charges=EmptyPortalCharges(),
        sales=EmptyPortalSales(),
        tariffs=_NoPerMinuteTariffs(),
        entitlements=_NoEntitlements(),
        workstations=_MainHallWorkstations(),
        tasks=env.service,
        clock=env.clock,
    )

    offline = await portal.v2_offline_snapshot_for_device(client.id, "portal-device")
    assert offline.tasks == ()
    snapshot = await portal.snapshot(client.id)
    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    _assert_card_and_portal_live_progress(
        card,
        snapshot,
        promotion,
        progress=30,
        awarded_count=0,
        rewarded_cents=0,
    )
    assert snapshot.bonus_wallet.total_cents == 0
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 0
