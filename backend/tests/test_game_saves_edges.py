import datetime
import json

import grpc
import pytest

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.game_saves.domain import GameSavesSettings
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

pytestmark = pytest.mark.api

URL = "/api/v1/game-saves/settings"
AUDIT_ACTION = "game_saves.settings_updated"
RESPONSE_KEYS = {
    "enabled",
    "smb_folder",
    "local_path",
    "process_names",
    "revision",
    "updated_at",
}
BODY = {
    "enabled": True,
    "smb_folder": "GTA6",
    "local_path": r"C:\Games\Saves",
    "process_names": ["GTA6.exe"],
}
SECRET_MARKERS = ("password", "token", "secret", "credential", "api_key")


def _audit_events(api):
    return [
        event
        for event in api.application.state.audit_repository.events
        if event.action == AUDIT_ACTION
    ]


def _headers_for(api, principal: Principal) -> dict[str, str]:
    token, _ = api.application.state.jwt_service.issue_access_token(principal)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("method", ["get", "put"])
async def test_settings_require_jwt(api_context, method):
    """Проверяет, что GET и PUT настроек без JWT отклоняются с 401 без аудита."""
    response = await getattr(api_context.client, method)(
        URL, **({"json": BODY} if method == "put" else {})
    )
    assert response.status_code == 401
    assert _audit_events(api_context) == []


@pytest.mark.parametrize("subject_type", [SubjectType.CLIENT, SubjectType.DEVICE])
async def test_settings_deny_non_operator_with_manage_permission(api_context, subject_type):
    """Проверяет, что право settings.manage не даёт не-оператору доступа к настройкам."""
    principal = Principal(
        subject_id="non-operator",
        subject_type=subject_type,
        roles=frozenset(),
        permissions=frozenset({"settings.manage"}),
    )
    headers = _headers_for(api_context, principal)
    assert (await api_context.client.get(URL, headers=headers)).status_code == 403
    assert (await api_context.client.put(URL, json=BODY, headers=headers)).status_code == 403
    assert _audit_events(api_context) == []


@pytest.mark.parametrize(
    "bad_path",
    ["C:\\", "C:/", "/", r"\\nas\share", "//nas/share", r"D:/"],
)
async def test_local_path_roots_and_unc_roots_rejected(api_context, bad_path):
    """Проверяет, что корни диска, ФС и UNC-шары отклоняются при сохранении настроек."""
    response = await api_context.client.put(
        URL, json={**BODY, "local_path": bad_path}, headers=api_context.headers
    )
    assert response.status_code in (400, 422)
    assert _audit_events(api_context) == []


@pytest.mark.parametrize("path", [r"C:\Games\Saves", "C:/Games/Saves", "/tmp/saves"])
async def test_valid_absolute_local_paths_accepted(api_context, path):
    """Проверяет, что абсолютные пути Windows и POSIX ниже корня сохраняются без ошибок."""
    response = await api_context.client.put(
        URL, json={**BODY, "local_path": path}, headers=api_context.headers
    )
    assert response.status_code == 200
    assert response.json()["local_path"] == path
    assert GameSavesSettings(True, "GTA6", path, ("GTA6.exe",))


@pytest.mark.parametrize("bad_folder", ["games/GTA6", r"games\GTA6", "..", "a..b"])
async def test_smb_folder_separators_and_traversal_rejected(api_context, bad_folder):
    """Проверяет, что smb_folder отклоняет разделители путей и обход каталогов."""
    response = await api_context.client.put(
        URL, json={**BODY, "smb_folder": bad_folder}, headers=api_context.headers
    )
    assert response.status_code in (400, 422)
    assert _audit_events(api_context) == []


@pytest.mark.parametrize(
    "bad_names",
    [
        ["GTA6.exe", "gta6.exe"],
        ["GTA6.exe", "GTA6.exe"],
        ["GTA6 .exe"],
        ["GTA6\texe"],
        [r"dir\GTA6.exe"],
        ["dir/GTA6.exe"],
        [""],
    ],
)
async def test_process_names_reject_separators_spaces_and_duplicates(api_context, bad_names):
    """Проверяет, что имена процессов отклоняют разделители, пробелы и дубликаты."""
    response = await api_context.client.put(
        URL, json={**BODY, "process_names": bad_names}, headers=api_context.headers
    )
    assert response.status_code in (400, 422)
    assert _audit_events(api_context) == []


@pytest.mark.parametrize("names", [["GTA6.exe"], []])
async def test_process_names_accept_exe_and_empty_list(api_context, names):
    """Проверяет, что допустимы PROCESS.exe и пустой список процессов."""
    response = await api_context.client.put(
        URL, json={**BODY, "process_names": names}, headers=api_context.headers
    )
    assert response.status_code == 200
    assert response.json()["process_names"] == names


