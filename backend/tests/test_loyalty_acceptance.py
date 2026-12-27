import asyncio
import datetime
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.bootstrap import LoyaltyGameIntervalsAdapter
from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.client_groups.application.service import ClientGroupService
from gameclub_backend.modules.client_groups.infrastructure.memory import (
    InMemoryClientGroupRepository,
)
from gameclub_backend.modules.clients.application.bonus import BonusCommand, BonusEarningCommand
from gameclub_backend.modules.clients.application.loyalty import (
    MAX_REWARDS_PER_EVALUATION,
    LoyaltyService,
)
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.bonus import (
    BonusOperationKind,
    BonusPolicy,
    BonusSource,
    BonusStorageLimitError,
)
from gameclub_backend.modules.clients.infrastructure.loyalty_memory import (
    InMemoryLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.loyalty_postgres import (
    PostgresLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.clients.infrastructure.postgres import PostgresClientRepository
from gameclub_backend.modules.clients.loyalty import (
    MAX_CENTS,
    MAX_REWARD_CENTS,
    ActiveSession,
    ClientSessions,
    CompletedSession,
    LoyaltyPromotion,
    LoyaltyReward,
    PromotionCondition,
)
from gameclub_backend.modules.sessions.domain import GameLaunchInterval, Session, SessionStatus
from gameclub_backend.modules.sessions.infrastructure.memory import (
    InMemoryGameLaunchIntervalRepository,
    InMemorySessionRepository,
)

pytestmark = pytest.mark.api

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


class EmptySessionHistory:
    async def read_client_sessions(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> ClientSessions:
        return ClientSessions(completed=[], active=[])


class FlakyRewardRepository(InMemoryLoyaltyRepository):
    def __init__(self, clients: InMemoryClientRepository) -> None:
        super().__init__(clients)
        self.fail_next_issue = False

    async def issue_reward_if_active(self, client_id, promotion_id, achievement_number, now):
        if self.fail_next_issue:
            self.fail_next_issue = False
            raise RuntimeError("reward issue failed")
        return await super().issue_reward_if_active(
            client_id, promotion_id, achievement_number, now
        )


class PausingRewardRepository(InMemoryLoyaltyRepository):
    def __init__(self, clients: InMemoryClientRepository) -> None:
        super().__init__(clients)
        self.pause_on_rewards_read = 0
        self.rewards_reads = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def list_rewards(self, client_id):
        result = await super().list_rewards(client_id)
        self.rewards_reads += 1
        if self.rewards_reads == self.pause_on_rewards_read:
            self.entered.set()
            await self.release.wait()
        return result


class CountingPromotionLookupRepository(InMemoryLoyaltyRepository):
    def __init__(self, clients: InMemoryClientRepository) -> None:
        super().__init__(clients)
        self.get_promotion_calls: list[uuid.UUID] = []

    async def get_promotion(self, promotion_id):
        self.get_promotion_calls.append(promotion_id)
        return await super().get_promotion(promotion_id)


class PausableGameIntervals(LoyaltyGameIntervalsAdapter):
    def __init__(self) -> None:
        super().__init__(InMemoryGameLaunchIntervalRepository(InMemorySessionRepository()))
        self.pause_next_read = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def read_game_intervals(self, client_id, start_at, end_at):
        if self.pause_next_read:
            self.pause_next_read = False
            self.entered.set()
            await self.release.wait()
        return await super().read_game_intervals(client_id, start_at, end_at)


def _intervals(sessions: InMemorySessionRepository | None = None) -> LoyaltyGameIntervalsAdapter:
    return LoyaltyGameIntervalsAdapter(
        InMemoryGameLaunchIntervalRepository(sessions or InMemorySessionRepository())
    )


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
            device_id="loyalty-test-device",
            game_key=game_key,
            started_at=started_at,
            ended_at=ended_at,
            occurred_at=ended_at,
            confirmed_at=ended_at,
        ),
    )


class ConflictingClientRepository(InMemoryClientRepository):
    def __init__(self, conflict_message: str) -> None:
        super().__init__()
        self._conflict_message = conflict_message

    async def apply_bonus_operation(self, command, now):
        del command, now
        raise ValueError(self._conflict_message)


class FlakyAudit:
    def __init__(self, inner: InMemoryAuditRepository) -> None:
        self.inner = inner
        self.fail_next = False
        self.pause_next = False
        self.fail_paused = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def record(self, event):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("audit write failed")
        if self.pause_next:
            self.pause_next = False
            self.entered.set()
            await self.release.wait()
            if self.fail_paused:
                self.fail_paused = False
                raise RuntimeError("audit write failed")
        return await self.inner.record(event)

    async def list_recent(self, limit: int = 100):
        return await self.inner.list_recent(limit)


def _promotion_body(now: datetime.datetime, **overrides):
    values = {
        "title": "CS2 challenge",
        "starts_at": (now - datetime.timedelta(days=1)).isoformat(),
        "ends_at": (now + datetime.timedelta(days=1)).isoformat(),
        "condition": "game_time",
        "game_key": "cs2",
        "threshold": 1200,
        "reward_cents": 10000,
        "repeatable": True,
        "active": True,
    }
    values.update(overrides)
    return values


def _operator_headers(subject_id: str, *permissions: str) -> dict[str, str]:
    settings = Settings(jwt_secret="test-secret-with-at-least-32-bytes-long")
    token, _ = JwtTokenService(settings).issue_access_token(
        Principal(
            subject_id=subject_id,
            subject_type=SubjectType.OPERATOR,
            roles=frozenset({"operator"}),
            permissions=frozenset(permissions),
        )
    )
    return {"Authorization": f"Bearer {token}"}


async def _memory_loyalty(now: datetime.datetime):
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    session_repository = InMemorySessionRepository()
    intervals = _intervals(session_repository)
    service = LoyaltyService(
        InMemoryLoyaltyRepository(client_repository),
        clients,
        client_repository,
        sessions=CompletedSessionHistory(session_repository),
        intervals=intervals,
        clock=clock,
    )
    return service, clients, session_repository, clock, intervals


async def _create_service_promotion(service: LoyaltyService, now: datetime.datetime, **overrides):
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


def _completed_session(
    client_id: uuid.UUID,
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
) -> Session:
    return Session(
        id=uuid.uuid4(),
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


def _active_session(client_id: uuid.UUID, started_at: datetime.datetime) -> Session:
    return Session(
        id=uuid.uuid4(),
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


async def test_cs2_repeatable_promotion_awards_two_rewards_without_double_issue(api_context):
    """
    Проверяет CS2-пример: 45 часов подтверждённых интервалов при пороге 20 часов
    дают две выдачи по 100 бонусов, остаток 5 часов и идемпотентность повторного чтения.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    clients = api.application.state.clients
    intervals = api.application.state.loyalty._intervals
    client = await clients.create("LoyaltyAcceptanceFox")

    starts_at = now - datetime.timedelta(days=3)
    ends_at = now + datetime.timedelta(days=1)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(
            now,
            starts_at=starts_at.isoformat(),
            ends_at=ends_at.isoformat(),
            threshold=1200,
            reward_cents=10000,
            repeatable=True,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201
    promotion_id = created.json()["id"]

    first_start = now - datetime.timedelta(days=2)
    first_session = uuid.uuid4()
    await _seed_interval(
        intervals,
        client.id,
        first_session,
        "cs2",
        first_start,
        first_start + datetime.timedelta(hours=25),
    )
    await _seed_interval(
        intervals,
        client.id,
        first_session,
        "cs2",
        first_start,
        first_start + datetime.timedelta(hours=25),
    )
    second_start = first_start + datetime.timedelta(hours=26)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        second_start,
        second_start + datetime.timedelta(hours=20),
    )
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "dota2",
        now - datetime.timedelta(hours=1),
        now - datetime.timedelta(minutes=30),
    )

    first = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert first.status_code == 200
    payload = first.json()
    assert payload["games"] == [
        {"game_key": "cs2", "title": "CS2", "minutes": 2700},
        {"game_key": "dota2", "title": "Dota 2", "minutes": 30},
    ]
    assert len(payload["promotions"]) == 1
    promotion = payload["promotions"][0]
    assert promotion["id"] == promotion_id
    assert promotion["progress"] == 300
    assert promotion["awarded_count"] == 2
    assert promotion["rewarded_cents"] == 20000
    assert promotion["status"] == "active"
    rewards = payload["rewards"]
    assert len(rewards) == 2
    assert {reward["achievement_number"] for reward in rewards} == {1, 2}
    assert all(reward["promotion_id"] == promotion_id for reward in rewards)
    assert all(reward["reward_cents"] == 10000 for reward in rewards)
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 20000

    second = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert second.status_code == 200
    assert len(second.json()["rewards"]) == 2
    assert second.json()["promotions"][0]["awarded_count"] == 2
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 20000


async def test_cs2_non_repeatable_promotion_awards_once_and_caps_progress(api_context):
    """
    Проверяет, что разовая CS2-акция выдаёт ровно одну награду,
    ограничивает прогресс порогом и не повторяет выдачу при следующем чтении.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    clients = api.application.state.clients
    intervals = api.application.state.loyalty._intervals
    client = await clients.create("LoyaltyOnceAcceptanceFox")

    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(
            now,
            starts_at=(now - datetime.timedelta(days=3)).isoformat(),
            ends_at=(now + datetime.timedelta(days=1)).isoformat(),
            threshold=1200,
            reward_cents=10000,
            repeatable=False,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201
    interval_start = now - datetime.timedelta(days=2, hours=12)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        interval_start,
        interval_start + datetime.timedelta(hours=45),
    )

    first = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert first.status_code == 200
    payload = first.json()
    promotion = payload["promotions"][0]
    assert promotion["progress"] == 1200
    assert promotion["awarded_count"] == 1
    assert promotion["rewarded_cents"] == 10000
    assert len(payload["rewards"]) == 1
    assert payload["rewards"][0]["reward_cents"] == 10000
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000

    second = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert second.status_code == 200
    assert len(second.json()["rewards"]) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_game_time_threshold_boundary_awards_only_at_exact_threshold(api_context):
    """
    Проверяет границу порога: 1199 минут не дают награду, а ровно 1200 минут
    выдают одну награду.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    clients = api.application.state.clients
    intervals = api.application.state.loyalty._intervals
    client = await clients.create("LoyaltyBoundaryFox")

    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(
            now,
            starts_at=(now - datetime.timedelta(days=3)).isoformat(),
            ends_at=(now + datetime.timedelta(days=1)).isoformat(),
            threshold=1200,
            reward_cents=10000,
            repeatable=False,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201

    interval_start = now - datetime.timedelta(days=1)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        interval_start,
        interval_start + datetime.timedelta(minutes=1199),
    )
    before = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert before.status_code == 200
    promotion = before.json()["promotions"][0]
    assert promotion["progress"] == 1199
    assert promotion["awarded_count"] == 0
    assert promotion["rewarded_cents"] == 0
    assert before.json()["rewards"] == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    second_start = interval_start + datetime.timedelta(minutes=1199)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        second_start,
        second_start + datetime.timedelta(minutes=1),
    )
    after = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert after.status_code == 200
    promotion = after.json()["promotions"][0]
    assert promotion["progress"] == 1200
    assert promotion["awarded_count"] == 1
    assert promotion["rewarded_cents"] == 10000
    assert len(after.json()["rewards"]) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_game_time_ignores_intervals_outside_promotion_and_clips_overlap(api_context):
    """
    Проверяет, что интервалы вне срока акции не учитываются, пересечение с границей
    обрезается по сроку, а время другой игры не попадает в прогресс CS2-акции.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    clients = api.application.state.clients
    intervals = api.application.state.loyalty._intervals
    client = await clients.create("LoyaltyClipFox")

    period_start = now - datetime.timedelta(hours=2)
    period_end = now + datetime.timedelta(hours=2)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(
            now,
            starts_at=period_start.isoformat(),
            ends_at=period_end.isoformat(),
            threshold=60,
            reward_cents=10000,
            repeatable=False,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201

    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(hours=5),
        now - datetime.timedelta(hours=3),
    )
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "dota2",
        now - datetime.timedelta(hours=2),
        now,
    )

    before = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert before.status_code == 200
    promotion = before.json()["promotions"][0]
    assert promotion["progress"] == 0
    assert promotion["awarded_count"] == 0
    assert before.json()["rewards"] == []

    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(hours=3),
        now - datetime.timedelta(hours=1),
    )
    after = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert after.status_code == 200
    payload = after.json()
    promotion = payload["promotions"][0]
    assert promotion["progress"] == 60
    assert promotion["awarded_count"] == 1
    assert promotion["rewarded_cents"] == 10000
    assert payload["games"] == [
        {"game_key": "cs2", "title": "CS2", "minutes": 240},
        {"game_key": "dota2", "title": "Dota 2", "minutes": 120},
    ]
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_inactive_promotion_is_hidden_and_does_not_issue_rewards(api_context):
    """
    Проверяет, что неактивная акция не показывается в карточке клиента
    и не начисляет награды даже при подходящей активности.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    clients = api.application.state.clients
    intervals = api.application.state.loyalty._intervals
    client = await clients.create("LoyaltyInactiveFox")

    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(
            now,
            threshold=60,
            reward_cents=10000,
            active=False,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201
    assert created.json()["active"] is False

    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(hours=2),
        now,
    )
    card = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert card.status_code == 200
    payload = card.json()
    assert payload["promotions"] == []
    assert payload["rewards"] == []
    assert payload["games"] == [{"game_key": "cs2", "title": "CS2", "minutes": 120}]
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    listed = await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [created.json()["id"]]
    assert listed.json()[0]["active"] is False


async def test_invalid_promotion_payloads_are_rejected_without_changing_data(api_context):
    """
    Проверяет отклонение невалидных параметров создания и изменения акции
    с кодами 400/422 и сохранением прежних данных и журнала аудита.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    baseline_body = _promotion_body(now)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=baseline_body,
        headers=api.headers,
    )
    assert created.status_code == 201
    baseline = created.json()
    promotion_id = baseline["id"]
    audit = api.application.state.audit_repository

    invalid_creates = [
        ({"title": ""}, 422),
        ({"title": "   "}, 400),
        ({"starts_at": now.isoformat(), "ends_at": now.isoformat()}, 400),
        (
            {
                "starts_at": now.isoformat(),
                "ends_at": (now - datetime.timedelta(hours=1)).isoformat(),
            },
            400,
        ),
        ({"condition": "unknown"}, 422),
        ({"condition": "visits", "game_key": "cs2"}, 400),
        ({"condition": "game_time", "game_key": None}, 400),
        ({"condition": "game_time", "game_key": "minecraft"}, 400),
        ({"threshold": 0}, 422),
        ({"threshold": -5}, 422),
        ({"threshold": True}, 422),
        ({"threshold": "60"}, 422),
        ({"reward_cents": 0}, 422),
        ({"reward_cents": -1}, 422),
        ({"reward_cents": 1.5}, 422),
        ({"reward_cents": MAX_REWARD_CENTS + 1}, 422),
        ({"repeatable": 1}, 422),
        ({"active": "yes"}, 422),
        ({"starts_at": now.replace(tzinfo=None).isoformat()}, 422),
    ]
    for overrides, expected in invalid_creates:
        result = await api.client.post(
            "/api/v1/loyalty/promotions",
            json={**baseline_body, **overrides},
            headers=api.headers,
        )
        assert result.status_code == expected, overrides
        if expected == 400:
            message = result.json()["message"]
            assert "задани" in message.lower(), overrides
            assert "Promotion" not in message and "акци" not in message.lower(), overrides

    listed = await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)
    assert listed.status_code == 200
    assert listed.json() == [baseline]

    invalid_updates = [
        ({"title": "   "}, 400),
        ({"starts_at": now.isoformat(), "ends_at": now.isoformat()}, 400),
        ({"condition": "game_time", "game_key": None}, 400),
        ({"condition": "visits", "game_key": "cs2"}, 400),
        ({"threshold": 0}, 422),
        ({"reward_cents": 0}, 422),
        ({"repeatable": "yes"}, 422),
    ]
    for overrides, expected in invalid_updates:
        result = await api.client.put(
            f"/api/v1/loyalty/promotions/{promotion_id}",
            json={**baseline_body, **overrides},
            headers=api.headers,
        )
        assert result.status_code == expected, overrides
        if expected == 400:
            message = result.json()["message"]
            assert "задани" in message.lower(), overrides
            assert "Promotion" not in message and "акци" not in message.lower(), overrides

    listed_after = await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)
    assert listed_after.status_code == 200
    assert listed_after.json() == [baseline]
    assert len([e for e in audit.events if e.action == "loyalty_promotion.created"]) == 1
    assert len([e for e in audit.events if e.action == "loyalty_promotion.updated"]) == 0


