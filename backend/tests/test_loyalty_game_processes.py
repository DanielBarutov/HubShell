import contextlib
import dataclasses
import datetime
import json
import types
import uuid

import grpc
import pytest

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.config import Settings
from gameclub_backend.game_catalog import (
    GAME_PROCESS_NAMES,
    is_custom_game_key,
    new_custom_game_key,
)
from gameclub_backend.modules.analytics.infrastructure.game_usage import (
    GameUsage,
    GameUsageReadAdapter,
)
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.clients.infrastructure.loyalty_postgres import (
    PostgresLoyaltyGameKeyValidator,
)
from gameclub_backend.modules.clients.loyalty import (
    LoyaltyGameInterval,
    LoyaltyGameProcess,
    LoyaltyGameProcessConflict,
    LoyaltyPromotion,
    PromotionCondition,
    make_game_process,
    promotion_condition_summary,
)
from gameclub_backend.modules.eventing_v2.domain import V2Event, V2EventType
from gameclub_backend.modules.eventing_v2.infrastructure import reconciliation_postgres
from gameclub_backend.modules.eventing_v2.infrastructure.reconciliation_postgres import (
    GAME_LAUNCH_INTERVAL_FIELDS,
    PostgresV2ClientFactReconciliationRepository,
    V2ClientFactStatus,
    V2SessionChainStatus,
)
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    Session,
    SessionStatus,
)
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

pytestmark = pytest.mark.api

NOW = datetime.datetime.now(datetime.UTC)


def _process(**overrides):
    values = {
        "title": "PUBG",
        "process_name": "pubg",
        "created_at": NOW,
    }
    values.update(overrides)
    return make_game_process(**values)


def _promotion(game_key: str) -> LoyaltyPromotion:
    return LoyaltyPromotion(
        id=uuid.uuid4(),
        title="Custom game",
        starts_at=NOW - datetime.timedelta(days=1),
        ends_at=NOW + datetime.timedelta(days=1),
        condition=PromotionCondition.GAME_TIME,
        game_key=game_key,
        threshold=60,
        reward_cents=500,
        repeatable=True,
        active=True,
        created_at=NOW,
        updated_at=NOW,
    )


def test_game_catalog_and_domain_validation():
    assert set(GAME_PROCESS_NAMES) == {
        "cs2.exe",
        "dota2.exe",
        "VALORANT-Win64-Shipping.exe",
        "League of Legends.exe",
        "GTA5.exe",
        "r5apex.exe",
        "TslGame.exe",
        "Wow.exe",
    }
    key = new_custom_game_key()
    assert is_custom_game_key(key)
    assert not is_custom_game_key("pubg")
    assert not is_custom_game_key("custom-ZZZZZZZZZZZZZZZZ")

    process = _process(title="  PUBG  ", process_name="  PUBG  ")
    assert process.title == "PUBG"
    assert process.process_name == "pubg.exe"
    assert process.key == key or is_custom_game_key(process.key)
    assert process.active is True
    assert process.revision == 1
    assert process.created_at == process.updated_at == NOW

    for overrides in [
        {"title": "  "},
        {"title": "x" * 129},
        {"process_name": ""},
        {"process_name": "pubg.bat"},
        {"process_name": "a" * 126},
        {"process_name": "../pubg.exe"},
        {"process_name": "a/b.exe"},
        {"process_name": "a\\b.exe"},
        {"process_name": "a'b.exe"},
        {"process_name": 'a"b.exe'},
        {"process_name": "a*b.exe"},
        {"process_name": "a:b.exe"},
        {"process_name": "a..b.exe"},
        {"process_name": "a\x01b.exe"},
        {"process_name": "\tpubg.exe"},
        {"process_name": "\x7fpubg.exe"},
        {"process_name": "\u0085pubg.exe"},
        {"active": 1},
    ]:
        with pytest.raises(ValueError):
            _process(**overrides)
    with pytest.raises(ValueError):
        dataclasses.replace(_process(), revision=0)
    for name in ("CS2.EXE", "cs2", "VALORANT-Win64-Shipping.exe"):
        with pytest.raises(LoyaltyGameProcessConflict):
            _process(process_name=name)

    with pytest.raises(ValueError):
        LoyaltyGameProcess(
            id=uuid.uuid4(),
            key="pubg",
            title="PUBG",
            process_name="pubg.exe",
            active=True,
            created_at=NOW,
            updated_at=NOW,
        )

    interval = LoyaltyGameInterval(
        id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        game_key=key,
        started_at=NOW,
        ended_at=NOW + datetime.timedelta(minutes=10),
        confirmed_at=NOW + datetime.timedelta(minutes=10),
    )
    assert interval.game_key == key
    for bad_key in ("", "   ", "k" * 65):
        with pytest.raises(ValueError):
            LoyaltyGameInterval(
                id=uuid.uuid4(),
                client_id=uuid.uuid4(),
                session_id=uuid.uuid4(),
                game_key=bad_key,
                started_at=NOW,
                ended_at=NOW + datetime.timedelta(minutes=10),
                confirmed_at=NOW,
            )

    promotion = _promotion(key)
    assert promotion_condition_summary(promotion) == f"Время в игре {key}: 60 мин"
    assert promotion_condition_summary(promotion, {key: "PUBG"}) == "Время в игре PUBG: 60 мин"
    assert (
        promotion_condition_summary(_promotion("cs2"), {key: "PUBG"}) == "Время в игре CS2: 60 мин"
    )


