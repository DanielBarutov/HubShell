import datetime
import uuid
from types import SimpleNamespace

import pytest

from gameclub_backend.bootstrap import LoyaltyGameIntervalsAdapter
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.clients.application.loyalty import (
    MAX_REWARDS_PER_EVALUATION,
    LoyaltyService,
)
from gameclub_backend.modules.clients.application.portal import ClientPortalService
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.loyalty_memory import (
    InMemoryLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.clients.loyalty import PromotionCondition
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


class EmptySessions:
    async def list_for_client(self, client_id, limit):
        return []

    async def list(self, workstation_id=None, active_only=False):
        return []

    async def read_completed_sessions(self, client_id, start_at, end_at):
        return []

    async def read_active_sessions(self, client_id, start_at, end_at):
        return []


class EmptyCharges:
    async def list_charges_for_client(self, client_id, limit):
        return []


class EmptySales:
    async def list_sales(self, start_at=None, end_at=None, client_id=None, limit=100):
        return []


class EmptyTariffs:
    async def list_tariffs(self):
        return []


class NoEntitlements:
    async def list_for_client(self, client_id):
        return []


class MainHallWorkstations:
    async def get_by_device_id(self, device_id):
        return SimpleNamespace(group_id="main")


class NoPerMinuteTariffs(EmptyTariffs):
    async def find_per_minute_tariff(self, group_id, moment):
        return None


def _setup(now: datetime.datetime):
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    intervals = LoyaltyGameIntervalsAdapter(
        InMemoryGameLaunchIntervalRepository(InMemorySessionRepository())
    )
    loyalty = LoyaltyService(
        InMemoryLoyaltyRepository(client_repository),
        clients,
        client_repository,
        sessions=EmptySessions(),
        intervals=intervals,
        clock=clock,
    )
    portal = ClientPortalService(
        clients=clients,
        sessions=EmptySessions(),
        charges=EmptyCharges(),
        sales=EmptySales(),
        tariffs=EmptyTariffs(),
        tasks=loyalty,
        clock=clock,
    )
    return loyalty, portal, clients, intervals, clock


async def _create_promotion(loyalty, **overrides):
    values = {
        "title": "Promotion",
        "starts_at": datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.UTC),
        "ends_at": datetime.datetime(2026, 12, 24, 12, tzinfo=datetime.UTC),
        "condition": PromotionCondition.GAME_TIME,
        "game_key": "cs2",
        "threshold": 60,
        "reward_cents": 10000,
        "repeatable": False,
        "active": True,
    }
    values.update(overrides)
    return await loyalty.create_promotion(PRINCIPAL, **values)