async def test_loyalty_management_and_client_card_require_separate_permissions(api_context):
    """
    Проверяет разделение прав: settings.manage управляет акциями,
    clients.manage читает карточку клиента, и отказ не меняет данные.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    client = await api.application.state.clients.create("LoyaltyPermissionsFox")
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(now),
        headers=api.headers,
    )
    assert created.status_code == 201
    promotion_id = created.json()["id"]
    audit = api.application.state.audit_repository
    created_events_before = len(
        [event for event in audit.events if event.action == "loyalty_promotion.created"]
    )

    settings_headers = _operator_headers("settings-only", "settings.manage")
    assert (
        await api.client.get("/api/v1/loyalty/games", headers=settings_headers)
    ).status_code == 200
    assert (
        await api.client.get("/api/v1/loyalty/promotions", headers=settings_headers)
    ).status_code == 200
    assert (
        await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=settings_headers)
    ).status_code == 403
    updated = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion_id}",
        json=_promotion_body(now, title="Updated by settings"),
        headers=settings_headers,
    )
    assert updated.status_code == 200

    clients_headers = _operator_headers("clients-only", "clients.manage")
    card = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=clients_headers)
    assert card.status_code == 200
    denied_requests = [
        ("get", "/api/v1/loyalty/games", None),
        ("get", "/api/v1/loyalty/promotions", None),
        ("post", "/api/v1/loyalty/promotions", _promotion_body(now, title="Denied")),
        (
            "put",
            f"/api/v1/loyalty/promotions/{promotion_id}",
            _promotion_body(now, title="Denied"),
        ),
    ]
    for method, path, body in denied_requests:
        kwargs = {"headers": clients_headers}
        if body is not None:
            kwargs["json"] = body
        result = await getattr(api.client, method)(path, **kwargs)
        assert result.status_code == 403
    assert (await api.client.get(f"/api/v1/clients/{client.id}/loyalty")).status_code == 401
    assert (
        len([event for event in audit.events if event.action == "loyalty_promotion.created"])
        == created_events_before
    )
    assert (
        len([event for event in audit.events if event.action == "loyalty_promotion.updated"]) == 1
    )


async def test_loyalty_audit_uses_jwt_actor_and_skips_unchanged_update(api_context):
    """
    Проверяет, что аудит создания и изменения акции берёт actor_id из JWT,
    а повтор с теми же данными не добавляет событие.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    headers = _operator_headers("loyalty-auditor", "settings.manage")
    body = _promotion_body(now)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=body,
        headers=headers,
    )
    assert created.status_code == 201
    promotion = created.json()
    audit = api.application.state.audit_repository

    created_events = [e for e in audit.events if e.action == "loyalty_promotion.created"]
    assert len(created_events) == 1
    assert created_events[0].actor_id == "loyalty-auditor"
    assert created_events[0].resource_path == f"/api/v1/loyalty/promotions/{promotion['id']}"
    assert created_events[0].status_code == 201

    same = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion['id']}",
        json=body,
        headers=headers,
    )
    assert same.status_code == 200
    assert same.json() == promotion
    assert [e for e in audit.events if e.action == "loyalty_promotion.updated"] == []

    changed_body = {**body, "title": "Updated title", "threshold": 60}
    changed = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion['id']}",
        json=changed_body,
        headers=headers,
    )
    assert changed.status_code == 200
    updated_events = [e for e in audit.events if e.action == "loyalty_promotion.updated"]
    assert len(updated_events) == 1
    assert updated_events[0].actor_id == "loyalty-auditor"
    assert updated_events[0].resource_path == f"/api/v1/loyalty/promotions/{promotion['id']}"
    assert updated_events[0].status_code == 200