async def test_disabled_settings_still_validate_filled_fields(api_context):
    """Проверяет, что при enabled=false заполненные поля всё равно проходят валидацию."""
    for overrides in (
        {"smb_folder": "a/b"},
        {"local_path": "C:\\"},
        {"process_names": ["a.exe", "A.EXE"]},
    ):
        response = await api_context.client.put(
            URL, json={**BODY, "enabled": False, **overrides}, headers=api_context.headers
        )
        assert response.status_code in (400, 422), overrides
    assert _audit_events(api_context) == []

    filled = {**BODY, "enabled": False}
    response = await api_context.client.put(URL, json=filled, headers=api_context.headers)
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    assert response.json()["smb_folder"] == filled["smb_folder"]
    assert response.json()["local_path"] == filled["local_path"]


async def test_put_revision_audit_and_idempotent_repeat(api_context):
    """Проверяет рост revision и аудит при изменении и отсутствие новых записей при повторе."""
    first = await api_context.client.put(URL, json=BODY, headers=api_context.headers)
    assert first.status_code == 200
    assert first.json()["revision"] == 1
    assert len(_audit_events(api_context)) == 1

    repeat = await api_context.client.put(URL, json=BODY, headers=api_context.headers)
    assert repeat.json() == first.json()
    assert len(_audit_events(api_context)) == 1

    changed_body = {
        **BODY,
        "smb_folder": "GTA5",
        "local_path": "/tmp/saves",
        "process_names": ["gta5.exe"],
    }
    changed = await api_context.client.put(URL, json=changed_body, headers=api_context.headers)
    assert changed.status_code == 200
    data = changed.json()
    assert data["revision"] == 2
    assert (data["smb_folder"], data["local_path"], data["process_names"]) == (
        "GTA5",
        "/tmp/saves",
        ["gta5.exe"],
    )
    events = _audit_events(api_context)
    assert len(events) == 2
    assert events[1].actor_id == "dev-operator"
    assert events[1].status_code == 200
    assert json.loads(events[1].details or "") == {
        "enabled": True,
        "smb_folder": "GTA5",
        "local_path": "/tmp/saves",
        "process_names": ["gta5.exe"],
    }
    await api_context.client.put(URL, json=changed_body, headers=api_context.headers)
    assert len(_audit_events(api_context)) == 2


async def test_settings_response_fields_and_iso_updated_at(api_context):
    """Проверяет точный набор полей, отсутствие секретов и ISO 8601 для updated_at."""
    initial = await api_context.client.get(URL, headers=api_context.headers)
    assert set(initial.json()) == RESPONSE_KEYS
    assert initial.json()["updated_at"] is None

    saved = await api_context.client.put(URL, json=BODY, headers=api_context.headers)
    assert set(saved.json()) == RESPONSE_KEYS
    raw = saved.json()["updated_at"]
    assert isinstance(raw, str)
    parsed = datetime.datetime.fromisoformat(raw)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == datetime.timedelta(0)
    assert (
        set((await api_context.client.get(URL, headers=api_context.headers)).json())
        == RESPONSE_KEYS
    )
    for response in (initial, saved):
        assert not any(marker in response.text.lower() for marker in SECRET_MARKERS)


async def test_heartbeat_delivers_settings_saved_via_http(api_context):
    """Проверяет, что heartbeat отдаёт настройки, сохранённые через HTTP API."""
    saved = await api_context.client.put(URL, json=BODY, headers=api_context.headers)
    assert saved.status_code == 200
    expected = saved.json()

    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register("device-saves-edge", "Saves PC")
    device = Principal(
        subject_id="device-saves-edge",
        subject_type=SubjectType.DEVICE,
        roles=frozenset({"device"}),
        permissions=frozenset({"workstations.connect"}),
    )
    headers = _headers_for(api_context, device)
    service = api_context.application.state.game_saves
    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(
            workstations, api_context.application.state.jwt_service, game_saves=service
        ),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    client = device_control_service_pb2_grpc.DeviceControlServiceStub(channel)
    try:
        response = await client.Heartbeat(
            device_control_service_pb2.DeviceHeartbeatRequest(device_id="device-saves-edge"),
            metadata=(("authorization", headers["Authorization"]),),
        )
        assert response.HasField("game_saves")
        assert response.game_saves == device_control_service_pb2.GameSavesSettings(
            enabled=expected["enabled"],
            smb_folder=expected["smb_folder"],
            local_path=expected["local_path"],
            process_names=expected["process_names"],
            revision=expected["revision"],
        )
    finally:
        await channel.close()
        await server.stop(None)