async def _seed_interval(api, client_id, game_key):
    repository = api.application.state.loyalty._intervals.repository
    started_at = NOW - datetime.timedelta(minutes=30)
    ended_at = NOW - datetime.timedelta(minutes=10)
    session_id = uuid.uuid4()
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
            device_id="game-process-test",
            game_key=game_key,
            started_at=started_at,
            ended_at=ended_at,
            occurred_at=ended_at,
            confirmed_at=ended_at,
        ),
    )


async def test_processes_api_audit_promotions_and_custom_intervals(api_context):
    api = api_context
    audit = api.application.state.audit_repository

    assert (await api.client.get("/api/v1/loyalty/games", headers=api.headers)).json() == [
        {"key": "cs2", "title": "CS2"},
        {"key": "dota2", "title": "Dota 2"},
    ]

    created = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "  PUBG  ", "process_name": "  pubg  "},
        headers=api.headers,
    )
    assert created.status_code == 201
    process = created.json()
    assert is_custom_game_key(process["key"])
    assert (process["title"], process["process_name"], process["active"]) == (
        "PUBG",
        "pubg.exe",
        True,
    )
    assert process["created_at"] == process["updated_at"]
    assert [e for e in audit.events if e.action == "loyalty_process.created"] and audit.events[
        -1
    ].resource_path == (f"/api/v1/loyalty/processes/{process['id']}")
    assert audit.events[-1].status_code == 201
    assert json.loads(audit.events[-1].details) == {"key": process["key"], "active": True}

    games = await api.client.get("/api/v1/loyalty/games", headers=api.headers)
    assert games.json() == [
        {"key": "cs2", "title": "CS2"},
        {"key": "dota2", "title": "Dota 2"},
        {"key": process["key"], "title": "PUBG"},
    ]
    assert (await api.client.get("/api/v1/loyalty/processes", headers=api.headers)).json() == [
        process
    ]

    assert (
        await api.client.post(
            "/api/v1/loyalty/processes",
            json={"title": "Dup", "process_name": "PUBG.EXE"},
            headers=api.headers,
        )
    ).status_code == 409
    audit_before_rejects = len(audit.events)
    for name in ("cs2.exe", "CS2.EXE", "VALORANT-Win64-Shipping.exe"):
        assert (
            await api.client.post(
                "/api/v1/loyalty/processes",
                json={"title": "Conflict", "process_name": name},
                headers=api.headers,
            )
        ).status_code == 409
    for name in ("../evil.exe", "game.bat", "\tpubg.exe", "\u0085pubg.exe"):
        assert (
            await api.client.post(
                "/api/v1/loyalty/processes",
                json={"title": "Bad", "process_name": name},
                headers=api.headers,
            )
        ).status_code == 400
    assert len(audit.events) == audit_before_rejects
    assert (
        await api.client.put(
            f"/api/v1/loyalty/processes/{process['id']}",
            json={"active": "false"},
            headers=api.headers,
        )
    ).status_code == 422
    assert (
        await api.client.put(
            f"/api/v1/loyalty/processes/{uuid.uuid4()}",
            json={"active": False},
            headers=api.headers,
        )
    ).status_code == 404

    unchanged = await api.client.put(
        f"/api/v1/loyalty/processes/{process['id']}",
        json={"active": True},
        headers=api.headers,
    )
    assert unchanged.status_code == 200
    assert unchanged.json() == process
    assert len([e for e in audit.events if e.action == "loyalty_process.updated"]) == 0
    assert await api.application.state.loyalty.device_game_processes() == (
        (process["key"], "pubg.exe", True, 1),
    )

    disabled = await api.client.put(
        f"/api/v1/loyalty/processes/{process['id']}",
        json={"active": False},
        headers=api.headers,
    )
    assert disabled.status_code == 200
    assert disabled.json()["active"] is False
    assert [e for e in audit.events if e.action == "loyalty_process.updated"] and audit.events[
        -1
    ].status_code == 200
    assert audit.events[-1].resource_path == f"/api/v1/loyalty/processes/{process['id']}"
    assert json.loads(audit.events[-1].details) == {"key": process["key"], "active": False}
    assert (await api.client.get("/api/v1/loyalty/games", headers=api.headers)).json()[-1] == {
        "key": process["key"],
        "title": "PUBG",
    }
    assert await api.application.state.loyalty.device_game_processes() == (
        (process["key"], "pubg.exe", False, 2),
    )

    reenabled = await api.client.put(
        f"/api/v1/loyalty/processes/{process['id']}",
        json={"active": True},
        headers=api.headers,
    )
    assert reenabled.status_code == 200
    assert json.loads(audit.events[-1].details) == {"key": process["key"], "active": True}
    assert await api.application.state.loyalty.device_game_processes() == (
        (process["key"], "pubg.exe", True, 3),
    )

    future = new_custom_game_key()
    body = {
        "title": "PUBG time",
        "starts_at": (NOW - datetime.timedelta(days=1)).isoformat(),
        "ends_at": (NOW + datetime.timedelta(days=1)).isoformat(),
        "condition": "game_time",
        "game_key": future,
        "threshold": 10,
        "reward_cents": 100,
        "repeatable": True,
        "active": True,
    }
    assert (
        await api.client.post("/api/v1/loyalty/promotions", json=body, headers=api.headers)
    ).status_code == 400
    body["game_key"] = process["key"]
    promotion = await api.client.post("/api/v1/loyalty/promotions", json=body, headers=api.headers)
    assert promotion.status_code == 201
    assert [e for e in audit.events if e.action == "loyalty_promotion.created"][-1].details is None

    client = await api.application.state.clients.create("CustomGameClient")
    tasks = await api.application.state.loyalty.portal_tasks(client.id)
    assert tasks[0].condition_summary == "Время в игре PUBG: 10 мин"

    await _seed_interval(api, client.id, process["key"])
    await _seed_interval(api, client.id, "unknown-key")
    card = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert card.status_code == 200
    assert card.json()["games"] == [
        {"game_key": process["key"], "title": "PUBG", "minutes": 20},
        {"game_key": "unknown-key", "title": "unknown-key", "minutes": 20},
    ]
    assert card.json()["promotions"][0]["awarded_count"] == 2
    assert card.json()["promotions"][0]["rewarded_cents"] == 200

    overview = await api.client.get(
        "/api/v1/analytics/overview",
        params={
            "start_at": (NOW - datetime.timedelta(hours=1)).isoformat(),
            "end_at": (NOW + datetime.timedelta(hours=1)).isoformat(),
        },
        headers=api.headers,
    )
    assert overview.status_code == 200
    assert {game["game_key"]: game["game_name"] for game in overview.json()["games"]} == {
        process["key"]: "PUBG",
        "unknown-key": "unknown-key",
    }