async def test_empty_client_loyalty_and_duplicate_interval_is_idempotent(api_context):
    """
    Проверяет пустую карточку клиента и идемпотентность повторной записи
    того же подтверждённого игрового интервала.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    client = await api.application.state.clients.create("LoyaltyEmptyFox")

    empty = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert empty.status_code == 200
    assert empty.json() == {"games": [], "promotions": [], "rewards": []}

    intervals = api.application.state.loyalty._intervals
    session_id = uuid.uuid4()
    started_at = now - datetime.timedelta(hours=2)
    ended_at = started_at + datetime.timedelta(minutes=45)
    await _seed_interval(intervals, client.id, session_id, "cs2", started_at, ended_at)
    await _seed_interval(intervals, client.id, session_id, "cs2", started_at, ended_at)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "dota2",
        started_at,
        started_at + datetime.timedelta(minutes=15),
    )

    after = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert after.status_code == 200
    payload = after.json()
    assert payload["games"] == [
        {"game_key": "cs2", "title": "CS2", "minutes": 45},
        {"game_key": "dota2", "title": "Dota 2", "minutes": 15},
    ]
    assert payload["promotions"] == []
    assert payload["rewards"] == []
    assert (await api.application.state.clients.get_bonus_wallet(client.id)).total_cents == 0


async def test_unknown_promotion_and_client_return_not_found(api_context):
    """
    Проверяет, что изменение неизвестной акции и чтение карточки
    неизвестного клиента возвращают 404.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    unknown_promotion = await api.client.put(
        f"/api/v1/loyalty/promotions/{uuid.uuid4()}",
        json=_promotion_body(now),
        headers=api.headers,
    )
    assert unknown_promotion.status_code == 404
    assert unknown_promotion.json()["message"] == "Задание не найдено"
    unknown_client = await api.client.get(
        f"/api/v1/clients/{uuid.uuid4()}/loyalty", headers=api.headers
    )
    assert unknown_client.status_code == 404


async def test_total_time_progress_clips_completed_sessions_to_promotion_period():
    """
    Проверяет, что прогресс условия total_time суммирует только завершённые
    сессии и обрезает их по сроку акции с обеих сторон.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    period_start = now - datetime.timedelta(hours=1)
    period_end = now + datetime.timedelta(hours=1)
    service, clients, sessions, _, _ = await _memory_loyalty(now)
    client = await clients.create("LoyaltyTotalTimeFox")
    await _create_service_promotion(
        service,
        now,
        title="Total time",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=120,
        reward_cents=10000,
        repeatable=False,
    )
    await sessions.save(
        _completed_session(
            client.id,
            now - datetime.timedelta(hours=2),
            now - datetime.timedelta(minutes=30),
        )
    )
    await sessions.save(
        _completed_session(
            client.id,
            now + datetime.timedelta(minutes=30),
            now + datetime.timedelta(hours=2),
        )
    )
    await sessions.save(_active_session(client.id, now - datetime.timedelta(minutes=10)))

    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = first.promotions[0]
    assert promotion.progress == 70
    assert promotion.awarded_count == 0
    assert first.rewards == []

    await sessions.save(
        _completed_session(
            client.id,
            now - datetime.timedelta(minutes=30),
            now + datetime.timedelta(minutes=30),
        )
    )
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = second.promotions[0]
    assert promotion.progress == 120
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 10000
    assert len(second.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_visits_counts_unique_moscow_days_and_ignores_other_period():
    """
    Проверяет, что две сессии в один локальный день Europe/Moscow считаются
    одним визитом, а сессии вне срока акции не учитываются.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    period_start = datetime.datetime(2026, 12, 20, tzinfo=datetime.UTC)
    period_end = datetime.datetime(2026, 12, 23, tzinfo=datetime.UTC)
    service, clients, sessions, _, _ = await _memory_loyalty(now)
    client = await clients.create("LoyaltyVisitsFox")
    await _create_service_promotion(
        service,
        now,
        title="Visits",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=10,
        reward_cents=10000,
        repeatable=False,
    )
    for started_at, ended_at in [
        (
            datetime.datetime(2026, 12, 19, 23, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 19, 23, 30, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 20, 9, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 20, 10, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 20, 15, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 20, 16, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 21, 23, 30, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 21, 23, 50, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 22, 0, 10, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 22, 0, 30, tzinfo=datetime.UTC),
        ),
    ]:
        await sessions.save(_completed_session(client.id, started_at, ended_at))

    loyalty = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = loyalty.promotions[0]
    assert promotion.progress == 2
    assert promotion.awarded_count == 0
    assert loyalty.rewards == []


async def test_streak_counts_consecutive_days_only():
    """
    Проверяет, что условие streak считает максимальную серию дней подряд
    внутри срока акции и не учитывает дни вне периода.
    """
    now = datetime.datetime(2026, 12, 15, 12, tzinfo=datetime.UTC)
    period_start = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
    period_end = datetime.datetime(2026, 12, 31, tzinfo=datetime.UTC)
    service, clients, sessions, _, _ = await _memory_loyalty(now)
    client = await clients.create("LoyaltyStreakFox")
    await _create_service_promotion(
        service,
        now,
        title="Streak",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=5,
        reward_cents=10000,
        repeatable=False,
    )
    for started_at, ended_at in [
        (
            datetime.datetime(2026, 11, 30, 23, 50, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 1, 0, 10, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 1, 11, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 2, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 2, 11, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 2, 15, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 2, 16, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 3, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 3, 11, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 5, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 5, 11, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 6, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 6, 11, 0, tzinfo=datetime.UTC),
        ),
        (
            datetime.datetime(2026, 12, 8, 10, 0, tzinfo=datetime.UTC),
            datetime.datetime(2026, 12, 8, 11, 0, tzinfo=datetime.UTC),
        ),
    ]:
        await sessions.save(_completed_session(client.id, started_at, ended_at))

    loyalty = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = loyalty.promotions[0]
    assert promotion.progress == 3
    assert promotion.awarded_count == 0
    assert loyalty.rewards == []


async def test_visits_and_streak_use_moscow_day_boundaries_and_ignore_outside_period():
    """
    Проверяет, что визиты и серия считаются по локальным датам Europe/Moscow:
    сессии с поясом UTC+3, попадающие в один локальный день, не создают
    лишних дней, а сессия на границе конца акции не учитывается.
    """
    now = datetime.datetime(2026, 12, 25, 12, tzinfo=datetime.UTC)
    period_start = datetime.datetime(2026, 12, 20, tzinfo=datetime.UTC)
    period_end = datetime.datetime(2026, 12, 26, tzinfo=datetime.UTC)
    local_tz = datetime.timezone(datetime.timedelta(hours=3))
    service, clients, sessions, _, _ = await _memory_loyalty(now)
    client = await clients.create("LoyaltyUtcBoundaryFox")
    await _create_service_promotion(
        service,
        now,
        title="Visits local",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=10,
        reward_cents=100,
        repeatable=False,
    )
    await _create_service_promotion(
        service,
        now,
        title="Streak local",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.STREAK,
        game_key=None,
        threshold=10,
        reward_cents=100,
        repeatable=False,
    )
    for started_at in [
        datetime.datetime(2026, 12, 21, 1, 0, tzinfo=local_tz),
        datetime.datetime(2026, 12, 21, 4, 0, tzinfo=local_tz),
        datetime.datetime(2026, 12, 22, 1, 0, tzinfo=local_tz),
        datetime.datetime(2026, 12, 22, 4, 0, tzinfo=local_tz),
        datetime.datetime(2026, 12, 24, 5, 0, tzinfo=local_tz),
        period_end.astimezone(local_tz),
    ]:
        await sessions.save(
            _completed_session(
                client.id,
                started_at,
                started_at + datetime.timedelta(minutes=30),
            )
        )

    loyalty = await service.get_client_loyalty(client.id, PRINCIPAL)
    progress = {item.promotion.title: item.progress for item in loyalty.promotions}
    assert progress == {"Visits local": 3, "Streak local": 2}
    assert all(item.awarded_count == 0 for item in loyalty.promotions)
    assert loyalty.rewards == []


