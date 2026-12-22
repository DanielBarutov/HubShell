import datetime
import uuid

import pytest

from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.clients.loyalty import (
    MAX_REWARD_CENTS,
    LoyaltyPromotion,
    PromotionCondition,
)
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    Session,
    SessionStatus,
)

pytestmark = pytest.mark.api

NOW = datetime.datetime.now(datetime.UTC)


async def _seed_interval(
    api,
    client_id: uuid.UUID,
    session_id: uuid.UUID,
    game_key: str,
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
) -> None:
    repository = api.application.state.loyalty._intervals.repository
    if await repository._sessions.get(session_id) is None:
        await repository._sessions.save(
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
    await repository.save(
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


def _promotion(**overrides):
    values = {
        "id": uuid.uuid4(),
        "title": "CS2 challenge",
        "starts_at": NOW - datetime.timedelta(days=1),
        "ends_at": NOW + datetime.timedelta(days=1),
        "condition": PromotionCondition.GAME_TIME,
        "game_key": "cs2",
        "threshold": 60,
        "reward_cents": 500,
        "repeatable": True,
        "active": True,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return LoyaltyPromotion(**values)


def _body(**overrides):
    values = {
        "title": "CS2 challenge",
        "starts_at": (NOW - datetime.timedelta(days=1)).isoformat(),
        "ends_at": (NOW + datetime.timedelta(days=1)).isoformat(),
        "condition": "game_time",
        "game_key": "cs2",
        "threshold": 60,
        "reward_cents": 500,
        "repeatable": True,
        "active": True,
    }
    values.update(overrides)
    return values


def test_promotion_domain_validation():
    promotion = _promotion()
    assert promotion.status_at(NOW) == "active"
    assert promotion.status_at(NOW - datetime.timedelta(days=2)) == "upcoming"
    assert promotion.status_at(NOW + datetime.timedelta(days=2)) == "ended"
    invalid = [
        {"title": " "},
        {"starts_at": NOW, "ends_at": NOW},
        {"condition": PromotionCondition.VISITS, "game_key": "cs2"},
        {"condition": PromotionCondition.GAME_TIME, "game_key": None},
        {"game_key": "unknown"},
        {"threshold": 0},
        {"threshold": True},
        {"reward_cents": 0},
        {"reward_cents": 1.5},
        {"reward_cents": MAX_REWARD_CENTS + 1},
        {"repeatable": 1},
        {"starts_at": NOW.replace(tzinfo=None)},
    ]
    for overrides in invalid:
        with pytest.raises(ValueError):
            _promotion(**overrides)


async def test_loyalty_management_crud_validation_permissions_and_audit(api_context):
    api = api_context
    games = await api.client.get("/api/v1/loyalty/games", headers=api.headers)
    assert games.status_code == 200
    assert games.json() == [
        {"key": "cs2", "title": "CS2"},
        {"key": "dota2", "title": "Dota 2"},
    ]
    created = await api.client.post("/api/v1/loyalty/promotions", json=_body(), headers=api.headers)
    assert created.status_code == 201
    promotion = created.json()
    assert promotion["condition"] == "game_time"
    assert promotion["game_key"] == "cs2"
    assert uuid.UUID(promotion["id"])

    listed = await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [promotion["id"]]

    audit = api.application.state.audit_repository
    created_events = [e for e in audit.events if e.action == "loyalty_promotion.created"]
    assert len(created_events) == 1
    assert created_events[0].resource_path == f"/api/v1/loyalty/promotions/{promotion['id']}"
    assert created_events[0].status_code == 201
    assert created_events[0].actor_id == "dev-operator"

    same = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion['id']}",
        json=_body(),
        headers=api.headers,
    )
    assert same.status_code == 200
    assert same.json() == promotion
    assert len([e for e in audit.events if e.action == "loyalty_promotion.updated"]) == 0

    changed_body = _body(title="CS2 updated", threshold=90, repeatable=False)
    changed = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion['id']}",
        json=changed_body,
        headers=api.headers,
    )
    assert changed.status_code == 200
    assert changed.json()["title"] == "CS2 updated"
    assert changed.json()["threshold"] == 90
    assert changed.json()["repeatable"] is False
    updated_events = [e for e in audit.events if e.action == "loyalty_promotion.updated"]
    assert len(updated_events) == 1
    assert updated_events[0].status_code == 200

    assert (
        await api.client.put(
            f"/api/v1/loyalty/promotions/{uuid.uuid4()}",
            json=_body(),
            headers=api.headers,
        )
    ).status_code == 404
    assert (
        await api.client.post(
            "/api/v1/loyalty/promotions",
            json=_body(game_key=None),
            headers=api.headers,
        )
    ).status_code == 400
    assert (
        await api.client.post(
            "/api/v1/loyalty/promotions",
            json=_body(starts_at=NOW.isoformat(), ends_at=NOW.isoformat()),
            headers=api.headers,
        )
    ).status_code == 400
    assert (
        await api.client.post(
            "/api/v1/loyalty/promotions",
            json=_body(threshold=0),
            headers=api.headers,
        )
    ).status_code == 422

    settings = Settings(jwt_secret="test-secret-with-at-least-32-bytes-long")
    token, _ = JwtTokenService(settings).issue_access_token(
        Principal(
            subject_id="limited",
            subject_type=SubjectType.OPERATOR,
            roles=frozenset({"operator"}),
            permissions=frozenset({"dashboard.read"}),
        )
    )
    limited = {"Authorization": f"Bearer {token}"}
    assert (await api.client.get("/api/v1/loyalty/games", headers=limited)).status_code == 403
    assert (
        await api.client.post("/api/v1/loyalty/promotions", json=_body(), headers=limited)
    ).status_code == 403
    assert (
        await api.client.get(f"/api/v1/clients/{uuid.uuid4()}/loyalty", headers=limited)
    ).status_code == 403


