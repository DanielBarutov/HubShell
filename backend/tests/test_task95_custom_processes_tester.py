import contextlib
import datetime
import json
import types
import uuid

import grpc
import pytest

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.config import Settings
from gameclub_backend.game_catalog import is_custom_game_key, new_custom_game_key
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.clients.application.loyalty import LoyaltyService
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.loyalty_memory import (
    InMemoryLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.loyalty_postgres import (
    PostgresLoyaltyGameKeyValidator,
)
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.clients.loyalty import (
    ClientSessions,
    LoyaltyGameInterval,
    LoyaltyGameProcess,
    LoyaltyPromotion,
    PromotionCondition,
    make_game_process,
)
from gameclub_backend.modules.eventing_v2.application.reconciliation import V2ClientFactStatus
from gameclub_backend.modules.eventing_v2.domain import (
    V2Event,
    V2EventType,
    V2SessionChain,
    V2SessionChainStatus,
)
from gameclub_backend.modules.eventing_v2.infrastructure import reconciliation_postgres
from gameclub_backend.modules.eventing_v2.infrastructure.reconciliation_postgres import (
    GAME_LAUNCH_INTERVAL_FIELDS,
    PostgresV2ClientFactReconciliationRepository,
)
from gameclub_backend.modules.sessions.domain import GameLaunchInterval, Session, SessionStatus
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

pytestmark = pytest.mark.api

NOW = datetime.datetime(2026, 12, 27, 12, 0, tzinfo=datetime.UTC)
OPERATOR_PERMISSIONS = frozenset({"settings.manage", "clients.manage"})


class Clock:
    def now(self) -> datetime.datetime:
        return NOW


def _principal(permissions=OPERATOR_PERMISSIONS, subject_type=SubjectType.OPERATOR) -> Principal:
    return Principal(
        subject_id="tester-95",
        subject_type=subject_type,
        roles=frozenset({"operator"}),
        permissions=frozenset(permissions),
    )


def _promotion_body(game_key: str, **overrides) -> dict:
    body = {
        "title": "Задание TASK-95",
        "starts_at": (NOW - datetime.timedelta(days=1)).isoformat(),
        "ends_at": (NOW + datetime.timedelta(days=1)).isoformat(),
        "condition": "game_time",
        "game_key": game_key,
        "threshold": 30,
        "reward_cents": 500,
        "repeatable": False,
        "active": True,
    }
    body.update(overrides)
    return body


def _domain_promotion(game_key: str, *, threshold: int = 30, reward_cents: int = 500):
    return LoyaltyPromotion(
        id=uuid.uuid4(),
        title="Задание TASK-95",
        starts_at=NOW - datetime.timedelta(days=1),
        ends_at=NOW + datetime.timedelta(days=1),
        condition=PromotionCondition.GAME_TIME,
        game_key=game_key,
        threshold=threshold,
        reward_cents=reward_cents,
        repeatable=False,
        active=True,
        created_at=NOW,
        updated_at=NOW,
    )


def _interval(client_id, game_key, start, end):
    return LoyaltyGameInterval(
        id=uuid.uuid4(),
        client_id=client_id,
        session_id=uuid.uuid4(),
        game_key=game_key,
        started_at=start,
        ended_at=end,
        confirmed_at=end,
    )


def _auth_headers(principal: Principal) -> dict[str, str]:
    tokens = JwtTokenService(Settings(jwt_secret="test-secret-with-at-least-32-bytes-long"))
    token, _ = tokens.issue_access_token(principal)
    return {"Authorization": f"Bearer {token}"}


async def _seed_confirmed_intervals(api, client_id, game_key, spans, session_id=None):
    repository = api.application.state.loyalty._intervals.repository
    for start, end in spans:
        session_id = session_id or uuid.uuid4()
        await repository._sessions.save(
            Session(
                id=session_id,
                workstation_id=uuid.uuid4(),
                client_id=client_id,
                guest_name=None,
                status=SessionStatus.COMPLETED,
                started_at=start,
                ended_at=end,
                source="operator",
                created_by="operator",
                created_at=start,
            )
        )
        await repository.save(
            None,
            GameLaunchInterval(
                event_id=uuid.uuid4(),
                operation_id=uuid.uuid4(),
                session_id=session_id,
                client_id=client_id,
                device_id="task95-tester",
                game_key=game_key,
                started_at=start,
                ended_at=end,
                occurred_at=end,
                confirmed_at=end,
            ),
        )


async def test_process_normalizes_case_whitespace_and_accepts_cyrillic(api_context):
    """
    Проверяет, что добавление своего процесса нормализует пробелы и регистр,
    сохраняет кириллицу, выдаёт серверный ключ и пишет один аудит создания.
    """
    api = api_context
    audit = api.application.state.audit_repository
    before = len(audit.events)

    response = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "  Моя игра  ", "process_name": "  МОЯИГРА.EXE  "},
        headers=api.headers,
    )
    assert response.status_code == 201
    process = response.json()
    assert is_custom_game_key(process["key"])
    assert (process["title"], process["process_name"], process["active"]) == (
        "Моя игра",
        "мояигра.exe",
        True,
    )
    assert process["created_at"] == process["updated_at"]
    assert (await api.client.get("/api/v1/loyalty/processes", headers=api.headers)).json() == [
        process
    ]
    assert {"key": process["key"], "title": "Моя игра"} in (
        await api.client.get("/api/v1/loyalty/games", headers=api.headers)
    ).json()

    created = [
        event for event in audit.events[before:] if event.action == "loyalty_process.created"
    ]
    assert len(created) == 1
    assert created[0].resource_path == f"/api/v1/loyalty/processes/{process['id']}"
    assert created[0].status_code == 201
    assert created[0].actor_id == "dev-operator"
    assert json.loads(created[0].details) == {"key": process["key"], "active": True}