async def test_spend_counts_only_debit_operations_in_period():
    """
    Проверяет, что условие spend учитывает только списания внутри срока акции,
    игнорирует пополнения и операции вне периода и лениво начисляет награду.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, clock, _ = await _memory_loyalty(now)
    clock.current = now - datetime.timedelta(hours=2)
    client = await clients.create("LoyaltySpendFox")
    await _create_service_promotion(
        service,
        now,
        title="Spend",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=1000,
        reward_cents=10000,
        repeatable=False,
    )

    clock.current = now - datetime.timedelta(minutes=30)
    await clients.top_up(client.id, 10000, 0, "Opening", "operator", "spend-top-up")
    await clients.debit(client.id, 400, "Inside debit", "operator", "spend-debit-inside")
    clock.current = now + datetime.timedelta(hours=2)
    await clients.debit(client.id, 600, "Outside debit", "operator", "spend-debit-outside")
    clock.current = now

    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = first.promotions[0]
    assert promotion.progress == 400
    assert promotion.awarded_count == 0
    assert first.rewards == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    clock.current = now - datetime.timedelta(minutes=10)
    await clients.debit(client.id, 600, "Second inside debit", "operator", "spend-debit-second")
    clock.current = now
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = second.promotions[0]
    assert promotion.progress == 1000
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 10000
    assert len(second.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_spend_counts_only_paid_part_of_debit_after_debt_repayment():
    """
    Проверяет, что расходы учитывают только оплаченную часть списаний:
    долг при нулевом балансе не даёт прогресс, а погашение пополнением
    увеличивает оплаченную часть и лениво выдаёт награду без дублей.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    groups = InMemoryClientGroupRepository()
    group_service = ClientGroupService(groups, clock=clock)
    await group_service.create(
        "debt",
        "Debt group",
        allow_negative_balance=True,
        negative_balance_limit_cents=1000,
        is_default=True,
    )
    clients = ClientService(client_repository, clock=clock, groups=groups)
    service = LoyaltyService(
        InMemoryLoyaltyRepository(client_repository),
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=_intervals(),
        clock=clock,
    )
    client = await clients.create("LoyaltyDebtFox")
    await service.create_promotion(
        PRINCIPAL,
        title="Spend paid",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=1000,
        reward_cents=100,
        repeatable=False,
        active=True,
    )
    await clients.debit(
        client.id,
        1000,
        "Unpaid debit",
        "operator",
        "unpaid-debit",
        allow_negative_balance=True,
    )
    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = first.promotions[0]
    assert promotion.progress == 0
    assert promotion.awarded_count == 0
    assert first.rewards == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    await clients.top_up(client.id, 1000, 0, "Repay debt", "operator", "repay-debt")
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = second.promotions[0]
    assert promotion.progress == 1000
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 100
    assert len(second.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100

    third = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(third.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_spend_counts_paid_part_of_partially_unpaid_debit():
    """
    Проверяет, что при списании больше доступного баланса в прогресс
    попадает только оплаченная часть, а последующее погашение долга
    пополнением увеличивает прогресс до порога и выдаёт награду.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    groups = InMemoryClientGroupRepository()
    group_service = ClientGroupService(groups, clock=clock)
    await group_service.create(
        "partial",
        "Partial debt group",
        allow_negative_balance=True,
        negative_balance_limit_cents=1000,
        is_default=True,
    )
    clients = ClientService(client_repository, clock=clock, groups=groups)
    service = LoyaltyService(
        InMemoryLoyaltyRepository(client_repository),
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=_intervals(),
        clock=clock,
    )
    client = await clients.create("LoyaltyPartialDebtFox")
    await service.create_promotion(
        PRINCIPAL,
        title="Spend partial",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=1000,
        reward_cents=100,
        repeatable=False,
        active=True,
    )
    await clients.top_up(client.id, 400, 0, "Partial balance", "operator", "partial-top-up")
    await clients.debit(
        client.id,
        1000,
        "Partially paid debit",
        "operator",
        "partial-debit",
        allow_negative_balance=True,
    )

    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = first.promotions[0]
    assert promotion.progress == 400
    assert promotion.awarded_count == 0
    assert first.rewards == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    await clients.top_up(client.id, 600, 0, "Repay rest", "operator", "partial-repay")
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = second.promotions[0]
    assert promotion.progress == 1000
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 100
    assert len(second.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_overlapping_game_intervals_are_merged_before_summing():
    """
    Проверяет, что пересекающиеся интервалы одной игры объединяются до
    суммирования и для прогресса акции, и для часов в карточке.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyOverlapFox")
    await _create_service_promotion(
        service,
        now,
        title="Overlap",
        starts_at=now - datetime.timedelta(hours=3),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=90,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(hours=2)
    session_id = uuid.uuid4()
    await _seed_interval(
        intervals, client.id, session_id, "cs2", start, start + datetime.timedelta(minutes=60)
    )
    await _seed_interval(
        intervals,
        client.id,
        session_id,
        "cs2",
        start + datetime.timedelta(minutes=15),
        start + datetime.timedelta(minutes=75),
    )
    loyalty = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = loyalty.promotions[0]
    assert promotion.progress == 75
    assert promotion.awarded_count == 0
    assert loyalty.rewards == []
    assert [(game.game_key, game.minutes) for game in loyalty.games] == [("cs2", 75)]


async def test_overlapping_intervals_from_different_sessions_are_merged():
    """
    Проверяет, что пересекающиеся интервалы одной игры из разных сессий
    объединяются до суммирования и в прогрессе акции, и в часах карточки.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltySessionOverlapFox")
    await _create_service_promotion(
        service,
        now,
        title="Session overlap",
        starts_at=now - datetime.timedelta(hours=3),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=90,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(hours=2)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=60),
    )
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start + datetime.timedelta(minutes=15),
        start + datetime.timedelta(minutes=75),
    )
    loyalty = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = loyalty.promotions[0]
    assert promotion.progress == 75
    assert promotion.awarded_count == 0
    assert loyalty.rewards == []
    assert [(game.game_key, game.minutes) for game in loyalty.games] == [("cs2", 75)]


async def test_http_reward_cents_limit_accepts_maximum_and_rejects_overflow(api_context):
    """
    Проверяет, что HTTP принимает максимальную награду MAX_REWARD_CENTS
    и отклоняет создание и изменение акции с наградой выше предела.
    """
    api = api_context
    now = datetime.datetime.now(datetime.UTC)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(now, reward_cents=MAX_REWARD_CENTS),
        headers=api.headers,
    )
    assert created.status_code == 201
    assert created.json()["reward_cents"] == MAX_REWARD_CENTS
    promotion_id = created.json()["id"]
    too_high = MAX_REWARD_CENTS + 1

    rejected_create = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(now, reward_cents=too_high),
        headers=api.headers,
    )
    assert rejected_create.status_code == 422
    rejected_update = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion_id}",
        json=_promotion_body(now, reward_cents=too_high),
        headers=api.headers,
    )
    assert rejected_update.status_code == 422
    listed = await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [promotion_id]
    assert listed.json()[0]["reward_cents"] == MAX_REWARD_CENTS


async def test_reward_history_recovers_after_failure_and_promotion_rename():
    """
    Проверяет атомарную выдачу: сбой не оставляет ни бонусной операции, ни
    изменения кошелька; после переименования новая награда получает актуальное
    название, а выданная до переименования сохраняет прежний снимок.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    repository = FlakyRewardRepository(client_repository)
    clients = ClientService(client_repository, clock=clock)
    intervals = _intervals()
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
    )
    failed_client = await clients.create("LoyaltyRecoveryFox")
    old_client = await clients.create("LoyaltyRecoveryOldFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Original",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    for client in (failed_client, old_client):
        await _seed_interval(
            intervals,
            client.id,
            uuid.uuid4(),
            "cs2",
            start,
            start + datetime.timedelta(minutes=60),
        )
    repository.fail_next_issue = True
    with pytest.raises(RuntimeError):
        await service.get_client_loyalty(failed_client.id, PRINCIPAL)
    assert (await clients.get_bonus_wallet(failed_client.id)).total_cents == 0
    assert await clients.list_bonus_operations(failed_client.id) == []
    assert await repository.list_rewards(failed_client.id) == []

    before_rename = await service.get_client_loyalty(old_client.id, PRINCIPAL)
    assert len(before_rename.rewards) == 1
    assert before_rename.rewards[0].promotion_title == "Original"

    await service.update_promotion(
        promotion.id,
        PRINCIPAL,
        title="Renamed",
        starts_at=promotion.starts_at,
        ends_at=promotion.ends_at,
        condition=promotion.condition,
        game_key=promotion.game_key,
        threshold=promotion.threshold,
        reward_cents=promotion.reward_cents,
        repeatable=promotion.repeatable,
        active=promotion.active,
    )
    recovered = await service.get_client_loyalty(failed_client.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    reward = recovered.rewards[0]
    assert reward.promotion_title == "Renamed"
    operations = await clients.list_bonus_operations(failed_client.id)
    assert len(operations) == 1
    assert operations[0].id == reward.bonus_operation_id
    assert str(promotion.id) in operations[0].command.reason
    assert "#1" in operations[0].command.reason
    assert "Renamed" not in operations[0].command.reason
    assert (await clients.get_bonus_wallet(failed_client.id)).total_cents == 100

    old_after_rename = await service.get_client_loyalty(old_client.id, PRINCIPAL)
    assert len(old_after_rename.rewards) == 1
    assert old_after_rename.rewards[0].promotion_title == "Original"
    assert (await clients.get_bonus_wallet(old_client.id)).total_cents == 100


async def test_reward_history_recovers_actual_amount_after_promotion_amount_change():
    """
    Проверяет легаси-восстановление из готовой бонусной операции без строки награды:
    после изменения суммы акции в истории остаётся фактическая сумма операции.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyAmountFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Amount",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            f"Награда за задание {promotion.id} #1",
            f"loyalty-reward:{client.id}:{promotion.id}:1",
        )
    )

    await service.update_promotion(
        promotion.id,
        PRINCIPAL,
        title="Amount",
        starts_at=promotion.starts_at,
        ends_at=promotion.ends_at,
        condition=promotion.condition,
        game_key=promotion.game_key,
        threshold=promotion.threshold,
        reward_cents=200,
        repeatable=promotion.repeatable,
        active=promotion.active,
    )
    recovered = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    reward = recovered.rewards[0]
    assert reward.reward_cents == 100
    assert recovered.promotions[0].awarded_count == 1
    assert recovered.promotions[0].rewarded_cents == 100
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100

    repeated = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(repeated.rewards) == 1
    assert repeated.rewards[0].reward_cents == 100
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_legacy_reward_reason_is_recovered_without_rewriting():
    """
    Проверяет восстановление награды из операции с исторической причиной
    «Награда за акцию …» без CONFLICT, дубля и переписывания причины.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyLegacyReasonFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Legacy reason",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    legacy_reason = f"Награда за акцию {promotion.id} #1"
    legacy_operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            legacy_reason,
            f"loyalty-reward:{client.id}:{promotion.id}:1",
        )
    )

    recovered = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    assert recovered.rewards[0].bonus_operation_id == legacy_operation.id
    assert recovered.rewards[0].reward_cents == 100
    assert recovered.promotions[0].awarded_count == 1
    assert recovered.promotions[0].rewarded_cents == 100
    operations = await clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    assert operations[0].id == legacy_operation.id
    assert operations[0].command.reason == legacy_reason
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100

    repeated = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(repeated.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_new_reward_operation_uses_task_reason():
    """Проверяет, что новая выдача пишет причину «Награда за задание …»."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyNewReasonFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="New reason",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )

    recovered = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    operations = await clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    assert operations[0].command.reason == f"Награда за задание {promotion.id} #1"


async def test_legacy_reward_fallback_title_is_displayed_as_task(api_context):
    """
    Награда без связанного задания с легаси-подписью «Акция {id}» показывается
    как «Задание {id}», а сохранённая строка и причина операции не меняются.
    """
    api = api_context
    clients = api.application.state.clients
    now = datetime.datetime.now(datetime.UTC)
    client = await clients.create("LoyaltyLegacyTitleFox")
    promotion_id = uuid.uuid4()
    old_title = f"Акция {promotion_id}"
    legacy_reason = f"Награда за акцию {promotion_id} #1"
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            legacy_reason,
            f"loyalty-reward:{client.id}:{promotion_id}:1",
        )
    )
    repository = api.application.state.loyalty._repository
    await repository.save_reward(
        LoyaltyReward(
            uuid.uuid4(),
            client.id,
            promotion_id,
            old_title,
            1,
            100,
            now,
            operation.id,
        )
    )

    response = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert response.status_code == 200
    rewards = response.json()["rewards"]
    assert len(rewards) == 1
    assert rewards[0]["promotion_title"] == f"Задание {promotion_id}"
    stored = await repository.list_rewards(client.id)
    assert [reward.promotion_title for reward in stored] == [old_title]
    operations = await clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    assert operations[0].command.reason == legacy_reason


async def test_existing_promotion_titled_like_legacy_fallback_is_not_rewritten(api_context):
    """Существующее задание с названием «Акция {id}» не подменяется при чтении."""
    api = api_context
    clients = api.application.state.clients
    now = datetime.datetime.now(datetime.UTC)
    client = await clients.create("LoyaltyExistingLegacyTitleFox")
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(now, active=False),
        headers=api.headers,
    )
    assert created.status_code == 201
    promotion_id = uuid.UUID(created.json()["id"])
    title = f"Акция {promotion_id}"
    updated = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion_id}",
        json={**_promotion_body(now, active=False), "title": title},
        headers=api.headers,
    )
    assert updated.status_code == 200
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            f"Награда за задание {promotion_id} #1",
            f"loyalty-reward:{client.id}:{promotion_id}:1",
        )
    )
    await api.application.state.loyalty._repository.save_reward(
        LoyaltyReward(
            uuid.uuid4(),
            client.id,
            promotion_id,
            title,
            1,
            100,
            now,
            operation.id,
        )
    )

    response = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert response.status_code == 200
    rewards = response.json()["rewards"]
    assert len(rewards) == 1
    assert rewards[0]["promotion_title"] == title


async def test_reward_fallback_title_rechecks_missing_promotion_once():
    """
    Несколько исторических наград одного отсутствующего задания получают
    отображаемое «Задание {id}», а задание запрашивается один раз за чтение.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    repository = CountingPromotionLookupRepository(client_repository)
    clients = ClientService(client_repository, clock=clock)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=_intervals(),
        clock=clock,
    )
    client = await clients.create("LoyaltyLookupCacheFox")
    promotion_id = uuid.uuid4()
    title = f"Акция {promotion_id}"
    for number in (1, 2):
        await repository.save_reward(
            LoyaltyReward(
                uuid.uuid4(),
                client.id,
                promotion_id,
                title,
                number,
                100,
                now,
                uuid.uuid4(),
            )
        )

    card = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(card.rewards) == 2
    assert all(reward.promotion_title == f"Задание {promotion_id}" for reward in card.rewards)
    assert repository.get_promotion_calls == [promotion_id]
    stored = await repository.list_rewards(client.id)
    assert [reward.promotion_title for reward in stored] == [title, title]


async def test_reward_fallback_title_rechecks_promotion_created_during_read():
    """
    Если задание с названием «Акция {id}» создано после списка заданий первого
    чтения, перепроверка не даёт подменить его название на «Задание {id}».
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    repository = PausingRewardRepository(client_repository)
    clients = ClientService(client_repository, clock=clock)
    intervals = _intervals()
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
    )
    client = await clients.create("LoyaltyRaceTitleFox")
    promotion_id = uuid.uuid4()
    title = f"Акция {promotion_id}"
    reason = f"Награда за акцию {promotion_id} #1"
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            reason,
            f"loyalty-reward:{client.id}:{promotion_id}:1",
        )
    )
    await repository.save_reward(
        LoyaltyReward(uuid.uuid4(), client.id, promotion_id, title, 1, 100, now, operation.id)
    )
    repository.pause_on_rewards_read = 2
    first_task = asyncio.create_task(service.get_client_loyalty(client.id, PRINCIPAL))
    await repository.entered.wait()

    promotion = LoyaltyPromotion(
        id=promotion_id,
        title=title,
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.GAME_TIME,
        game_key="cs2",
        threshold=60,
        reward_cents=100,
        repeatable=False,
        active=True,
        created_at=now,
        updated_at=now,
    )
    await repository.save_promotion_with_audit(promotion, None, None)
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    repository.release.set()
    first = await first_task

    assert first.rewards[0].promotion_title == title
    assert second.rewards[0].promotion_title == title
    stored = await repository.list_rewards(client.id)
    assert [reward.promotion_title for reward in stored] == [title]
    operations = await clients.list_bonus_operations(client.id)
    assert [item.command.reason for item in operations] == [reason]


async def test_custom_reward_title_is_not_rewritten(api_context):
    """Произвольное название, начинающееся с «Акция », остаётся как есть."""
    api = api_context
    clients = api.application.state.clients
    now = datetime.datetime.now(datetime.UTC)
    client = await clients.create("LoyaltyCustomTitleFox")
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(now, active=False),
        headers=api.headers,
    )
    assert created.status_code == 201
    promotion_id = uuid.UUID(created.json()["id"])
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            f"Награда за задание {promotion_id} #1",
            f"loyalty-reward:{client.id}:{promotion_id}:1",
        )
    )
    await api.application.state.loyalty._repository.save_reward(
        LoyaltyReward(
            uuid.uuid4(),
            client.id,
            promotion_id,
            "Акция выходного дня",
            1,
            100,
            now,
            operation.id,
        )
    )

    response = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert response.status_code == 200
    rewards = response.json()["rewards"]
    assert len(rewards) == 1
    assert rewards[0]["promotion_title"] == "Акция выходного дня"


async def test_recovered_reward_uses_bonus_operation_time_key_and_reason():
    """
    Проверяет легаси-восстановление из журнала: сохраняются фактические сумма,
    время, ключ и причина бонусной операции, а не текущие часы и настройки акции.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    intervals = _intervals()
    service = LoyaltyService(
        InMemoryLoyaltyRepository(client_repository),
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
    )
    client = await clients.create("LoyaltyRecoveryTimeFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Original time",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            f"Награда за задание {promotion.id} #1",
            f"loyalty-reward:{client.id}:{promotion.id}:1",
        )
    )
    assert operation.created_at == now

    clock.current = now + datetime.timedelta(hours=2)
    recovered = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    reward = recovered.rewards[0]
    operations = await clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    operation = operations[0]
    assert operation.command.idempotency_key == f"loyalty-reward:{client.id}:{promotion.id}:1"
    assert operation.command.reason == f"Награда за задание {promotion.id} #1"
    assert operation.command.actor_id == "loyalty"
    assert operation.command.kind is BonusOperationKind.ADJUST
    assert operation.command.amount_cents == 100
    assert operation.created_at == now
    assert reward.bonus_operation_id == operation.id
    assert reward.reward_cents == 100
    assert reward.issued_at == operation.created_at
    assert reward.achievement_number == 1


async def test_rewards_are_unique_per_client_and_achievement():
    """
    Проверяет, что ключи и выдачи наград разделены по клиенту и номеру достижения:
    два клиента получают собственные награды с разными ключами журнала,
    а повторяемая акция выдаёт достижения 1 и 2 отдельными операциями.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    promotion = await _create_service_promotion(
        service,
        now,
        title="Unique rewards",
        threshold=60,
        reward_cents=100,
        repeatable=True,
    )
    first = await clients.create("LoyaltyUniqueFirstFox")
    second = await clients.create("LoyaltyUniqueSecondFox")
    start = now - datetime.timedelta(hours=2)
    for client in (first, second):
        await _seed_interval(
            intervals,
            client.id,
            uuid.uuid4(),
            "cs2",
            start,
            start + datetime.timedelta(minutes=120),
        )

    for client in (first, second):
        card = await service.get_client_loyalty(client.id, PRINCIPAL)
        assert card.promotions[0].awarded_count == 2
        assert len(card.rewards) == 2
        assert {reward.achievement_number for reward in card.rewards} == {1, 2}
        operations = await clients.list_bonus_operations(client.id)
        assert {operation.command.idempotency_key for operation in operations} == {
            f"loyalty-reward:{client.id}:{promotion.id}:1",
            f"loyalty-reward:{client.id}:{promotion.id}:2",
        }
        assert {operation.command.reason for operation in operations} == {
            f"Награда за задание {promotion.id} #1",
            f"Награда за задание {promotion.id} #2",
        }
        assert (await clients.get_bonus_wallet(client.id)).total_cents == 200

    assert len(await clients.list_bonus_operations(first.id)) == 2
    assert (await clients.get_bonus_wallet(first.id)).total_cents == 200


async def test_reward_history_remains_after_promotion_deactivation():
    """
    Проверяет, что история выдачи сохраняется после остановки акции,
    а карточка читается без дублей и новых начислений.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyInactiveRecoveryFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Deactivated",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    issued = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(issued.rewards) == 1
    assert issued.rewards[0].promotion_title == "Deactivated"
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100

    await service.update_promotion(
        promotion.id,
        PRINCIPAL,
        title="Deactivated",
        starts_at=promotion.starts_at,
        ends_at=promotion.ends_at,
        condition=promotion.condition,
        game_key=promotion.game_key,
        threshold=promotion.threshold,
        reward_cents=promotion.reward_cents,
        repeatable=promotion.repeatable,
        active=False,
    )
    recovered = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert recovered.promotions == []
    assert len(recovered.rewards) == 1
    assert recovered.rewards[0].reward_cents == 100
    assert recovered.rewards[0].promotion_title == "Deactivated"
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100

    repeated = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(repeated.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_concurrent_card_reads_recover_existing_reward_after_amount_change():
    """
    Проверяет гонку чтений: первое чтение приостановлено после загрузки старой
    суммы акции, второе начисляет 200; первое при CONFLICT перечитывает
    существующую операцию и возвращает ту же награду 200 без 409 и дублей.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    repository = InMemoryLoyaltyRepository(client_repository)
    intervals = PausableGameIntervals()
    clients = ClientService(client_repository, clock=clock)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
    )
    client = await clients.create("LoyaltyRaceFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Race",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    intervals.pause_next_read = True
    first_task = asyncio.create_task(service.get_client_loyalty(client.id, PRINCIPAL))
    await intervals.entered.wait()

    await service.update_promotion(
        promotion.id,
        PRINCIPAL,
        title="Race",
        starts_at=promotion.starts_at,
        ends_at=promotion.ends_at,
        condition=promotion.condition,
        game_key=promotion.game_key,
        threshold=promotion.threshold,
        reward_cents=200,
        repeatable=promotion.repeatable,
        active=promotion.active,
    )
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    intervals.release.set()
    first = await first_task

    assert len(second.rewards) == 1
    assert second.rewards[0].reward_cents == 200
    assert len(first.rewards) == 1
    assert first.rewards[0].reward_cents == 200
    assert first.rewards[0].id == second.rewards[0].id
    assert first.rewards[0].bonus_operation_id == second.rewards[0].bonus_operation_id
    assert first.promotions[0].awarded_count == 1
    assert second.promotions[0].awarded_count == 1
    assert first.promotions[0].rewarded_cents == 200
    assert second.promotions[0].rewarded_cents == 200
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 200
    assert len(await clients.list_bonus_operations(client.id)) == 1


@pytest.mark.parametrize("variant", ["wrong_actor", "wrong_reason", "non_adjust_kind"])
async def test_foreign_loyalty_reward_payload_conflict_is_not_hidden(variant):
    """
    Проверяет, что конфликт с чужой операцией по ключу награды пробрасывается:
    чужой автор, нестабильная причина или вид операции, отличный от ADJUST,
    не считаются выданной наградой и не скрывают конфликт.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyForeignConflictFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Foreign",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    key = f"loyalty-reward:{client.id}:{promotion.id}:1"
    reason = f"Награда за задание {promotion.id} #1"
    if variant == "non_adjust_kind":
        await clients.apply_bonus_operation(
            BonusCommand(
                client.id,
                BonusOperationKind.ADJUST,
                1000,
                "operator",
                "Funding",
                "foreign-conflict-funding",
            )
        )
        command = BonusCommand(client.id, BonusOperationKind.DEBIT, 100, "loyalty", reason, key)
    elif variant == "wrong_actor":
        command = BonusCommand(client.id, BonusOperationKind.ADJUST, 100, "foreign", reason, key)
    else:
        command = BonusCommand(
            client.id, BonusOperationKind.ADJUST, 100, "loyalty", "foreign reason", key
        )
    await clients.apply_bonus_operation(command)
    operations_before = await clients.list_bonus_operations(client.id)
    wallet_before = (await clients.get_bonus_wallet(client.id)).total_cents

    with pytest.raises(ApplicationError) as error:
        await service.get_client_loyalty(client.id, PRINCIPAL)
    assert error.value.code is ErrorCode.CONFLICT
    assert (await clients.get_bonus_wallet(client.id)).total_cents == wallet_before
    operations_after = await clients.list_bonus_operations(client.id)
    assert [operation.id for operation in operations_after] == [
        operation.id for operation in operations_before
    ]


@pytest.mark.parametrize("message", ["foreign conflict", "Different storage limit constraint"])
async def test_conflict_without_existing_reward_operation_is_propagated(message):
    """Проверяет, что конфликт без существующей операции по ключу не скрывается."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = ConflictingClientRepository(message)
    repository = InMemoryLoyaltyRepository(client_repository)
    clients = ClientService(client_repository, clock=clock)
    intervals = _intervals()
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
    )
    client = await clients.create("LoyaltyConflictFox")
    await _create_service_promotion(
        service,
        now,
        title="Conflict",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    with pytest.raises(ApplicationError) as error:
        await service.get_client_loyalty(client.id, PRINCIPAL)
    assert error.value.code is ErrorCode.CONFLICT
    assert message in error.value.message
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0
    assert await clients.list_bonus_operations(client.id) == []


async def test_fractional_seconds_are_summed_before_rounding_to_minutes():
    """
    Проверяет, что доли секунд не теряются: 29,5 с не дают минуту,
    а 29,5 с + 30,5 с дают ровно 1 минуту и выдачу при пороге 1 минута.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyFractionFox")
    await _create_service_promotion(
        service,
        now,
        title="Fraction",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=1,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(seconds=29.5),
    )
    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert first.promotions[0].progress == 0
    assert first.promotions[0].awarded_count == 0
    assert first.rewards == []

    second_start = start + datetime.timedelta(seconds=60)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        second_start,
        second_start + datetime.timedelta(seconds=30.5),
    )
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert second.promotions[0].progress == 1
    assert second.promotions[0].awarded_count == 1
    assert len(second.rewards) == 1
    assert second.games[0].minutes == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_fractional_overlapping_intervals_merge_before_rounding():
    """
    Проверяет, что пересекающиеся интервалы с долями секунд сначала
    объединяются, а затем сумма округляется один раз: [0, 29.5) и [15, 45.5)
    дают 45 секунд и 0 минут, а не ложную минуту.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyFractionOverlapFox")
    await _create_service_promotion(
        service,
        now,
        title="Fraction overlap",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=1,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(seconds=29.5),
    )
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start + datetime.timedelta(seconds=15),
        start + datetime.timedelta(seconds=45.5),
    )
    card = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert card.promotions[0].progress == 0
    assert card.promotions[0].awarded_count == 0
    assert card.rewards == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0


async def test_reward_overflow_stops_issuance_without_failing_card():
    """
    Проверяет, что переполнение ёмкости кошелька при повторной выдаче
    останавливает только эту акцию, сохраняя первую награду и остальные акции.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyOverflowFox")
    prefill = MAX_CENTS - 1_500_000_000_000
    await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            prefill,
            "test",
            "Prefill",
            "loyalty-overflow-prefill",
        )
    )
    await _create_service_promotion(
        service,
        now,
        title="Huge",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=2,
        reward_cents=MAX_REWARD_CENTS,
        repeatable=True,
    )
    await _create_service_promotion(
        service,
        now,
        title="Small",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=1,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=10)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=5)
    )
    loyalty = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(loyalty.promotions) == 2
    huge = next(item for item in loyalty.promotions if item.promotion.title == "Huge")
    small = next(item for item in loyalty.promotions if item.promotion.title == "Small")
    assert huge.progress == 1
    assert huge.awarded_count == 1
    assert huge.rewarded_cents == MAX_REWARD_CENTS
    assert small.awarded_count == 1
    assert small.rewarded_cents == 100
    assert len(loyalty.rewards) == 2
    wallet_after = await clients.get_bonus_wallet(client.id)
    assert wallet_after.total_cents == prefill + MAX_REWARD_CENTS + 100

    with pytest.raises(ApplicationError) as overflow:
        await clients.apply_bonus_operation(
            BonusCommand(
                client.id,
                BonusOperationKind.ADJUST,
                MAX_REWARD_CENTS,
                "test",
                "Direct overflow",
                "loyalty-overflow-direct",
            )
        )
    assert overflow.value.code is ErrorCode.CONFLICT
    assert isinstance(overflow.value.__cause__, BonusStorageLimitError)
    assert (await clients.get_bonus_wallet(client.id)).total_cents == wallet_after.total_cents


