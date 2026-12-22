import asyncio
import datetime
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.client_groups.application.service import ClientGroupService
from gameclub_backend.modules.client_groups.infrastructure.memory import (
    InMemoryClientGroupRepository,
)
from gameclub_backend.modules.clients.application.bonus import BonusCommand
from gameclub_backend.modules.clients.application.loyalty import LoyaltyService
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.bonus import BonusOperationKind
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
    CompletedSession,
    LoyaltyReward,
    PromotionCondition,
)
from gameclub_backend.modules.sessions.domain import Session, SessionStatus
from gameclub_backend.modules.sessions.infrastructure.memory import InMemorySessionRepository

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

    async def read_completed_sessions(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> list[CompletedSession]:
        rows = await self._repository.read_client_session_history(client_id, start_at, end_at)
        return [
            CompletedSession(row.started_at, row.ended_at)
            for row in rows
            if row.status is SessionStatus.COMPLETED and row.ended_at is not None
        ]


class EmptySessionHistory:
    async def read_completed_sessions(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> list[CompletedSession]:
        return []


class FlakyRewardRepository(InMemoryLoyaltyRepository):
    def __init__(self) -> None:
        super().__init__()
        self.fail_next_reward = False

    async def save_reward(self, reward):
        if self.fail_next_reward:
            self.fail_next_reward = False
            raise RuntimeError("reward history write failed")
        return await super().save_reward(reward)


class PausableLoyaltyRepository(InMemoryLoyaltyRepository):
    def __init__(self) -> None:
        super().__init__()
        self.pause_next_read = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def read_game_intervals(self, client_id, start_at, end_at):
        if self.pause_next_read:
            self.pause_next_read = False
            self.entered.set()
            await self.release.wait()
        return await super().read_game_intervals(client_id, start_at, end_at)


class ConflictingClients(ClientService):
    async def apply_bonus_operation(self, command):
        raise ApplicationError(ErrorCode.CONFLICT, "foreign conflict")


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
    service = LoyaltyService(
        InMemoryLoyaltyRepository(),
        clients,
        client_repository,
        sessions=CompletedSessionHistory(session_repository),
        clock=clock,
    )
    return service, clients, session_repository, clock


async def _flaky_reward_loyalty(now: datetime.datetime):
    clock = FixedClock(now)
    repository = FlakyRewardRepository()
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        clock=clock,
    )
    return service, clients, repository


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
    loyalty = api.application.state.loyalty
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
    await loyalty.record_game_interval(
        client.id,
        first_session,
        "cs2",
        first_start,
        first_start + datetime.timedelta(hours=25),
    )
    await loyalty.record_game_interval(
        client.id,
        first_session,
        "cs2",
        first_start,
        first_start + datetime.timedelta(hours=25),
    )
    second_start = first_start + datetime.timedelta(hours=26)
    await loyalty.record_game_interval(
        client.id,
        uuid.uuid4(),
        "cs2",
        second_start,
        second_start + datetime.timedelta(hours=20),
    )
    await loyalty.record_game_interval(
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
    loyalty = api.application.state.loyalty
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
    await loyalty.record_game_interval(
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
    loyalty = api.application.state.loyalty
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
    await loyalty.record_game_interval(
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
    await loyalty.record_game_interval(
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
    loyalty = api.application.state.loyalty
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

    await loyalty.record_game_interval(
        client.id,
        uuid.uuid4(),
        "cs2",
        now - datetime.timedelta(hours=5),
        now - datetime.timedelta(hours=3),
    )
    await loyalty.record_game_interval(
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

    await loyalty.record_game_interval(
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
    loyalty = api.application.state.loyalty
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

    await loyalty.record_game_interval(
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

    loyalty = api.application.state.loyalty
    session_id = uuid.uuid4()
    started_at = now - datetime.timedelta(hours=2)
    ended_at = started_at + datetime.timedelta(minutes=45)
    await loyalty.record_game_interval(client.id, session_id, "cs2", started_at, ended_at)
    await loyalty.record_game_interval(client.id, session_id, "cs2", started_at, ended_at)
    await loyalty.record_game_interval(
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
    service, clients, sessions, _ = await _memory_loyalty(now)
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
    assert promotion.progress == 60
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


async def test_visits_counts_unique_utc_days_and_ignores_other_period():
    """
    Проверяет, что две сессии в один UTC-день считаются одним визитом,
    а сессии вне срока акции не учитываются.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    period_start = datetime.datetime(2026, 12, 20, tzinfo=datetime.UTC)
    period_end = datetime.datetime(2026, 12, 23, tzinfo=datetime.UTC)
    service, clients, sessions, _ = await _memory_loyalty(now)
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
    assert promotion.progress == 3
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
    service, clients, sessions, _ = await _memory_loyalty(now)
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


async def test_spend_counts_only_debit_operations_in_period():
    """
    Проверяет, что условие spend учитывает только списания внутри срока акции,
    игнорирует пополнения и операции вне периода и лениво начисляет награду.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, clock = await _memory_loyalty(now)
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
        InMemoryLoyaltyRepository(),
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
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
        InMemoryLoyaltyRepository(),
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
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
    service, clients, _, _ = await _memory_loyalty(now)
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
    await service.record_game_interval(
        client.id, session_id, "cs2", start, start + datetime.timedelta(minutes=60)
    )
    await service.record_game_interval(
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
    service, clients, _, _ = await _memory_loyalty(now)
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
    await service.record_game_interval(
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=60),
    )
    await service.record_game_interval(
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
    Проверяет, что стабильная причина начисления и повторная идемпотентная
    операция восстанавливают историю выдачи после сбоя её записи и переименования акции.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    repository = FlakyRewardRepository()
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
        clock=clock,
    )
    client = await clients.create("LoyaltyRecoveryFox")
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    repository.fail_next_reward = True
    with pytest.raises(RuntimeError):
        await service.get_client_loyalty(client.id, PRINCIPAL)
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100
    assert await repository.list_rewards(client.id) == []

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
    recovered = await service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(recovered.rewards) == 1
    reward = recovered.rewards[0]
    assert reward.promotion_title == "Renamed"
    operations = await clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    assert operations[0].id == reward.bonus_operation_id
    assert str(promotion.id) in operations[0].command.reason
    assert "#1" in operations[0].command.reason
    assert "Renamed" not in operations[0].command.reason
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_reward_history_recovers_actual_amount_after_promotion_amount_change():
    """
    Проверяет восстановление истории из фактической бонусной операции:
    после сбоя записи и изменения суммы акции в истории остаётся начисленная сумма.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, repository = await _flaky_reward_loyalty(now)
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    repository.fail_next_reward = True
    with pytest.raises(RuntimeError):
        await service.get_client_loyalty(client.id, PRINCIPAL)
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100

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


async def test_reward_history_recovers_after_promotion_deactivation():
    """
    Проверяет, что история выдачи восстанавливается из бонусной операции
    даже после деактивации акции, а карточка читается без дублей.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, repository = await _flaky_reward_loyalty(now)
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    repository.fail_next_reward = True
    with pytest.raises(RuntimeError):
        await service.get_client_loyalty(client.id, PRINCIPAL)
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
    repository = PausableLoyaltyRepository()
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    repository.pause_next_read = True
    first_task = asyncio.create_task(service.get_client_loyalty(client.id, PRINCIPAL))
    await repository.entered.wait()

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
    repository.release.set()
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


async def test_foreign_loyalty_reward_payload_conflict_is_not_hidden():
    """Проверяет, что конфликт с чужой операцией по тому же ключу пробрасывается."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _ = await _memory_loyalty(now)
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    key = f"loyalty-reward:{client.id}:{promotion.id}:1"
    await clients.apply_bonus_operation(
        BonusCommand(client.id, BonusOperationKind.ADJUST, 100, "foreign", "foreign", key)
    )
    with pytest.raises(ApplicationError) as error:
        await service.get_client_loyalty(client.id, PRINCIPAL)
    assert error.value.code is ErrorCode.CONFLICT
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100
    assert len(await clients.list_bonus_operations(client.id)) == 1


async def test_conflict_without_existing_reward_operation_is_propagated():
    """Проверяет, что конфликт без существующей операции по ключу не скрывается."""
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    repository = InMemoryLoyaltyRepository()
    client_repository = InMemoryClientRepository()
    clients = ConflictingClients(client_repository, clock=clock)
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
    )
    with pytest.raises(ApplicationError) as error:
        await service.get_client_loyalty(client.id, PRINCIPAL)
    assert error.value.code is ErrorCode.CONFLICT
    assert "foreign conflict" in error.value.message
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 0
    assert await clients.list_bonus_operations(client.id) == []


async def test_fractional_seconds_are_summed_before_rounding_to_minutes():
    """
    Проверяет, что доли секунд не теряются: 29,5 с не дают минуту,
    а 29,5 с + 30,5 с дают ровно 1 минуту и выдачу при пороге 1 минута.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    service, clients, _, _ = await _memory_loyalty(now)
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
    await service.record_game_interval(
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
    await service.record_game_interval(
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
    service, clients, _, _ = await _memory_loyalty(now)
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
    await service.record_game_interval(
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(seconds=29.5),
    )
    await service.record_game_interval(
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
    service, clients, _, _ = await _memory_loyalty(now)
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=5)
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
    assert (
        await clients.get_bonus_wallet(client.id)
    ).total_cents == prefill + MAX_REWARD_CENTS + 100


async def test_audit_failure_is_atomic_and_does_not_revert_newer_edit():
    """
    Проверяет атомарность сохранения акции и аудита: при приостановленном аудите
    новая версия не видна карточке и не начисляет награду, падение аудита не
    откатывает более позднюю успешную правку, а повтор пишет ровно одно событие.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    clock = FixedClock(now)
    repository = InMemoryLoyaltyRepository()
    client_repository = InMemoryClientRepository()
    clients = ClientService(client_repository, clock=clock)
    audit = FlakyAudit(InMemoryAuditRepository())
    service = LoyaltyService(
        repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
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
    await service.record_game_interval(
        client.id, uuid.uuid4(), "cs2", start, start + datetime.timedelta(minutes=60)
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
    repository = InMemoryLoyaltyRepository()
    client_id, promotion_id, operation_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    first = LoyaltyReward(uuid.uuid4(), client_id, promotion_id, "First", 1, 100, now, operation_id)
    second = LoyaltyReward(
        uuid.uuid4(), client_id, promotion_id, "Second", 1, 100, now, operation_id
    )
    saved = await repository.save_reward(first)
    repeated = await repository.save_reward(second)
    assert saved.id == first.id
    assert repeated.id == first.id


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
    service = LoyaltyService(
        loyalty_repository,
        clients,
        client_repository,
        sessions=EmptySessionHistory(),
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
        await service.record_game_interval(
            client.id,
            first_session,
            "cs2",
            first_start,
            first_start + datetime.timedelta(hours=25),
        )
        await service.record_game_interval(
            client.id,
            first_session,
            "cs2",
            first_start,
            first_start + datetime.timedelta(hours=25),
        )
        second_start = first_start + datetime.timedelta(hours=26)
        await service.record_game_interval(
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
                    "client_loyalty_game_intervals",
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
