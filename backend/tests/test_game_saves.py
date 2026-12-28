import datetime
import json

import grpc
import pytest

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.game_saves.application.service import GameSavesService
from gameclub_backend.modules.game_saves.domain import GameSavesSettings
from gameclub_backend.modules.game_saves.infrastructure.memory import InMemoryGameSavesRepository
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

pytestmark = pytest.mark.api

OPERATOR = Principal(
    subject_id="game-saves-operator",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage"}),
)

VALID_BODY = {
    "enabled": True,
    "smb_folder": "GTA6",
    "local_path": r"C:\Games\GTA6\7952987A\saves",
    "process_names": ["GTA6.exe", "vodka-launcher.exe"],
}


def _principal(permissions: set[str]) -> Principal:
    return Principal(
        subject_id="limited-operator",
        subject_type=SubjectType.OPERATOR,
        roles=frozenset({"operator"}),
        permissions=frozenset(permissions),
    )


def test_game_saves_domain_validation():
    """Проверяет правила валидации папки шары, локального пути и имён процессов."""
    settings = GameSavesSettings(
        enabled=True,
        smb_folder="GTA6",
        local_path=r"\\nas\game-saves\GTA6\saves",
        process_names=("GTA6.exe", "vodka-launcher.exe"),
        revision=1,
        updated_at=datetime.datetime.now(datetime.UTC),
    )
    assert settings.process_names == ("GTA6.exe", "vodka-launcher.exe")

    assert GameSavesSettings(
        enabled=False, smb_folder="", local_path="", process_names=()
    ).data_equal(GameSavesSettings(False, "", "", ()))
    assert (
        GameSavesSettings(
            enabled=True, smb_folder="GTA6", local_path="/srv/games/saves", process_names=()
        ).process_names
        == ()
    )

    bad_folders = ["", "..", ".", "a/b", r"a\b", "GTA\x007", "GTA\r\n", "x" * 129]
    for folder in bad_folders:
        with pytest.raises(ValueError):
            GameSavesSettings(True, folder, "/srv/games/saves", ())
    for folder in ("GTA6", "  ", "GTA 6", "x" * 128):
        GameSavesSettings(False, folder, "", ())

    bad_paths = [
        "",
        "relative/saves",
        r"C:saves",
        "C:\\",
        r"D:/",
        "/",
        r"\\nas\game-saves",
        "\\\\nas\\game-saves\\",
        "//nas/game-saves",
    ]
    for path in bad_paths:
        with pytest.raises(ValueError):
            GameSavesSettings(True, "GTA6", path, ())
    for path in (r"C:\Games\saves", r"C:/Games/saves", "/srv/games/saves", r"\\nas\share\GTA6"):
        GameSavesSettings(False, "", path, ())

    for names in (
        ("a.exe", "A.EXE"),
        ("a b.exe",),
        (r"..\a.exe",),
        (r"dir\a.exe",),
        ("a/b.exe",),
        ("",),
        ("a\texe",),
    ):
        with pytest.raises(ValueError):
            GameSavesSettings(False, "", "", names)


async def test_game_saves_service_permissions_revision_and_audit():
    """Проверяет право settings.manage, монотонность revision и аудит сервиса."""
    audit = InMemoryAuditRepository()
    service = GameSavesService(InMemoryGameSavesRepository(audit), audit=audit)

    assert (await service.current_settings()).revision == 0
    limited = _principal({"dashboard.read"})
    with pytest.raises(ApplicationError) as error:
        await service.get_settings(limited)
    assert error.value.code is ErrorCode.PERMISSION_DENIED
    with pytest.raises(ApplicationError) as error:
        await service.update_settings(limited, **VALID_BODY)
    assert error.value.code is ErrorCode.PERMISSION_DENIED
    assert audit.events == []

    saved = await service.update_settings(OPERATOR, **VALID_BODY)
    assert saved.revision == 1
    assert saved.updated_at is not None
    assert saved.process_names == ("GTA6.exe", "vodka-launcher.exe")
    assert len(audit.events) == 1
    event = audit.events[0]
    assert event.action == "game_saves.settings_updated"
    assert event.actor_id == "game-saves-operator"
    assert event.resource_path == "/api/v1/game-saves/settings"
    assert json.loads(event.details or "") == {
        "enabled": True,
        "smb_folder": "GTA6",
        "local_path": VALID_BODY["local_path"],
        "process_names": VALID_BODY["process_names"],
    }

    unchanged = await service.update_settings(OPERATOR, **VALID_BODY)
    assert unchanged == saved
    assert len(audit.events) == 1

    disabled = await service.update_settings(OPERATOR, **{**VALID_BODY, "enabled": False})
    assert disabled.revision == 2
    assert len(audit.events) == 2
    assert json.loads(audit.events[-1].details or "")["enabled"] is False