@pytest.mark.parametrize(
    "process_name",
    [
        "   ",
        "../pubg.exe",
        "a\\b.exe",
        "a/b.exe",
        "a:b.exe",
        "a|b.exe",
        "a*b.exe",
        "a?b.exe",
        "a<b.exe",
        "a>b.exe",
        'a"b.exe',
        "a'b.exe",
        "a..b.exe",
        "a\x01b.exe",
        "\tpubg.exe",
        "\x7fpubg.exe",
        "\u0085pubg.exe",
        "pubg\n.exe",
        "pubg.bat",
        "x" * 125,
    ],
)
async def test_process_rejects_unsafe_paths_and_control_characters(api_context, process_name):
    """
    Проверяет, что пути, недопустимые символы Windows-имени, неверные расширения
    и управляющие символы (включая табуляцию и DEL в начале имени) дают 400 без аудита.
    """
    api = api_context
    audit = api.application.state.audit_repository
    before = len(audit.events)

    response = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Недопустимый", "process_name": process_name},
        headers=api.headers,
    )
    assert response.status_code == 400
    assert len(audit.events) == before


@pytest.mark.parametrize(
    "process_name",
    ["CS2.EXE", "DOTA2.EXE", "VALORANT-Win64-Shipping.EXE", "  cs2  "],
)
async def test_process_conflicts_with_known_game_name_without_audit(api_context, process_name):
    """
    Проверяет, что имя процесса, совпадающее с известной игрой после нормализации,
    возвращает 409 conflict и не пишет аудит создания.
    """
    api = api_context
    audit = api.application.state.audit_repository
    before = len(audit.events)

    response = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Конфликт", "process_name": process_name},
        headers=api.headers,
    )
    assert response.status_code == 409
    assert len(audit.events) == before