async def _seed_interval(
    intervals: LoyaltyGameIntervalsAdapter,
    client_id: uuid.UUID,
    session_id: uuid.UUID,
    game_key: str,
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
) -> None:
    sessions = getattr(intervals.repository, "_sessions", None)
    if sessions is not None and await sessions.get(session_id) is None:
        await sessions.save(
            Session(
                id=session_id,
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
        )
    await intervals.repository.save(
        None,
        GameLaunchInterval(
            event_id=uuid.uuid4(),
            operation_id=uuid.uuid4(),
            session_id=session_id,
            client_id=client_id,
            device_id="loyalty-portal-device",
            game_key=game_key,
            started_at=started_at,
            ended_at=ended_at,
            occurred_at=ended_at,
            confirmed_at=ended_at,
        ),
    )


async def test_portal_tasks_filter_order_and_condition_templates():
    """Проверяет фильтр active+current, порядок новых сверху и шаблоны условий."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    loyalty, portal, clients, _, clock = _setup(now)
    client = await clients.create("PortalTasksFox")

    clock.current = now - datetime.timedelta(minutes=7)
    inactive = await _create_promotion(loyalty, title="Inactive", active=False, threshold=60)
    clock.current = now - datetime.timedelta(minutes=6)
    future = await _create_promotion(
        loyalty,
        title="Future",
        starts_at=now + datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=2),
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
    )
    clock.current = now - datetime.timedelta(minutes=5)
    ended = await _create_promotion(
        loyalty,
        title="Ended",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now - datetime.timedelta(hours=1),
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
    )

    clock.current = now - datetime.timedelta(minutes=4)
    game_time = await _create_promotion(
        loyalty, title="CS2 часы", condition=PromotionCondition.GAME_TIME, game_key="cs2"
    )
    clock.current = now - datetime.timedelta(minutes=3)
    total_time = await _create_promotion(
        loyalty,
        title="Общее время",
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=120,
    )
    clock.current = now - datetime.timedelta(minutes=2)
    visits = await _create_promotion(
        loyalty,
        title="Визиты",
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=5,
    )
    clock.current = now - datetime.timedelta(minutes=1)
    streak = await _create_promotion(
        loyalty,
        title="Серия",
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=3,
    )
    clock.current = now
    spend = await _create_promotion(
        loyalty,
        title="Расходы",
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=100000,
    )

    snapshot = await portal.snapshot(client.id)
    task_ids = [task.id for task in snapshot.tasks]
    assert task_ids == [
        str(spend.id),
        str(streak.id),
        str(visits.id),
        str(total_time.id),
        str(game_time.id),
    ]
    for hidden in (inactive, future, ended):
        assert str(hidden.id) not in task_ids

    tasks = {task.id: task for task in snapshot.tasks}
    assert tasks[str(game_time.id)].condition_summary == "Время в игре CS2: 60 мин"
    assert tasks[str(game_time.id)].progress_unit == "minutes"
    assert tasks[str(total_time.id)].condition_summary == "Общее игровое время: 120 мин"
    assert tasks[str(total_time.id)].progress_unit == "minutes"
    assert tasks[str(visits.id)].condition_summary == "Визиты: 5"
    assert tasks[str(visits.id)].progress_unit == "visits"
    assert tasks[str(streak.id)].condition_summary == "Серия дней подряд: 3"
    assert tasks[str(streak.id)].progress_unit == "days"
    spend_task = tasks[str(spend.id)]
    assert spend_task.title == "Расходы"
    assert spend_task.condition_summary == "Расходы: 1000,00 ₽"
    assert spend_task.progress_unit == "cents"
    assert spend_task.progress_value == 0
    assert spend_task.threshold_value == 100000
    assert spend_task.repeatable is False
    assert spend_task.deadline_at == spend.ends_at.isoformat()
    assert spend_task.reward_bonus_cents == 10000
    assert spend_task.awarded_bonus_cents == 0
    assert spend_task.award_count == 0


async def test_portal_tasks_progress_remainder_cap_and_lazy_reward_visibility():
    """Проверяет остаток repeatable, кап разовой и видимость ленивой выдачи в snapshot."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    loyalty, portal, clients, intervals, clock = _setup(now)
    client = await clients.create("PortalTasksProgressFox")
    period_start = now - datetime.timedelta(days=3)
    period_end = now + datetime.timedelta(days=1)

    clock.current = now - datetime.timedelta(minutes=2)
    repeatable = await _create_promotion(
        loyalty,
        title="CS2 repeatable",
        starts_at=period_start,
        ends_at=period_end,
        threshold=1200,
        reward_cents=10000,
        repeatable=True,
    )
    clock.current = now - datetime.timedelta(minutes=1)
    once = await _create_promotion(
        loyalty,
        title="Dota once",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.GAME_TIME,
        game_key="dota2",
        threshold=60,
        reward_cents=500,
        repeatable=False,
    )
    clock.current = now
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(days=2),
        now - datetime.timedelta(days=2) + datetime.timedelta(hours=45),
    )
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "dota2",
        now - datetime.timedelta(hours=3),
        now - datetime.timedelta(hours=1),
    )

    snapshot = await portal.snapshot(client.id)
    assert [task.id for task in snapshot.tasks] == [str(once.id), str(repeatable.id)]
    tasks = {task.id: task for task in snapshot.tasks}
    repeatable_task = tasks[str(repeatable.id)]
    assert repeatable_task.progress_unit == "minutes"
    assert repeatable_task.progress_value == 300
    assert repeatable_task.threshold_value == 1200
    assert repeatable_task.repeatable is True
    assert repeatable_task.awarded_bonus_cents == 20000
    assert repeatable_task.award_count == 2
    assert repeatable_task.deadline_at == repeatable.ends_at.isoformat()
    once_task = tasks[str(once.id)]
    assert once_task.progress_value == 60
    assert once_task.threshold_value == 60
    assert once_task.repeatable is False
    assert once_task.awarded_bonus_cents == 500
    assert once_task.award_count == 1
    assert snapshot.bonus_wallet.total_cents == 20500
    assert snapshot.client.balance_bonus == 205
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 20500

    repeated = await portal.snapshot(client.id)
    assert [task.id for task in repeated.tasks] == [str(once.id), str(repeatable.id)]
    assert {task.id: task for task in repeated.tasks}[str(repeatable.id)].award_count == 2
    assert repeated.bonus_wallet.total_cents == 20500
    assert repeated.client.balance_bonus == 205
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 20500