async def test_game_saves_http_api_validation_and_audit(api_context):
    """Проверяет HTTP-настройки, коды ошибок, аудит и ответ при отсутствии строки."""
    api = api_context
    audit = api.application.state.audit_repository

    initial = await api.client.get("/api/v1/game-saves/settings", headers=api.headers)
    assert initial.status_code == 200
    assert initial.json() == {
        "enabled": False,
        "smb_folder": "",
        "local_path": "",
        "process_names": [],
        "revision": 0,
        "updated_at": None,
    }

    token_service = api.application.state.jwt_service
    limited_token, _ = token_service.issue_access_token(_principal({"dashboard.read"}))
    limited_headers = {"Authorization": f"Bearer {limited_token}"}
    assert (
        await api.client.put(
            "/api/v1/game-saves/settings", json=VALID_BODY, headers=limited_headers
        )
    ).status_code == 403
    assert (
        await api.client.get("/api/v1/game-saves/settings", headers=limited_headers)
    ).status_code == 403
    assert audit.events == []

    bad_bodies = [
        {**VALID_BODY, "smb_folder": "games/GTA6"},
        {**VALID_BODY, "local_path": "C:\\"},
        {**VALID_BODY, "process_names": ["GTA6.exe", "gta6.exe"]},
        {**VALID_BODY, "process_names": ["a.exe", ""]},
        {**VALID_BODY, "enabled": False, "local_path": "/"},
        {**VALID_BODY, "enabled": False, "smb_folder": "a\\b"},
        {**VALID_BODY, "enabled": "true"},
    ]
    for body in bad_bodies:
        response = await api.client.put(
            "/api/v1/game-saves/settings", json=body, headers=api.headers
        )
        assert response.status_code in (400, 422), body
    assert [event for event in audit.events if event.action.startswith("game_saves")] == []

    saved = await api.client.put(
        "/api/v1/game-saves/settings", json=VALID_BODY, headers=api.headers
    )
    assert saved.status_code == 200
    data = saved.json()
    assert data["enabled"] is True
    assert data["revision"] == 1
    assert data["updated_at"] is not None
    assert (await api.client.get("/api/v1/game-saves/settings", headers=api.headers)).json() == data

    events = [event for event in audit.events if event.action == "game_saves.settings_updated"]
    assert len(events) == 1
    assert events[0].status_code == 200
    assert events[0].actor_id == "dev-operator"
    assert json.loads(events[0].details or "")["process_names"] == VALID_BODY["process_names"]

    unchanged = await api.client.put(
        "/api/v1/game-saves/settings", json=VALID_BODY, headers=api.headers
    )
    assert unchanged.json() == data
    assert len([e for e in audit.events if e.action == "game_saves.settings_updated"]) == 1

    turned_off = await api.client.put(
        "/api/v1/game-saves/settings",
        json={"enabled": False, "smb_folder": "", "local_path": "", "process_names": []},
        headers=api.headers,
    )
    assert turned_off.status_code == 200
    assert turned_off.json()["revision"] == 2
    assert turned_off.json()["enabled"] is False


async def test_heartbeat_always_delivers_game_saves_settings():
    """Проверяет, что heartbeat всегда заполняет field game_saves текущими настройками."""
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register("device-saves-01", "Saves PC")
    tokens = JwtTokenService(Settings(jwt_secret="test-secret-with-at-least-32-bytes-long"))
    access_token, _ = tokens.issue_access_token(
        Principal(
            subject_id="device-saves-01",
            subject_type=SubjectType.DEVICE,
            roles=frozenset({"device"}),
            permissions=frozenset({"workstations.connect"}),
        )
    )
    service = GameSavesService(InMemoryGameSavesRepository())
    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(workstations, tokens, game_saves=service), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    client = device_control_service_pb2_grpc.DeviceControlServiceStub(channel)
    metadata = (("authorization", f"Bearer {access_token}"),)
    request = device_control_service_pb2.DeviceHeartbeatRequest(device_id="device-saves-01")
    try:
        response = await client.Heartbeat(request, metadata=metadata)
        assert response.HasField("game_saves")
        assert response.game_saves == device_control_service_pb2.GameSavesSettings(enabled=False)

        await service.update_settings(OPERATOR, **VALID_BODY)
        response = await client.Heartbeat(request, metadata=metadata)
        assert response.game_saves == device_control_service_pb2.GameSavesSettings(
            enabled=True,
            smb_folder="GTA6",
            local_path=VALID_BODY["local_path"],
            process_names=VALID_BODY["process_names"],
            revision=1,
        )
    finally:
        await channel.close()
        await server.stop(None)