async def test_reward_issuance_is_limited_per_read_and_continues_later():
    """Проверяет лимит новых выдач за одно чтение и добор остатка следующими чтениями."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyLimitFox")
    await _create_service_promotion(
        service,
        now,
        title="Limit",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=3),
        threshold=1,
        reward_cents=100,
        repeatable=True,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=150),
    )

    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    first_promotion = first.promotions[0]
    assert first_promotion.progress == 0
    assert first_promotion.awarded_count == MAX_REWARDS_PER_EVALUATION
    assert first_promotion.rewarded_cents == 100 * MAX_REWARDS_PER_EVALUATION
    assert len(first.rewards) == MAX_REWARDS_PER_EVALUATION
    assert {reward.achievement_number for reward in first.rewards} == set(
        range(1, MAX_REWARDS_PER_EVALUATION + 1)
    )
    assert (
        await clients.get_bonus_wallet(client.id)
    ).total_cents == 100 * MAX_REWARDS_PER_EVALUATION
    assert (await clients.get(client.id)).balance_bonus == MAX_REWARDS_PER_EVALUATION

    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    second_promotion = second.promotions[0]
    assert second_promotion.progress == 0
    assert second_promotion.awarded_count == 150
    assert second_promotion.rewarded_cents == 15000
    assert len(second.rewards) == 150
    assert {reward.achievement_number for reward in second.rewards} == set(range(1, 151))
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 15000
    assert (await clients.get(client.id)).balance_bonus == 150
    operations = await clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 150
    assert len({operation.command.idempotency_key for operation in operations}) == 150

    third = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert third.promotions[0].progress == 0
    assert third.promotions[0].awarded_count == 150
    assert third.promotions[0].rewarded_cents == 15000
    assert len(third.rewards) == 150
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 15000


async def test_reward_limit_is_shared_across_promotions():
    """Проверяет общий лимит новых выдач за чтение по всем акциям сразу."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltySharedLimitFox")
    for title in ("Limit A", "Limit B"):
        await _create_service_promotion(
            service,
            now,
            title=title,
            starts_at=now - datetime.timedelta(hours=1),
            ends_at=now + datetime.timedelta(hours=3),
            threshold=1,
            reward_cents=100,
            repeatable=True,
        )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=150),
    )

    for expected in (100, 200, 300):
        card = await service.get_client_loyalty(client.id, PRINCIPAL)
        assert len(card.rewards) == expected
        assert sum(promotion.awarded_count for promotion in card.promotions) == expected
        assert sum(promotion.rewarded_cents for promotion in card.promotions) == expected * 100
        for promotion in card.promotions:
            assert promotion.progress == 0
            assert promotion.rewarded_cents == promotion.awarded_count * 100
        operations = await clients.list_bonus_operations_by_prefix(
            client.id, f"loyalty-reward:{client.id}:"
        )
        assert len(operations) == expected
        assert len({operation.command.idempotency_key for operation in operations}) == expected

    final = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(final.rewards) == 300
    assert sum(promotion.awarded_count for promotion in final.promotions) == 300
    assert sum(promotion.rewarded_cents for promotion in final.promotions) == 30000
    for promotion in final.promotions:
        assert promotion.progress == 0
        assert promotion.awarded_count == 150
        assert promotion.rewarded_cents == 15000
        numbers = sorted(
            reward.achievement_number
            for reward in final.rewards
            if reward.promotion_id == promotion.promotion.id
        )
        assert numbers == list(range(1, 151))
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 30000
    assert (await clients.get(client.id)).balance_bonus == 300
    operations = await clients.list_bonus_operations_by_prefix(
        client.id, f"loyalty-reward:{client.id}:"
    )
    assert len(operations) == 300
    assert len({operation.command.idempotency_key for operation in operations}) == 300