async def test_duplicate_process_normalized_across_extension_is_conflict_without_audit(api_context):
    """
    Проверяет, что процесс без расширения и тот же процесс с .exe в верхнем регистре
    считаются дубликатом, возвращают 409 и не порождают событие аудита.
    """
    api = api_context
    audit = api.application.state.audit_repository
    created = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Альфа", "process_name": "  Альфа  "},
        headers=api.headers,
    )
    assert created.status_code == 201
    assert created.json()["process_name"] == "альфа.exe"
    before = len(audit.events)

    duplicate = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Другое название", "process_name": "АЛЬФА.EXE"},
        headers=api.headers,
    )
    assert duplicate.status_code == 409
    assert len(audit.events) == before


@pytest.mark.parametrize("revision", [0, -1, True, "1"])
def test_process_rejects_invalid_revision(revision):
    """
    Проверяет, что домен отклоняет нулевую, отрицательную и нецелочисленную
    ревизию процесса, а корректная ревизия starting с единицы принимается.
    """
    values = {
        "id": uuid.uuid4(),
        "key": new_custom_game_key(),
        "title": "Ревизия",
        "process_name": "revision.exe",
        "active": True,
        "created_at": NOW,
        "updated_at": NOW,
        "revision": revision,
    }
    with pytest.raises(ValueError):
        LoyaltyGameProcess(**values)
    assert LoyaltyGameProcess(**{**values, "revision": 1}).revision == 1


async def test_process_management_requires_operator_with_settings_manage(api_context):
    """
    Проверяет, что все операции со своими процессами требуют settings.manage
    и операторского субъекта; отказ не создаёт процесс и не пишет аудит.
    """
    api = api_context
    audit = api.application.state.audit_repository
    before = len(audit.events)

    limited = {"Authorization": _auth_headers(_principal({"clients.manage"}))["Authorization"]}
    assert (await api.client.get("/api/v1/loyalty/processes", headers=limited)).status_code == 403
    assert (
        await api.client.post(
            "/api/v1/loyalty/processes",
            json={"title": "Нет прав", "process_name": "nope.exe"},
            headers=limited,
        )
    ).status_code == 403

    device = _auth_headers(_principal({"settings.manage"}, SubjectType.DEVICE))
    assert (
        await api.client.post(
            "/api/v1/loyalty/processes",
            json={"title": "Не оператор", "process_name": "device.exe"},
            headers=device,
        )
    ).status_code == 403
    assert len(audit.events) == before

    service = api.application.state.loyalty
    with pytest.raises(ApplicationError) as denied:
        await service.create_process(
            _principal({"settings.manage"}, SubjectType.DEVICE),
            title="Не оператор",
            process_name="device.exe",
        )
    assert denied.value.code is ErrorCode.PERMISSION_DENIED
    assert await service.list_processes(_principal()) == []


async def test_toggle_writes_audit_only_on_actual_active_change(api_context):
    """
    Проверяет, что отключение/включение процесса пишет loyalty_process.updated
    только при реальном изменении активности и сразу меняет heartbeat-список.
    """
    api = api_context
    audit = api.application.state.audit_repository
    created = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Переключатель", "process_name": "toggle.exe"},
        headers=api.headers,
    )
    process_id = created.json()["id"]
    assert await api.application.state.loyalty.device_game_processes() == (
        (created.json()["key"], "toggle.exe", True, 1),
    )
    before = len(audit.events)

    repeated = await api.client.put(
        f"/api/v1/loyalty/processes/{process_id}",
        json={"active": True},
        headers=api.headers,
    )
    assert repeated.status_code == 200
    assert repeated.json() == created.json()
    assert len(audit.events) == before

    for active, revision in ((False, 2), (False, 2), (True, 3)):
        response = await api.client.put(
            f"/api/v1/loyalty/processes/{process_id}",
            json={"active": active},
            headers=api.headers,
        )
        assert response.status_code == 200
        assert response.json()["active"] is active
        assert (await api.application.state.loyalty.device_game_processes()) == (
            (created.json()["key"], "toggle.exe", active, revision),
        )

    updates = [
        event for event in audit.events[before:] if event.action == "loyalty_process.updated"
    ]
    assert len(updates) == 2
    assert all(
        event.resource_path == f"/api/v1/loyalty/processes/{process_id}"
        and event.status_code == 200
        and event.actor_id == "dev-operator"
        for event in updates
    )
    assert [json.loads(event.details) for event in updates] == [
        {"key": created.json()["key"], "active": False},
        {"key": created.json()["key"], "active": True},
    ]


