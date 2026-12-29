import io

import grpc
import pytest
from PIL import Image

from gameclub.v2 import device_control_service_pb2, device_control_service_pb2_grpc
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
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
VALID = {
    "enabled": True,
    "account_text": "Добро пожаловать!\nПриятной игры",
    "guest_text": "Бонусы доступны после входа",
    "qr_url": "https://example.com/club?ref=login",
}


async def _put(api, body):
    return await api.client.put(URL, json=body, headers=api.headers)


async def _heartbeat(api, device_id, *, provider=None, omit_provider=False):
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register(device_id, "Tester PC")
    device = Principal(
        device_id, SubjectType.DEVICE, frozenset({"device"}), frozenset({"workstations.connect"})
    )
    token, _ = api.application.state.jwt_service.issue_access_token(device)
    server = grpc.aio.server()
    device_control_service_pb2_grpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(
            workstations,
            api.application.state.jwt_service,
            post_login_notification=None
            if omit_provider
            else provider or api.application.state.post_login_notification,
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


def _assert_png(png):
    assert png
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG" and image.size[0] > 0 and image.size[1] > 0
        image.verify()
    with Image.open(io.BytesIO(png)) as image:
        assert image.convert("L").getextrema() == (0, 255)


async def test_heartbeat_field_17_present_without_provider_or_row(api_context):
    """Проверяет, что поле 17 heartbeat всегда заполнено выключенной настройкой."""
    descriptor = device_control_service_pb2.DeviceHeartbeatResponse.DESCRIPTOR
    assert descriptor.fields_by_number[17].name == "post_login_notification"
    disabled = device_control_service_pb2.PostLoginNotificationSettings(enabled=False)
    empty_service = PostLoginNotificationService(InMemoryPostLoginNotificationRepository())
    for index, kwargs in enumerate(({"omit_provider": True}, {"provider": empty_service})):
        response = await _heartbeat(api_context, f"device-tester-empty-{index}", **kwargs)
        assert response.HasField("post_login_notification")
        assert response.post_login_notification == disabled
        roundtrip = device_control_service_pb2.DeviceHeartbeatResponse.FromString(
            response.SerializeToString()
        )
        assert roundtrip.HasField("post_login_notification")


async def test_heartbeat_png_follows_url_revision_and_disabled_state(api_context):
    """Проверяет PNG в heartbeat при ссылке и пустой PNG без ссылки или при выключении."""
    saved = (await _put(api_context, VALID)).json()
    notification = (await _heartbeat(api_context, "device-tester-qr-1")).post_login_notification
    assert (
        notification.enabled,
        notification.account_text,
        notification.guest_text,
        notification.revision,
    ) == (True, saved["account_text"], saved["guest_text"], saved["revision"])
    png = notification.account_qr_png
    _assert_png(png)
    assert (await _put(api_context, VALID)).json()["revision"] == saved["revision"]
    assert (
        await _heartbeat(api_context, "device-tester-qr-1")
    ).post_login_notification.account_qr_png == png

    other = (await _put(api_context, {**VALID, "qr_url": "https://example.com/other"})).json()
    assert other["revision"] == saved["revision"] + 1
    changed = (await _heartbeat(api_context, "device-tester-qr-2")).post_login_notification
    assert changed.revision == other["revision"] and changed.account_qr_png != png
    _assert_png(changed.account_qr_png)

    no_url = (await _put(api_context, {**VALID, "qr_url": ""})).json()
    assert no_url["revision"] == other["revision"] + 1
    assert (
        await _heartbeat(api_context, "device-tester-qr-3")
    ).post_login_notification.account_qr_png == b""
    disabled = (await _put(api_context, {**VALID, "enabled": False})).json()
    assert disabled["revision"] == no_url["revision"] + 1
    assert (
        await _heartbeat(api_context, "device-tester-qr-4")
    ).post_login_notification.account_qr_png == b""
