import datetime
import io

import grpc
import pytest
from PIL import Image
from qrcode.exceptions import DataOverflowError

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
)
from gameclub_backend.modules.post_login_notification.domain import (
    PostLoginNotificationSettings,
    from_stored,
)
from gameclub_backend.modules.post_login_notification.infrastructure.memory import (
    InMemoryPostLoginNotificationRepository,
)
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

pytestmark = pytest.mark.api

URL = "/api/v1/post-login-notification/settings"
AUDIT_ACTION = "post_login_notification.settings_updated"
OPERATOR = Principal(
    subject_id="notification-operator",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage"}),
)
VALID = {
    "enabled": True,
    "account_text": "Добро пожаловать",
    "guest_text": "Бонусы после входа",
    "qr_url": "https://example.com/club?ref=login",
}


def _audit_events(api):
    return [
        event
        for event in api.application.state.audit_repository.events
        if event.action == AUDIT_ACTION
    ]


async def _heartbeat(api, device_id: str, service=None):
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register(device_id, "Regression PC")
    device = Principal(
        device_id, SubjectType.DEVICE, frozenset({"device"}), frozenset({"workstations.connect"})
    )
    token, _ = api.application.state.jwt_service.issue_access_token(device)
    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(
            workstations,
            api.application.state.jwt_service,
            post_login_notification=service or api.application.state.post_login_notification,
        ),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    try:
        client = device_control_service_pb2_grpc.DeviceControlServiceStub(channel)
        return await client.Heartbeat(
            device_control_service_pb2.DeviceHeartbeatRequest(device_id=device_id),
            metadata=(("authorization", f"Bearer {token}"),),
        )
    finally:
        await channel.close()
        await server.stop(None)


async def test_multibyte_qr_url_byte_limit_and_heartbeat(api_context):
    """Проверяет предел 1024 байт UTF-8 и успешный heartbeat на границе."""
    prefix = "https://example.com/"
    too_many_bytes = {**VALID, "qr_url": prefix + "а" * 503}
    assert len(too_many_bytes["qr_url"]) <= 1024
    assert len(too_many_bytes["qr_url"].encode("utf-8")) > 1024
    response = await api_context.client.put(URL, json=too_many_bytes, headers=api_context.headers)
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_argument"
    assert (await api_context.client.get(URL, headers=api_context.headers)).json()["revision"] == 0
    assert _audit_events(api_context) == []

    boundary_url = prefix + "а" * 502
    assert len(boundary_url.encode("utf-8")) == 1024
    saved = await api_context.client.put(
        URL, json={**VALID, "qr_url": boundary_url}, headers=api_context.headers
    )
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    notification = (
        await _heartbeat(api_context, "device-multibyte-boundary")
    ).post_login_notification
    assert notification.enabled is True and notification.revision == 1
    if notification.account_qr_png:
        with Image.open(io.BytesIO(notification.account_qr_png)) as image:
            assert image.format == "PNG"
            image.verify()


async def test_qr_encoding_failure_returns_empty_png_without_heartbeat_error(
    api_context, monkeypatch
):
    """Проверяет, что ошибка кодирования QR не роняет heartbeat."""
    saved = await api_context.client.put(URL, json=VALID, headers=api_context.headers)
    assert saved.status_code == 200

    def fail(*args, **kwargs):
        del args, kwargs
        raise DataOverflowError("simulated overflow")

    monkeypatch.setattr(
        "gameclub_backend.modules.post_login_notification.application.service.qrcode.QRCode",
        fail,
    )
    response = await _heartbeat(api_context, "device-qr-overflow")
    notification = response.post_login_notification
    assert notification.enabled is True
    assert notification.revision == saved.json()["revision"]
    assert notification.account_qr_png == b""


async def test_qr_url_without_hostname_rejected(api_context):
    """Проверяет отклонение ссылок с пустым хостом и отсутствие аудита."""
    for bad_url in ("https://:443/path", "https://user@:443/path", "http://:80"):
        response = await api_context.client.put(
            URL, json={**VALID, "qr_url": bad_url}, headers=api_context.headers
        )
        assert response.status_code == 400, bad_url
        assert response.json()["code"] == "invalid_argument", bad_url
    assert (await api_context.client.get(URL, headers=api_context.headers)).json()["revision"] == 0
    assert _audit_events(api_context) == []