@pytest.mark.parametrize(
    "game_key",
    [
        "",
        "custom-",
        "custom-ZZZZZZZZZZZZZZZZ",
        "CUSTOM-0123456789ABCDEF",
        "pubg.exe",
        "arbitrary",
    ],
)
async def test_promotion_rejects_unknown_game_key(api_context, game_key):
    """
    Проверяет, что пустой, произвольный и синтаксически неверный game_key
    задания отклоняется сервером с 400 и не создаёт задание.
    """
    api = api_context
    before = len((await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)).json())

    response = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(game_key),
        headers=api.headers,
    )
    assert response.status_code == 400
    assert (
        len((await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)).json())
        == before
    )


async def test_promotion_accepts_existing_custom_key_even_when_process_disabled(api_context):
    """
    Проверяет, что ключ существующего своего процесса (включая отключённый)
    принимается при создании и редактировании задания, а несуществующий
    custom-ключ отклоняется и при редактировании.
    """
    api = api_context
    created = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Отключённая игра", "process_name": "offline.exe"},
        headers=api.headers,
    )
    key = created.json()["key"]
    disabled = await api.client.put(
        f"/api/v1/loyalty/processes/{created.json()['id']}",
        json={"active": False},
        headers=api.headers,
    )
    assert disabled.status_code == 200
    assert {"key": key, "title": "Отключённая игра"} in (
        await api.client.get("/api/v1/loyalty/games", headers=api.headers)
    ).json()

    promotion = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(key),
        headers=api.headers,
    )
    assert promotion.status_code == 201
    assert promotion.json()["game_key"] == key

    unknown = new_custom_game_key()
    rejected = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion.json()['id']}",
        json=_promotion_body(unknown, threshold=45),
        headers=api.headers,
    )
    assert rejected.status_code == 400
    assert (await api.client.get("/api/v1/loyalty/promotions", headers=api.headers)).json()[0][
        "threshold"
    ] == 30

    edited = await api.client.put(
        f"/api/v1/loyalty/promotions/{promotion.json()['id']}",
        json=_promotion_body(key, threshold=45),
        headers=api.headers,
    )
    assert edited.status_code == 200
    assert edited.json()["game_key"] == key
    assert edited.json()["threshold"] == 45