async def test_audit_failure_is_atomic_and_does_not_revert_newer_edit():
    """
    Проверяет атомарность сохранения акции и аудита: при приостановленном аудите
    новая версия не видна карточке и не начисляет награду, падение аудита не
    откатывает более позднюю успешную правку, а повтор пишет ровно одно событие.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    repository = InMemoryLoyaltyRepository(client_repository)
    clients = ClientService(client_repository, clock=clock)
    audit = FlakyAudit(InMemoryAuditRepository())
    intervals = _intervals()
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
        audit=audit,
    )
    audit.fail_next = True
    with pytest.raises(RuntimeError):
        await _create_service_promotion(service, now, title="Created")
    assert await repository.list_promotions() == []
    assert audit.inner.events == []

    created = await _create_service_promotion(
        service,
        now,
        title="Created",
        starts_at=now - datetime.timedelta(hours=2),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=120,
        reward_cents=100,
        repeatable=False,
    )
    assert len(await repository.list_promotions()) == 1
    assert len([e for e in audit.inner.events if e.action == "loyalty_promotion.created"]) == 1

    client = await clients.create("LoyaltyAuditFox")
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    audit.pause_next = True
    audit.fail_paused = True
    audit.entered = asyncio.Event()
    audit.release = asyncio.Event()
    first_update = asyncio.create_task(
        service.update_promotion(
            created.id,
            PRINCIPAL,
            title="Created",
            starts_at=created.starts_at,
            ends_at=created.ends_at,
            condition=created.condition,
            game_key=created.game_key,
            threshold=60,
            reward_cents=created.reward_cents,
            repeatable=created.repeatable,
            active=created.active,
        )
    )
    await audit.entered.wait()
    card_during = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert card_during.promotions[0].promotion.threshold == 120
    assert card_during.promotions[0].progress == 60
    assert card_during.promotions[0].awarded_count == 0
    assert card_during.rewards == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    second_update = asyncio.create_task(
        service.update_promotion(
            created.id,
            PRINCIPAL,
            title="Successful edit",
            starts_at=created.starts_at,
            ends_at=created.ends_at,
            condition=created.condition,
            game_key=created.game_key,
            threshold=120,
            reward_cents=created.reward_cents,
            repeatable=created.repeatable,
            active=created.active,
        )
    )
    await asyncio.sleep(0)
    audit.release.set()
    with pytest.raises(RuntimeError):
        await first_update
    updated = await second_update
    assert updated.title == "Successful edit"
    current = await repository.get_promotion(created.id)
    assert current is not None
    assert current.title == "Successful edit"
    assert current.threshold == 120
    assert len([e for e in audit.inner.events if e.action == "loyalty_promotion.updated"]) == 1

    retried = await service.update_promotion(
        created.id,
        PRINCIPAL,
        title="Successful edit",
        starts_at=created.starts_at,
        ends_at=created.ends_at,
        condition=created.condition,
        game_key=created.game_key,
        threshold=60,
        reward_cents=created.reward_cents,
        repeatable=created.repeatable,
        active=created.active,
    )
    assert retried.threshold == 60
    assert len([e for e in audit.inner.events if e.action == "loyalty_promotion.updated"]) == 2
    card = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert card.promotions[0].awarded_count == 1
    assert len(card.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_duplicate_reward_insert_returns_existing():
    """Проверяет идемпотентный возврат существующей истории при гонке вставки."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    repository = InMemoryLoyaltyRepository(InMemoryClientRepository())
    client_id, promotion_id, operation_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    first = LoyaltyReward(uuid.uuid4(), client_id, promotion_id, "First", 1, 100, now, operation_id)
    second = LoyaltyReward(
        uuid.uuid4(), client_id, promotion_id, "Second", 1, 100, now, operation_id
    )
    saved = await repository.save_reward(first)
    repeated = await repository.save_reward(second)
    assert saved.id == first.id
    assert repeated.id == first.id