async def test_heartbeat_exposes_all_custom_processes_with_active_and_revision():
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register("device-custom-01", "Custom PC")
    settings = Settings(jwt_secret="test-secret-with-at-least-32-bytes-long")
    tokens = JwtTokenService(settings)
    access_token, _ = tokens.issue_access_token(
        Principal(
            subject_id="device-custom-01",
            subject_type=SubjectType.DEVICE,
            roles=frozenset({"device"}),
            permissions=frozenset({"workstations.connect"}),
        )
    )
    key = new_custom_game_key()
    other_key = new_custom_game_key()

    class Provider:
        async def device_game_processes(self):
            return (
                (key, "pubg.exe", False, 3),
                (other_key, "other.exe", True, 1),
            )

    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(workstations, tokens, game_processes=Provider()), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    client = device_control_service_pb2_grpc.DeviceControlServiceStub(channel)
    try:
        response = await client.Heartbeat(
            device_control_service_pb2.DeviceHeartbeatRequest(device_id="device-custom-01"),
            metadata=(("authorization", f"Bearer {access_token}"),),
        )
        assert list(response.custom_game_processes) == [
            device_control_service_pb2.CustomGameProcess(
                game_key=key, process_name="pubg.exe", active=False, revision=3
            ),
            device_control_service_pb2.CustomGameProcess(
                game_key=other_key, process_name="other.exe", active=True, revision=1
            ),
        ]
    finally:
        await channel.close()
        await server.stop(None)