async def test_custom_promotion_uses_same_merged_live_and_completed_rules():
    """
    Проверяет, что задание по своему процессу объединяет перекрывающиеся
    подтверждённые интервалы, не удваивает live-прогресс и выдаёт награду
    только по подтверждённым интервалам, как для известной игры.
    """
    client_repo = InMemoryClientRepository()
    clients = ClientService(client_repo, clock=Clock())
    repository = InMemoryLoyaltyRepository(client_repo)
    audit = InMemoryAuditRepository()
    client = await clients.create("CustomRulesClient")

    keys = {}
    for title, name in (("Игра A", "a.exe"), ("Игра B", "b.exe")):
        process = await repository.save_game_process_with_audit(
            make_game_process(title=title, process_name=name, created_at=NOW), None, None
        )
        keys[title] = process.key
    key_a, key_b = keys["Игра A"], keys["Игра B"]
    promotion = await repository.save_promotion_with_audit(_domain_promotion(key_a), None, None)

    base = NOW - datetime.timedelta(hours=1)
    completed = [
        _interval(client.id, key_a, base, base + datetime.timedelta(minutes=20)),
        _interval(
            client.id,
            key_a,
            base + datetime.timedelta(minutes=10),
            base + datetime.timedelta(minutes=30),
        ),
        _interval(client.id, key_b, base, base + datetime.timedelta(minutes=50)),
    ]
    live = completed + [
        _interval(
            client.id,
            key_a,
            base + datetime.timedelta(minutes=30),
            base + datetime.timedelta(minutes=40),
        )
    ]

    class IntervalReader:
        async def read_game_intervals(self, client_id, start_at, end_at):
            return completed

        async def read_live_game_intervals(self, client_id, start_at, end_at):
            return live

        async def read_game_intervals_all(self, client_id):
            return live

    class EmptySessions:
        async def read_client_sessions(self, client_id, start_at, end_at):
            return ClientSessions([], [])

    service = LoyaltyService(
        repository, clients, client_repo, EmptySessions(), IntervalReader(), Clock(), audit
    )
    loyalty = await service.get_client_loyalty(client.id, _principal({"clients.manage"}))
    progress = next(item for item in loyalty.promotions if item.promotion.id == promotion.id)
    assert progress.progress == 30
    assert progress.awarded_count == 1
    assert progress.rewarded_cents == 500

    summaries = {game.game_key: game for game in loyalty.games}
    assert summaries[key_a].title == "Игра A" and summaries[key_a].minutes == 40
    assert summaries[key_b].title == "Игра B" and summaries[key_b].minutes == 50

    tasks = await service.portal_tasks(client.id)
    assert tasks[0].condition_summary == "Время в игре Игра A: 30 мин"

    # Повторная оценка при той же истории не выдаёт вторую награду.
    loyalty_again = await service.get_client_loyalty(client.id, _principal({"clients.manage"}))
    assert loyalty_again.promotions[0].awarded_count == 1
    assert loyalty_again.promotions[0].rewarded_cents == 500


async def test_custom_interval_visible_in_client_card_and_analytics_with_title(api_context):
    """
    Проверяет, что подтверждённый интервал своего процесса виден в карточке
    клиента и аналитике с названием, перекрытия не удваивают время,
    неизвестный ключ не превращается в ноль, а известная игра работает.
    """
    api = api_context
    created = await api.client.post(
        "/api/v1/loyalty/processes",
        json={"title": "Танки", "process_name": "tanks.exe"},
        headers=api.headers,
    )
    key = created.json()["key"]
    promotion = await api.client.post(
        "/api/v1/loyalty/promotions",
        json=_promotion_body(key, threshold=20),
        headers=api.headers,
    )
    assert promotion.status_code == 201
    client = await api.application.state.clients.create("CardAnalyticsClient")

    start = NOW - datetime.timedelta(minutes=40)
    middle = NOW - datetime.timedelta(minutes=30)
    end = NOW - datetime.timedelta(minutes=20)
    await _seed_confirmed_intervals(
        api,
        client.id,
        key,
        [(start, middle), (middle - datetime.timedelta(minutes=5), end)],
        session_id=uuid.uuid4(),
    )
    await _seed_confirmed_intervals(api, client.id, "cs2", [(start, middle)])
    await _seed_confirmed_intervals(api, client.id, "unlisted-key", [(start, middle)])

    card = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert card.status_code == 200
    games = {game["game_key"]: game for game in card.json()["games"]}
    assert games[key] == {"game_key": key, "title": "Танки", "minutes": 20}
    assert games["cs2"] == {"game_key": "cs2", "title": "CS2", "minutes": 10}
    assert games["unlisted-key"] == {
        "game_key": "unlisted-key",
        "title": "unlisted-key",
        "minutes": 10,
    }
    custom_progress = next(
        item for item in card.json()["promotions"] if item["id"] == promotion.json()["id"]
    )
    assert custom_progress["awarded_count"] == 1
    assert custom_progress["rewarded_cents"] == 500

    overview = await api.client.get(
        "/api/v1/analytics/overview",
        params={
            "start_at": (start - datetime.timedelta(minutes=1)).isoformat(),
            "end_at": (end + datetime.timedelta(minutes=1)).isoformat(),
        },
        headers=api.headers,
    )
    assert overview.status_code == 200
    analytics_games = {game["game_key"]: game for game in overview.json()["games"]}
    assert analytics_games[key]["game_name"] == "Танки"
    assert analytics_games[key]["played_seconds"] == 1200
    assert analytics_games["cs2"]["game_name"] == "CS2"
    assert analytics_games["unlisted-key"]["game_name"] == "unlisted-key"