async def test_cs2_progress_issues_rewards_idempotently(api_context):
    api = api_context
    clients = api.application.state.clients
    client = await clients.create("LoyaltyFox")
    starts_at = NOW - datetime.timedelta(days=3)
    ends_at = NOW + datetime.timedelta(days=1)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_body(
            starts_at=starts_at.isoformat(),
            ends_at=ends_at.isoformat(),
            threshold=1200,
            reward_cents=100,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201
    promotion_id = created.json()["id"]

    interval_start = NOW - datetime.timedelta(days=2, hours=12)
    session_id = uuid.uuid4()
    interval_end = interval_start + datetime.timedelta(hours=45)
    await _seed_interval(api, client.id, session_id, "cs2", interval_start, interval_end)
    await _seed_interval(api, client.id, session_id, "cs2", interval_start, interval_end)
    await _seed_interval(
        api,
        client.id,
        uuid.uuid4(),
        "dota2",
        interval_start,
        interval_start + datetime.timedelta(minutes=30),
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
    assert promotion["rewarded_cents"] == 200
    assert promotion["status"] == "active"
    rewards = payload["rewards"]
    assert len(rewards) == 2
    assert {reward["achievement_number"] for reward in rewards} == {1, 2}
    assert all(reward["promotion_title"] == "CS2 challenge" for reward in rewards)
    assert all(reward["reward_cents"] == 100 for reward in rewards)
    assert all(uuid.UUID(reward["bonus_operation_id"]) for reward in rewards)
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 200

    second = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert second.status_code == 200
    assert len(second.json()["rewards"]) == 2
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 200
    assert (
        await api.client.get(f"/api/v1/clients/{uuid.uuid4()}/loyalty", headers=api.headers)
    ).status_code == 404


async def test_non_repeatable_cs2_promotion_awards_once(api_context):
    api = api_context
    clients = api.application.state.clients
    client = await clients.create("LoyaltyOnceFox")
    starts_at = NOW - datetime.timedelta(days=3)
    ends_at = NOW + datetime.timedelta(days=1)
    created = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_body(
            title="CS2 once",
            starts_at=starts_at.isoformat(),
            ends_at=ends_at.isoformat(),
            threshold=1200,
            reward_cents=100,
            repeatable=False,
        ),
        headers=api.headers,
    )
    assert created.status_code == 201
    interval_start = NOW - datetime.timedelta(days=2, hours=12)
    await _seed_interval(
        api,
        client.id,
        uuid.uuid4(),
        "cs2",
        interval_start,
        interval_start + datetime.timedelta(hours=45),
    )
    response = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert response.status_code == 200
    payload = response.json()
    promotion = payload["promotions"][0]
    assert promotion["progress"] == 1200
    assert promotion["awarded_count"] == 1
    assert promotion["rewarded_cents"] == 100
    assert len(payload["rewards"]) == 1
    assert payload["rewards"][0]["reward_cents"] == 100
    assert (await clients.get_bonus_wallet(client.id)).total_cents == 100
