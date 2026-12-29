import io

import grpc
import pytest
from PIL import Image

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
)
from gameclub_backend.modules.post_login_notification.domain import disabled_settings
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
OPERATOR = Principal(
    subject_id="notification-operator",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage"}),
)
VALID_BODY = {
    "enabled": True,
    "account_text": "  Добро пожаловать!\nПриятной игры  ",
    "guest_text": "  Бонусы доступны после входа  ",
    "qr_url": "https://example.com/club?ref=login",
}
EXPECTED_TEXT = {
    "enabled": True,
    "account_text": "Добро пожаловать!\nПриятной игры",
    "guest_text": "Бонусы доступны после входа",
    "qr_url": VALID_BODY["qr_url"],
}


def _headers_for(api, principal: Principal) -> dict[str, str]:
    token, _ = api.application.state.jwt_service.issue_access_token(principal)
    return {"Authorization": f"Bearer {token}"}


def _assert_png(png: bytes) -> None:
    assert png
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        assert image.size[0] > 0 and image.size[1] > 0
        image.verify()


async def test_account_qr_png_cache_and_disabled():
    """Проверяет кеш PNG по (revision, qr_url) и пустой PNG без ссылки или при выключении."""
    service = PostLoginNotificationService(InMemoryPostLoginNotificationRepository())
    assert service.account_qr_png(disabled_settings()) == b""

    saved = await service.update_settings(OPERATOR, **VALID_BODY)
    png = service.account_qr_png(saved)
    _assert_png(png)
    assert png == service.account_qr_png(saved)

    disabled = await service.update_settings(
        OPERATOR, **{**VALID_BODY, "enabled": False, "qr_url": ""}
    )
    assert service.account_qr_png(disabled) == b""

    disabled_with_url = await service.update_settings(OPERATOR, **{**VALID_BODY, "enabled": False})
    assert service.account_qr_png(disabled_with_url) == b""

    enabled_without_url = await service.update_settings(OPERATOR, **{**EXPECTED_TEXT, "qr_url": ""})
    assert service.account_qr_png(enabled_without_url) == b""

    new_url = await service.update_settings(
        OPERATOR, **{**EXPECTED_TEXT, "qr_url": "https://example.com/other"}
    )
    assert service.account_qr_png(new_url) != png
    _assert_png(service.account_qr_png(new_url))


async def _heartbeat_response(api, device_id: str, service=None, *, without_provider: bool = False):
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register(device_id, "Notification PC")
    device = Principal(
        subject_id=device_id,
        subject_type=SubjectType.DEVICE,
        roles=frozenset({"device"}),
        permissions=frozenset({"workstations.connect"}),
    )
    headers = _headers_for(api, device)
    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(
            workstations,
            api.application.state.jwt_service,
            post_login_notification=None
            if without_provider
            else service or api.application.state.post_login_notification,
        ),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    client = device_control_service_pb2_grpc.DeviceControlServiceStub(channel)
    try:
        return await client.Heartbeat(
            device_control_service_pb2.DeviceHeartbeatRequest(device_id=device_id),
            metadata=(("authorization", headers["Authorization"]),),
        )
    finally:
        await channel.close()
        await server.stop(None)


async def test_heartbeat_disabled_without_provider_and_without_settings(api_context):
    """Проверяет выключенные значения поля 17 без провайдера и без строки настроек."""
    disabled = device_control_service_pb2.PostLoginNotificationSettings(enabled=False)
    response = await _heartbeat_response(api_context, "device-no-provider", without_provider=True)
    assert response.HasField("post_login_notification")
    assert response.post_login_notification == disabled

    empty_service = PostLoginNotificationService(InMemoryPostLoginNotificationRepository())
    response = await _heartbeat_response(api_context, "device-no-row", service=empty_service)
    assert response.HasField("post_login_notification")
    assert response.post_login_notification == disabled


async def test_heartbeat_delivers_enabled_settings_and_png_via_http(api_context):
    """Проверяет доставку сохранённых через HTTP настроек и корректность PNG в heartbeat."""
    saved = (await api_context.client.put(URL, json=VALID_BODY, headers=api_context.headers)).json()
    response = await _heartbeat_response(api_context, "device-notification-enabled")
    notification = response.post_login_notification
    assert response.HasField("post_login_notification")
    assert notification.enabled is True
    assert notification.account_text == saved["account_text"]
    assert notification.guest_text == saved["guest_text"]
    assert notification.revision == saved["revision"]
    _assert_png(notification.account_qr_png)

    without_url = await api_context.client.put(
        URL,
        json={**VALID_BODY, "qr_url": ""},
        headers=api_context.headers,
    )
    assert without_url.status_code == 200
    response = await _heartbeat_response(api_context, "device-notification-no-url")
    assert response.post_login_notification.enabled is True
    assert response.post_login_notification.account_qr_png == b""
    assert response.post_login_notification.revision == without_url.json()["revision"]