async def test_cs2_exact_second_threshold_boundary():
    """Проверяет, что 19:59:59 не даёт награду, а 20:00:00 — ровно одну."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyExactSecondFox")
    await _create_service_promotion(
        service,
        now,
        title="CS2 20h",
        starts_at=now - datetime.timedelta(days=2),
        ends_at=now + datetime.timedelta(days=1),
        threshold=1200,
        reward_cents=10000,
        repeatable=False,
    )
    start = now - datetime.timedelta(days=1)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(hours=19, minutes=59, seconds=59),
    )
    before = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = before.promotions[0]
    assert promotion.progress == 1199
    assert promotion.awarded_count == 0
    assert promotion.rewarded_cents == 0
    assert before.rewards == []
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0

    second_start = start + datetime.timedelta(hours=19, minutes=59, seconds=59)
    await _seed_interval(
        intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        second_start,
        second_start + datetime.timedelta(seconds=1),
    )
    after = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = after.promotions[0]
    assert promotion.progress == 1200
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 10000
    assert len(after.rewards) == 1
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 10000


async def test_total_time_does_not_sum_games_and_games_summary_uses_confirmed_intervals():
    """Проверяет, что total_time считает сессии один раз, а games — интервалы каждой игры."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, sessions, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyTotalGamesFox")
    await _create_service_promotion(
        service,
        now,
        title="Total time games",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=120,
        reward_cents=10000,
        repeatable=False,
    )
    started_at = now - datetime.timedelta(minutes=30)
    ended_at = now + datetime.timedelta(minutes=30)
    session_id = uuid.uuid4()
    await sessions.save(_completed_session(client.id, started_at, ended_at))
    await _seed_interval(intervals, client.id, session_id, "cs2", started_at, ended_at)
    await _seed_interval(intervals, client.id, session_id, "dota2", started_at, ended_at)

    card = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = card.promotions[0]
    assert promotion.progress == 60
    assert promotion.awarded_count == 0
    assert card.rewards == []
    assert [(game.game_key, game.title, game.minutes) for game in card.games] == [
        ("cs2", "CS2", 60),
        ("dota2", "Dota 2", 60),
    ]