async def test_analytics_custom_names_and_reconciliation_validator():
    from gameclub_backend.modules.sessions.infrastructure.memory import (
        InMemoryGameLaunchIntervalRepository,
    )

    key = new_custom_game_key()
    base = NOW - datetime.timedelta(minutes=10)
    repo = InMemoryGameLaunchIntervalRepository()
    await repo.save(
        None,
        GameLaunchInterval(
            event_id=uuid.uuid4(),
            operation_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            device_id="device",
            game_key=key,
            started_at=base,
            ended_at=NOW,
            occurred_at=NOW,
            confirmed_at=NOW,
        ),
    )
    adapter = GameUsageReadAdapter(repo, custom_names=lambda: _async_titles(key))
    assert await adapter.club_games(base - datetime.timedelta(minutes=1), NOW) == (
        GameUsage(key, "PUBG", 600, 1),
    )
    assert (await GameUsageReadAdapter(repo).club_games(base, NOW))[0].game_name == key

    payload = {
        "game_key": key,
        "started_at": base.isoformat(),
        "ended_at": NOW.isoformat(),
        "snapshot_id": str(uuid.uuid4()),
        "snapshot_version": 1,
    }
    event = V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.GAME_LAUNCH_INTERVAL,
        producer_id="device:test",
        client_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        device_id="device",
        sequence=1,
        occurred_at=NOW,
        payload=payload,
    )
    assert set(payload) == GAME_LAUNCH_INTERVAL_FIELDS
    assert PostgresV2ClientFactReconciliationRepository._has_valid_fact_payload(event)
    unknown = V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.GAME_LAUNCH_INTERVAL,
        producer_id="device:test",
        client_id=event.client_id,
        session_id=event.session_id,
        device_id="device",
        sequence=1,
        occurred_at=NOW,
        payload={**payload, "game_key": "arbitrary.exe"},
    )
    assert not PostgresV2ClientFactReconciliationRepository._has_valid_fact_payload(unknown)

    states = await _check_key_state_and_helper(key)
    assert states == ("active", "inactive", "unknown")