async def test_heartbeat_delivers_all_custom_processes_with_active_and_revision():
    """
    Проверяет через реальный gRPC heartbeat, что отдаются все свои процессы
    с флагом active и монотонной revision: отключение/включение обновляет
    записи без рестарта, а без своих процессов список пуст.
    """
    client_repo = InMemoryClientRepository()
    clients = ClientService(client_repo, clock=Clock())
    loyalty_repo = InMemoryLoyaltyRepository(client_repo)
    loyalty = LoyaltyService(
        loyalty_repo, clients, client_repo, None, None, Clock(), InMemoryAuditRepository()
    )
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register("device-task95", "TASK-95 PC")
    settings = Settings(jwt_secret="test-secret-with-at-least-32-bytes-long")
    tokens = JwtTokenService(settings)
    access_token, _ = tokens.issue_access_token(
        Principal(
            subject_id="device-task95",
            subject_type=SubjectType.DEVICE,
            roles=frozenset({"device"}),
            permissions=frozenset({"workstations.connect"}),
        )
    )

    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(workstations, tokens, game_processes=loyalty), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    stub = device_control_service_pb2_grpc.DeviceControlServiceStub(channel)
    metadata = (("authorization", f"Bearer {access_token}"),)

    async def heartbeat_processes():
        response = await stub.Heartbeat(
            device_control_service_pb2.DeviceHeartbeatRequest(device_id="device-task95"),
            metadata=metadata,
        )
        return sorted(
            (
                (item.game_key, item.process_name, item.active, item.revision)
                for item in response.custom_game_processes
            ),
            key=lambda row: row[0],
        )

    try:
        assert await heartbeat_processes() == []

        first = await loyalty.create_process(_principal(), title="Первая", process_name="First.EXE")
        second = await loyalty.create_process(_principal(), title="Вторая", process_name="second")
        assert await heartbeat_processes() == sorted(
            [(first.key, "first.exe", True, 1), (second.key, "second.exe", True, 1)],
            key=lambda row: row[0],
        )

        await loyalty.update_process(first.id, _principal(), active=False)
        assert await heartbeat_processes() == sorted(
            [(first.key, "first.exe", False, 2), (second.key, "second.exe", True, 1)],
            key=lambda row: row[0],
        )

        await loyalty.update_process(second.id, _principal(), active=False)
        assert await heartbeat_processes() == sorted(
            [(first.key, "first.exe", False, 2), (second.key, "second.exe", False, 2)],
            key=lambda row: row[0],
        )

        await loyalty.update_process(first.id, _principal(), active=True)
        assert await heartbeat_processes() == sorted(
            [(first.key, "first.exe", True, 3), (second.key, "second.exe", False, 2)],
            key=lambda row: row[0],
        )

        # Известная игра по-прежнему принимается в задании параллельно со своим процессом.
        await loyalty.create_promotion(
            _principal(),
            title="Известная игра",
            starts_at=NOW - datetime.timedelta(days=1),
            ends_at=NOW + datetime.timedelta(days=1),
            condition=PromotionCondition.GAME_TIME,
            game_key="cs2",
            threshold=30,
            reward_cents=100,
            repeatable=False,
            active=True,
        )
        assert await heartbeat_processes() == sorted(
            [(first.key, "first.exe", True, 3), (second.key, "second.exe", False, 2)],
            key=lambda row: row[0],
        )
    finally:
        await channel.close()
        await server.stop(None)


def _launch_event(game_key: str, **payload_overrides) -> V2Event:
    payload = {
        "game_key": game_key,
        "started_at": (NOW - datetime.timedelta(minutes=10)).isoformat(),
        "ended_at": NOW.isoformat(),
        "snapshot_id": str(uuid.uuid4()),
        "snapshot_version": 1,
    }
    payload.update(payload_overrides)
    return V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.GAME_LAUNCH_INTERVAL,
        producer_id="device:task95",
        client_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        device_id="device-task95",
        sequence=1,
        occurred_at=NOW,
        payload=payload,
    )