async def test_portal_snapshot_limits_rewards_per_read_and_continues_later():
    """
    Проверяет, что снимок портала выдаёт не более 100 наград лояльности за чтение,
    последующие чтения добирают остаток до 150 без дублей, а прогресс задания,
    суммы наград, кошелёк и баланс клиента отражают фактически выданное.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    loyalty, portal, clients, intervals, _ = _setup(now)
    client = await clients.create("PortalTasksLimitFox")
    promotion = await _create_promotion(
        loyalty,
        title="Limit",
        starts_at=now - datetime.timedelta(hours=6),
        ends_at=now + datetime.timedelta(hours=3),
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    start = now - datetime.timedelta(hours=4)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=150),
    )

    first = await portal.snapshot(client.id)
    first_task = {task.id: task for task in first.tasks}[str(promotion.id)]
    assert first_task.progress_value == 0
    assert first_task.threshold_value == 1
    assert first_task.award_count == MAX_REWARDS_PER_EVALUATION
    assert first_task.awarded_bonus_cents == 100 * MAX_REWARDS_PER_EVALUATION
    assert first.bonus_wallet.total_cents == 100 * MAX_REWARDS_PER_EVALUATION
    assert first.client.balance_bonus == MAX_REWARDS_PER_EVALUATION

    second = await portal.snapshot(client.id)
    second_task = {task.id: task for task in second.tasks}[str(promotion.id)]
    assert second_task.progress_value == 0
    assert second_task.award_count == 150
    assert second_task.awarded_bonus_cents == 15000
    assert second.bonus_wallet.total_cents == 15000
    assert second.client.balance_bonus == 150
    operations = await clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 150
    assert len({operation.command.idempotency_key for operation in operations}) == 150

    third = await portal.snapshot(client.id)
    third_task = {task.id: task for task in third.tasks}[str(promotion.id)]
    assert third_task.progress_value == 0
    assert third_task.award_count == 150
    assert third_task.awarded_bonus_cents == 15000
    assert third.bonus_wallet.total_cents == 15000
    assert third.client.balance_bonus == 150


async def test_portal_snapshot_shared_reward_limit_across_promotions():
    """
    Проверяет, что снимок портала соблюдает общий лимит 100 новых наград
    за чтение на несколько повторяемых акций: последующие чтения добирают
    остаток без дублей, а прогресс, счётчики и суммы отражают фактические выдачи.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    loyalty, portal, clients, intervals, clock = _setup(now)
    client = await clients.create("PortalTasksSharedLimitFox")
    period_start = now - datetime.timedelta(hours=6)
    period_end = now + datetime.timedelta(hours=3)
    clock.current = now - datetime.timedelta(minutes=2)
    first_promotion = await _create_promotion(
        loyalty,
        title="Limit A",
        starts_at=period_start,
        ends_at=period_end,
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    clock.current = now - datetime.timedelta(minutes=1)
    second_promotion = await _create_promotion(
        loyalty,
        title="Limit B",
        starts_at=period_start,
        ends_at=period_end,
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    clock.current = now
    start = now - datetime.timedelta(hours=4)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=150),
    )

    for expected_count in (100, 200, 300):
        snapshot = await portal.snapshot(client.id)
        assert {task.id for task in snapshot.tasks} == {
            str(first_promotion.id),
            str(second_promotion.id),
        }
        assert sum(task.award_count for task in snapshot.tasks) == expected_count
        assert sum(task.awarded_bonus_cents for task in snapshot.tasks) == expected_count * 100
        assert all(task.progress_value == 0 for task in snapshot.tasks)
        assert all(task.threshold_value == 1 for task in snapshot.tasks)
        assert all(task.awarded_bonus_cents == task.award_count * 100 for task in snapshot.tasks)
        assert snapshot.bonus_wallet.total_cents == expected_count * 100
        assert snapshot.client.balance_bonus == expected_count
        operations = await clients.list_bonus_operations_by_prefix(
            client.id, f"loyalty-reward:{client.id}:"
        )
        assert len(operations) == expected_count
        assert (
            len({operation.command.idempotency_key for operation in operations}) == expected_count
        )

    final = await portal.snapshot(client.id)
    tasks_by_id = {task.id: task for task in final.tasks}
    for promotion in (first_promotion, second_promotion):
        task = tasks_by_id[str(promotion.id)]
        assert task.progress_value == 0
        assert task.award_count == 150
        assert task.awarded_bonus_cents == 15000
    assert final.bonus_wallet.total_cents == 30000
    assert final.client.balance_bonus == 300


async def test_portal_tasks_empty_without_promotions():
    """Проверяет пустой список заданий при отсутствии акций."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    _, portal, clients, _, _ = _setup(now)
    client = await clients.create("PortalTasksEmptyFox")
    snapshot = await portal.snapshot(client.id)
    assert snapshot.tasks == ()


async def test_v2_offline_snapshot_for_device_has_no_loyalty_tasks():
    """
    Проверяет, что офлайн-снимок V2 для ПК не содержит заданий лояльности,
    даже когда активная акция даёт задание в обычном снимке портала.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    loyalty, _, clients, intervals, clock = _setup(now)
    portal = ClientPortalService(
        clients=clients,
        sessions=EmptySessions(),
        charges=EmptyCharges(),
        sales=EmptySales(),
        tariffs=NoPerMinuteTariffs(),
        entitlements=NoEntitlements(),
        workstations=MainHallWorkstations(),
        tasks=loyalty,
        clock=clock,
    )
    client = await clients.create("PortalTasksOfflineFox")
    promotion = await _create_promotion(loyalty, title="Current promotion")
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(minutes=30),
        now,
    )

    offline = await portal.v2_offline_snapshot_for_device(client.id, "portal-device")
    assert offline.tasks == ()

    snapshot = await portal.snapshot(client.id)
    assert [task.id for task in snapshot.tasks] == [str(promotion.id)]