async def _check_key_state_and_helper(key: str) -> tuple[str, str, str]:
    class FakeTransaction:
        def __init__(self, value: object) -> None:
            self.value = value
            self.sql = ""

        async def scalar(self, statement):
            self.sql = str(statement)
            return self.value

    validator = PostgresLoyaltyGameKeyValidator()
    active_tx, inactive_tx, unknown_tx = (
        FakeTransaction(True),
        FakeTransaction(False),
        FakeTransaction(None),
    )
    assert await validator.state(active_tx, key) == "active"
    assert "active" in active_tx.sql and "client_loyalty_game_processes" in active_tx.sql
    assert await validator.state(inactive_tx, key) == "inactive"
    assert await validator.state(unknown_tx, key) == "unknown"
    assert await validator.accepts(active_tx, key) is True
    assert await validator.accepts(inactive_tx, key) is False
    known_tx = FakeTransaction(None)
    assert await validator.state(known_tx, "cs2") == "active"
    assert await validator.state(known_tx, "arbitrary.exe") == "unknown"
    assert known_tx.sql == ""

    repo = PostgresV2ClientFactReconciliationRepository(
        lambda: None, clients=None, read_session=None
    )
    assert repo._game_key_validator is None
    assert await repo._custom_game_key_state(known_tx, "cs2") is None
    assert await repo._custom_game_key_state(known_tx, key) == "unknown"

    with_validator = PostgresV2ClientFactReconciliationRepository(
        lambda: None,
        clients=None,
        read_session=None,
        game_key_validator=validator,
    )
    return tuple(
        [
            await with_validator._custom_game_key_state(tx, key)
            for tx in (active_tx, inactive_tx, unknown_tx)
        ]
    )


@pytest.mark.parametrize(
    ("key_state", "expected_status", "expect_interval"),
    [
        ("active", V2ClientFactStatus.ACCEPTED, True),
        ("inactive", V2ClientFactStatus.ACCEPTED, False),
        ("unknown", V2ClientFactStatus.CONFLICT, False),
    ],
)
async def test_reconciliation_custom_key_states_without_interval_when_inactive(
    monkeypatch, key_state, expected_status, expect_interval
):
    """Проверяет, что inactive-факт принимается без интервала, а unknown — conflict."""
    key = new_custom_game_key()
    base = NOW - datetime.timedelta(minutes=10)
    event = V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.GAME_LAUNCH_INTERVAL,
        producer_id="device:state-test",
        client_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        device_id="device",
        sequence=1,
        occurred_at=NOW,
        payload={
            "game_key": key,
            "started_at": base.isoformat(),
            "ended_at": NOW.isoformat(),
            "snapshot_id": str(uuid.uuid4()),
            "snapshot_version": 1,
        },
    )

    class FakeSession:
        def __init__(self) -> None:
            self.executed: list[object] = []
            self.added: list[object] = []

        @contextlib.asynccontextmanager
        async def begin(self):
            yield self

        async def scalar(self, statement):
            return None

        async def execute(self, statement):
            self.executed.append(statement)

        def add(self, item):
            self.added.append(item)

    class IntervalWriter:
        def __init__(self) -> None:
            self.saved: list[GameLaunchInterval] = []

        async def save(self, _session, interval):
            self.saved.append(interval)

    class Validator:
        async def state(self, _transaction, _game_key):
            return key_state

    session = FakeSession()
    writer = IntervalWriter()

    @contextlib.asynccontextmanager
    async def fake_open_session(_engine_provider):
        yield session

    monkeypatch.setattr(reconciliation_postgres, "open_session", fake_open_session)
    repository = PostgresV2ClientFactReconciliationRepository(
        lambda: None,
        clients=None,
        read_session=_async_read_session,
        game_launch_intervals=writer,
        game_key_validator=Validator(),
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_lock",
        staticmethod(_async_noop),
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_lease_for_fact",
        staticmethod(_async_lease),
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_matches_snapshot",
        staticmethod(lambda lease, event: True),
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_next_chain",
        staticmethod(_async_next_chain),
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_save_chain",
        staticmethod(_async_noop),
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_result_event",
        staticmethod(lambda source, occurred_at: source),
    )

    result = await repository.accept(event)
    assert result.status is expected_status
    assert len(writer.saved) == (1 if expect_interval else 0)
    assert bool(session.added) is (expected_status is V2ClientFactStatus.ACCEPTED)


async def _async_noop(*_args, **_kwargs) -> None:
    return None


async def _async_read_session(_session, _session_id):
    return types.SimpleNamespace(
        started_at=NOW - datetime.timedelta(minutes=10),
        ended_at=None,
        status=SessionStatus.ACTIVE,
    )


async def _async_lease(_session, _event):
    return (types.SimpleNamespace(status="active"), False)


async def _async_next_chain(_session, _event):
    return (V2SessionChainStatus.ACCEPTED, object())


async def _async_titles(key: str):
    return {key: "PUBG"}