@pytest.mark.parametrize(
    "game_key",
    ["", "custom-", "custom-ZZZZZZZZZZZZZZZZ", "CUSTOM-0123456789ABCDEF", "pubg.exe", "unknown"],
)
def test_v2_game_launch_interval_payload_rejects_unknown_and_malformed_keys(game_key):
    """
    Проверяет, что структурная проверка V2-факта game_launch_interval
    отклоняет неизвестный, пустой и неверно отформатированный game_key.
    """
    event = _launch_event(game_key)
    assert set(json.loads(event.payload_json)) == GAME_LAUNCH_INTERVAL_FIELDS
    assert not PostgresV2ClientFactReconciliationRepository._has_valid_fact_payload(event)


def test_v2_game_launch_interval_payload_accepts_known_and_custom_keys():
    """
    Проверяет, что известная игра и корректный ключ своего процесса проходят
    структурную проверку payload, а битые временные границы и поля — нет.
    """
    repository = PostgresV2ClientFactReconciliationRepository
    assert repository._has_valid_fact_payload(_launch_event("cs2"))
    assert repository._has_valid_fact_payload(_launch_event(new_custom_game_key()))

    assert not repository._has_valid_fact_payload(_launch_event("cs2", extra=1))
    assert not repository._has_valid_fact_payload(
        _launch_event("cs2", started_at=NOW.replace(tzinfo=None).isoformat())
    )
    assert not repository._has_valid_fact_payload(
        _launch_event("cs2", started_at=NOW.isoformat(), ended_at=NOW.isoformat())
    )


async def test_reconciliation_validator_reports_active_inactive_and_unknown_states():
    """
    Проверяет, что валидатор различает active/inactive/unknown состояния своего
    ключа в транзакции факта, а известную игру не проверяет через таблицу процессов.
    """
    key = new_custom_game_key()

    class Transaction:
        def __init__(self, active: bool | None) -> None:
            self.active = active
            self.statements: list[str] = []

        async def scalar(self, statement):
            self.statements.append(str(statement))
            return self.active

    validator = PostgresLoyaltyGameKeyValidator()
    active_tx, inactive_tx, unknown_tx = Transaction(True), Transaction(False), Transaction(None)
    assert await validator.state(active_tx, key) == "active"
    assert await validator.accepts(active_tx, key) is True
    assert await validator.state(inactive_tx, key) == "inactive"
    assert await validator.accepts(inactive_tx, key) is False
    assert await validator.state(unknown_tx, key) == "unknown"
    assert await validator.accepts(unknown_tx, key) is False
    assert all(
        "client_loyalty_game_processes" in tx.statements[0]
        for tx in (active_tx, inactive_tx, unknown_tx)
    )

    known_tx = Transaction(None)
    assert await validator.state(known_tx, "cs2") == "active"
    assert await validator.accepts(known_tx, "cs2") is True
    malformed_tx = Transaction(True)
    assert await validator.state(malformed_tx, "custom-invalid") == "unknown"
    assert await validator.accepts(malformed_tx, "custom-invalid") is False
    assert known_tx.statements == [] and malformed_tx.statements == []

    repository = PostgresV2ClientFactReconciliationRepository(
        lambda: None, clients=None, read_session=None, game_key_validator=validator
    )
    assert await repository._custom_game_key_state(active_tx, key) == "active"
    assert await repository._custom_game_key_state(inactive_tx, key) == "inactive"
    assert await repository._custom_game_key_state(unknown_tx, key) == "unknown"
    assert await repository._custom_game_key_state(known_tx, "cs2") is None