async def test_put_propagates_request_id_to_audit(api_context):
    """Проверяет передачу X-Request-ID в аудит HTTP-запроса и прямой вызов сервиса."""
    response = await api_context.client.put(
        URL,
        json=VALID,
        headers={**api_context.headers, "X-Request-ID": "task103-test"},
    )
    assert response.status_code == 200
    events = _audit_events(api_context)
    assert len(events) == 1
    assert events[0].request_id == "task103-test"

    audit = InMemoryAuditRepository()
    service = PostLoginNotificationService(
        InMemoryPostLoginNotificationRepository(audit), audit=audit
    )
    saved = await service.update_settings(OPERATOR, **VALID)
    assert saved.revision == 1
    assert audit.events[0].request_id is None


async def test_legacy_long_multibyte_qr_url_readable_and_replaceable(api_context, monkeypatch):
    """Проверяет чтение старой строки с длинной URL, heartbeat и исправляющий PUT."""
    cyrillic_legacy = "https://example.com/" + "а" * 503
    assert len(cyrillic_legacy) == 523 and len(cyrillic_legacy.encode("utf-8")) == 1026
    PostLoginNotificationSettings(True, "Старый", "Старый", cyrillic_legacy, 7, None)

    legacy_url = "https://example.com/" + "😀" * 1000
    assert len(legacy_url) <= 1024 and len(legacy_url.encode("utf-8")) > 1024
    now = datetime.datetime.now(datetime.UTC)
    legacy = PostLoginNotificationSettings(True, "Старый текст", "Старый гость", legacy_url, 7, now)
    repo = InMemoryPostLoginNotificationRepository(api_context.application.state.audit_repository)
    repo._settings = legacy
    monkeypatch.setattr(api_context.application.state.post_login_notification, "_repository", repo)

    current = await api_context.client.get(URL, headers=api_context.headers)
    assert current.status_code == 200
    assert current.json() == {
        "enabled": True,
        "account_text": "Старый текст",
        "guest_text": "Старый гость",
        "qr_url": legacy_url,
        "revision": 7,
        "updated_at": now.isoformat(),
    }

    notification = (await _heartbeat(api_context, "device-legacy-url")).post_login_notification
    assert notification.enabled is True and notification.revision == 7
    assert notification.account_qr_png == b""

    fixed = await api_context.client.put(URL, json=VALID, headers=api_context.headers)
    assert fixed.status_code == 200
    assert fixed.json()["revision"] == 8
    assert fixed.json()["qr_url"] == VALID["qr_url"]
    assert len(_audit_events(api_context)) == 1
    fixed_notification = (
        await _heartbeat(api_context, "device-legacy-fixed")
    ).post_login_notification
    assert fixed_notification.revision == 8
    with Image.open(io.BytesIO(fixed_notification.account_qr_png)) as image:
        assert image.format == "PNG"
        image.verify()


async def test_legacy_invalid_qr_url_read_as_empty_and_replaceable(api_context, monkeypatch):
    """Проверяет чтение legacy-ссылки без хоста, heartbeat и исправляющий PUT."""
    for bad_url in ("https://:443/path", "mailto:user@example.com", "https://example.com/a b"):
        loaded = from_stored(
            enabled=True,
            account_text="Старый текст",
            guest_text="Старый гость",
            qr_url=bad_url,
            revision=7,
        )
        assert (loaded.qr_url, loaded.revision, loaded.enabled) == ("", 7, True)

    now = datetime.datetime.now(datetime.UTC)
    legacy = PostLoginNotificationSettings(True, "Старый текст", "Старый гость", "", 7, now)
    object.__setattr__(legacy, "qr_url", "https://:443/path")
    repo = InMemoryPostLoginNotificationRepository(api_context.application.state.audit_repository)
    repo._settings = legacy
    monkeypatch.setattr(api_context.application.state.post_login_notification, "_repository", repo)

    current = await api_context.client.get(URL, headers=api_context.headers)
    assert current.status_code == 200
    assert current.json() == {
        "enabled": True,
        "account_text": "Старый текст",
        "guest_text": "Старый гость",
        "qr_url": "",
        "revision": 7,
        "updated_at": now.isoformat(),
    }

    notification = (await _heartbeat(api_context, "device-legacy-bad-url")).post_login_notification
    assert notification.enabled is True and notification.revision == 7
    assert notification.account_qr_png == b""

    fixed = await api_context.client.put(URL, json=VALID, headers=api_context.headers)
    assert fixed.status_code == 200
    assert fixed.json()["revision"] == 8
    assert fixed.json()["qr_url"] == VALID["qr_url"]
    assert len(_audit_events(api_context)) == 1