async def test_spend_counts_paid_money_after_discount_without_bonus_or_duplicate_package():
    """Проверяет, что spend учитывает оплаченную денежную часть после скидки один раз."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, _ = await _memory_loyalty(now)
    client = await clients.create("LoyaltySpendPackageFox")
    await _create_service_promotion(
        service,
        now,
        title="Spend package",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        condition=PromotionCondition.SPEND,
        game_key=None,
        threshold=1000,
        reward_cents=10000,
        repeatable=False,
    )
    await clients.top_up(client.id, 10000, 0, "Opening", "operator", "spend-package-top-up")
    await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            5000,
            "operator",
            "Bonus balance",
            "spend-package-bonus-fill",
        )
    )
    await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.DEBIT,
            3000,
            "operator",
            "Package bonus part",
            "spend-package-bonus-part",
        )
    )
    _, debit = await clients.debit(
        client.id,
        700,
        "Package money part after discount",
        "operator",
        "spend-package-money-part",
    )
    await clients.confirm_bonus_earning(
        BonusEarningCommand(
            receipt_id=uuid.uuid4(),
            client_id=client.id,
            source_key=f"entitlement:{uuid.uuid4()}",
            source=BonusSource.GAME,
            policy=BonusPolicy(game_rate_bps=1000),
            debit_operation_ids=(debit.id,),
            actor_id="operator",
        )
    )
    first = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = first.promotions[0]
    assert promotion.progress == 700
    assert promotion.awarded_count == 0
    assert first.rewards == []

    await clients.debit(
        client.id,
        300,
        "Second money part",
        "operator",
        "spend-package-second-part",
    )
    second = await service.get_client_loyalty(client.id, PRINCIPAL)
    promotion = second.promotions[0]
    assert promotion.progress == 1000
    assert promotion.awarded_count == 1
    assert promotion.rewarded_cents == 10000


async def test_loyalty_reward_does_not_change_cashback():
    """
    Проверяет, что выдача награды не создаёт кешбэк-начисление и не меняет
    настройки кешбэка или уже ожидающий кешбэк клиента.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _, intervals = await _memory_loyalty(now)
    client = await clients.create("LoyaltyCashbackFox")
    policy = BonusPolicy(
        enabled=True,
        game_rate_bps=500,
        product_rate_bps=200,
        payment_limit_bps=2000,
    )
    await clients.update_bonus_policy(policy, PRINCIPAL, "loyalty-cashback-policy")
    session_id = uuid.uuid4()
    await clients.begin_bonus_session(client.id, session_id)
    await clients.confirm_bonus_earning(
        BonusEarningCommand(
            receipt_id=uuid.uuid4(),
            client_id=client.id,
            source_key=f"session:{session_id}",
            source=BonusSource.GAME,
            policy=policy,
            external_paid_cents=1000,
            session_id=session_id,
            actor_id="operator",
        )
    )
    assert await clients.get_pending_bonus_cents(client.id) == 50
    await _create_service_promotion(
        service,
        now,
        title="Cashback check",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=10000,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )

    card = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert card.promotions[0].awarded_count == 1
    assert await clients.get_bonus_policy(client.id) == policy
    assert await clients.get_pending_bonus_cents(client.id) == 50
    operations = await clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    assert operations[0].command.kind is BonusOperationKind.ADJUST
    assert operations[0].command.actor_id == "loyalty"
    assert operations[0].command.amount_cents == 10000
    wallet = await clients.get_bonus_wallet(client.id)
    assert wallet.total_cents == 10000
    assert wallet.reserved_cents == 0


async def test_promotion_stop_before_issue_skips_reward_atomically():
    """Проверяет, что остановка до выдачи не даёт бонусной операции и награды."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    client_repository = InMemoryClientRepository()
    repository = InMemoryLoyaltyRepository(client_repository)
    clients = ClientService(client_repository, clock=clock)
    intervals = PausableGameIntervals()
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
        clock=clock,
    )
    client = await clients.create("LoyaltyStopRaceFox")
    promotion = await _create_service_promotion(
        service,
        now,
        title="Stop race",
        starts_at=now - datetime.timedelta(hours=1),
        ends_at=now + datetime.timedelta(hours=1),
        threshold=60,
        reward_cents=100,
        repeatable=False,
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        intervals, client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    intervals.pause_next_read = True
    read_task = asyncio.create_task(service.get_client_loyalty(client.id, PRINCIPAL))
    await intervals.entered.wait()
    await service.update_promotion(
        promotion.id,
        PRINCIPAL,
        title=promotion.title,
        starts_at=promotion.starts_at,
        ends_at=promotion.ends_at,
        condition=promotion.condition,
        game_key=promotion.game_key,
        threshold=promotion.threshold,
        reward_cents=promotion.reward_cents,
        repeatable=promotion.repeatable,
        active=False,
    )
    intervals.release.set()
    card = await read_task
    assert card.rewards == []
    assert card.promotions[0].awarded_count == 0
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0
    assert await clients.list_bonus_operations(client.id) == []
    assert await repository.list_rewards(client.id) == []


async def test_zero_duration_completed_session_at_promotion_start_gives_visit():
    """Проверяет границу окончания сессии ровно в starts_at и нулевую длительность."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    period_start = now
    period_end = now + datetime.timedelta(hours=1)
    service, clients, sessions, _, _ = await _memory_loyalty(now)
    client = await clients.create("LoyaltyZeroVisitFox")
    await _create_service_promotion(
        service,
        now,
        title="Visit",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.VISITS,
        game_key=None,
        threshold=1,
        reward_cents=100,
        repeatable=False,
    )
    await _create_service_promotion(
        service,
        now,
        title="Time",
        starts_at=period_start,
        ends_at=period_end,
        condition=PromotionCondition.TOTAL_TIME,
        game_key=None,
        threshold=1,
        reward_cents=100,
        repeatable=False,
    )
    await sessions.save(
        _completed_session(
            client.id,
            period_start - datetime.timedelta(hours=1),
            period_start,
        )
    )
    await sessions.save(_completed_session(client.id, period_start, period_start))
    card = await service.get_client_loyalty(client.id, PRINCIPAL)
    progress = {item.promotion.title: item for item in card.promotions}
    assert progress["Visit"].progress == 1
    assert progress["Visit"].awarded_count == 1
    assert progress["Time"].progress == 0
    assert progress["Time"].awarded_count == 0
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


@pytest.mark.integration
@pytest.mark.postgres
async def test_postgres_loyalty_progress_and_rewards_are_idempotent():
    """
    Проверяет на PostgreSQL-адаптере прогресс CS2-акции, дедупликацию интервалов
    и идемпотентность ленивой выдачи наград.
    """
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run PostgreSQL loyalty checks")
    engine = create_async_engine(dsn, pool_pre_ping=True)
    client_repository = PostgresClientRepository(lambda: engine)
    loyalty_repository = PostgresLoyaltyRepository(lambda: engine)
    clients = ClientService(client_repository)
    intervals = _intervals()
    service = LoyaltyService(
        loyalty_repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        intervals=intervals,
    )
    now = datetime.datetime.now(datetime.UTC)
    promotion = None
    client = None
    try:
        client = await clients.create(f"LoyaltyPG{uuid.uuid4().hex[:12]}")
        promotion = await service.create_promotion(
            PRINCIPAL,
            title="PG CS2",
            starts_at=now - datetime.timedelta(days=3),
            ends_at=now + datetime.timedelta(days=1),
            condition=PromotionCondition.GAME_TIME,
            game_key="cs2",
            threshold=1200,
            reward_cents=10000,
            repeatable=True,
            active=True,
        )
        first_start = now - datetime.timedelta(days=2)
        first_session = uuid.uuid4()
        await _seed_interval(
            intervals,
            client.id,
            first_session,
            "cs2",
            first_start,
            first_start + datetime.timedelta(hours=25),
        )
        await _seed_interval(
            intervals,
            client.id,
            first_session,
            "cs2",
            first_start,
            first_start + datetime.timedelta(hours=25),
        )
        second_start = first_start + datetime.timedelta(hours=26)
        await _seed_interval(
            intervals,
            client.id,
            uuid.uuid4(),
            "cs2",
            second_start,
            second_start + datetime.timedelta(hours=20),
        )

        first = await service.get_client_loyalty(client.id, PRINCIPAL)
        assert [(game.game_key, game.title, game.minutes) for game in first.games] == [
            ("cs2", "CS2", 2700)
        ]
        progress = first.promotions[0]
        assert progress.progress == 300
        assert progress.awarded_count == 2
        assert progress.rewarded_cents == 20000
        assert len(first.rewards) == 2
        assert (await clients.get_bonus_wallet(client.id)).total_cents == 20000

        second = await service.get_client_loyalty(client.id, PRINCIPAL)
        assert len(second.rewards) == 2
        assert (await clients.get_bonus_wallet(client.id)).total_cents == 20000
    finally:
        async with engine.begin() as connection:
            if promotion is not None:
                await connection.execute(
                    text("DELETE FROM client_loyalty_rewards WHERE promotion_id = :promotion_id"),
                    {"promotion_id": promotion.id},
                )
                await connection.execute(
                    text("DELETE FROM client_loyalty_promotions WHERE id = :promotion_id"),
                    {"promotion_id": promotion.id},
                )
            if client is not None:
                for table in (
                    "client_loyalty_rewards",
                    "client_bonus_receipts",
                    "client_bonus_earnings",
                    "client_bonus_debits",
                    "client_bonus_sessions",
                    "client_bonus_operations",
                    "client_bonus_reservations",
                    "client_bonus_wallets",
                    "balance_operations",
                ):
                    await connection.execute(
                        text(f"DELETE FROM {table} WHERE client_id = :client_id"),
                        {"client_id": client.id},
                    )
                await connection.execute(
                    text("DELETE FROM clients WHERE id = :client_id"),
                    {"client_id": client.id},
                )
        await engine.dispose()