async def test_inactive_custom_key_accepts_fact_without_interval_and_keeps_chain(monkeypatch):
    """
    Проверяет на фейковой транзакции, что отключённый свой ключ подтверждает факт
    game_launch_interval без сохранения интервала и не рвёт hash-цепочку,
    а неизвестный свой ключ даёт conflict до продолжения цепочки.
    """
    active_key, inactive_key, unknown_key = (
        new_custom_game_key(),
        new_custom_game_key(),
        new_custom_game_key(),
    )
    client_id, session_id, snapshot_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    base = NOW - datetime.timedelta(minutes=10)
    lease = types.SimpleNamespace(snapshot_id=snapshot_id, snapshot_version=1, status="active")

    def make_event(sequence, previous_hash, game_key):
        return V2Event.create(
            operation_id=uuid.uuid4(),
            event_type=V2EventType.GAME_LAUNCH_INTERVAL,
            producer_id="device:task95-chain",
            client_id=client_id,
            session_id=session_id,
            device_id="device-task95",
            sequence=sequence,
            previous_hash=previous_hash,
            occurred_at=NOW,
            payload={
                "game_key": game_key,
                "started_at": base.isoformat(),
                "ended_at": NOW.isoformat(),
                "snapshot_id": str(snapshot_id),
                "snapshot_version": 1,
            },
        )

    first = make_event(1, None, inactive_key)
    second = make_event(2, first.payload_hash, active_key)
    unknown = make_event(3, second.payload_hash, unknown_key)

    class FakeSession:
        def __init__(self, active: bool | None) -> None:
            self.active = active
            self.executed: list[object] = []
            self.added: list[object] = []

        @contextlib.asynccontextmanager
        async def begin(self):
            yield self

        async def scalar(self, statement):
            if "client_loyalty_game_processes" in str(statement):
                return self.active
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

    class StateValidator:
        def __init__(self, session: FakeSession) -> None:
            self.session = session

        async def state(self, _transaction, game_key) -> str:
            return await PostgresLoyaltyGameKeyValidator().state(self.session, game_key)

    fake_session = FakeSession(False)
    writer = IntervalWriter()
    chain_state: list[V2SessionChain | None] = [None]

    @contextlib.asynccontextmanager
    async def fake_open_session(_engine_provider):
        yield fake_session

    async def next_chain(_session, event):
        stored = chain_state[0]
        if stored is None:
            return V2SessionChainStatus.ACCEPTED, V2SessionChain.from_first_event(event)
        return stored.accept(event)

    async def save_chain(_session, chain):
        chain_state[0] = chain

    async def lease_for_fact(_session, _event):
        return lease, False

    async def read_session(_session, _session_id):
        return types.SimpleNamespace(
            started_at=base,
            ended_at=None,
            status=SessionStatus.ACTIVE,
        )

    monkeypatch.setattr(reconciliation_postgres, "open_session", fake_open_session)
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository, "_next_chain", staticmethod(next_chain)
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository, "_save_chain", staticmethod(save_chain)
    )
    monkeypatch.setattr(
        PostgresV2ClientFactReconciliationRepository,
        "_lease_for_fact",
        staticmethod(lease_for_fact),
    )

    repository = PostgresV2ClientFactReconciliationRepository(
        lambda: None,
        clients=None,
        read_session=read_session,
        game_launch_intervals=writer,
        game_key_validator=StateValidator(fake_session),
    )

    inactive_result = await repository.accept(first)
    assert inactive_result.status is V2ClientFactStatus.ACCEPTED
    assert writer.saved == []
    assert chain_state[0] is not None and chain_state[0].last_sequence == 1

    fake_session.active = True
    active_result = await repository.accept(second)
    assert active_result.status is V2ClientFactStatus.ACCEPTED
    assert [interval.game_key for interval in writer.saved] == [active_key]
    assert chain_state[0] is not None and chain_state[0].last_sequence == 2

    fake_session.active = None
    unknown_result = await repository.accept(unknown)
    assert unknown_result.status is V2ClientFactStatus.CONFLICT
    assert len(writer.saved) == 1
    assert chain_state[0] is not None and chain_state[0].last_sequence == 2
