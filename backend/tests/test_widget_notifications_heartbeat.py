import dataclasses
import datetime
import io
import uuid
from collections.abc import AsyncIterator

import grpc
import pytest
import qrcode
from PIL import Image
from qrcode.exceptions import DataOverflowError

from gameclub.v2 import device_control_service_pb2 as pb
from gameclub.v2 import device_control_service_pb2_grpc as rpc
from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.domain import WidgetNotification, from_stored
from gameclub_backend.modules.widget_notifications.infrastructure.memory import (
    InMemoryWidgetNotificationRepository,
)
from gameclub_backend.modules.widget_notifications.infrastructure.postgres import (
    WidgetNotificationModel,
)
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

pytestmark = [pytest.mark.api, pytest.mark.contract]

NOW = datetime.datetime(2026, 12, 29, 12, tzinfo=datetime.UTC)
OPERATOR = Principal(
    subject_id="widget-heartbeat-operator",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage"}),
)
DEVICE_ID = "widget-heartbeat-device"


def _notification(
    *,
    created_at: datetime.datetime,
    enabled: bool = True,
    text: str = "Текст уведомления",
    qr_url: str = "",
    audience_clients: bool = True,
    audience_guests: bool = False,
    duration_seconds: int = 20,
    revision: int = 1,
) -> WidgetNotification:
    return WidgetNotification(
        id=uuid.uuid4(),
        enabled=enabled,
        audience_clients=audience_clients,
        audience_guests=audience_guests,
        duration_seconds=duration_seconds,
        text=text,
        qr_url=qr_url,
        revision=revision,
        created_at=created_at,
        updated_at=created_at,
    )


async def _heartbeat_client(
    service: WidgetNotificationService,
) -> AsyncIterator[tuple[rpc.DeviceControlServiceStub, tuple[tuple[str, str], ...]]]:
    workstations = WorkstationService(InMemoryWorkstationRepository())
    await workstations.register(DEVICE_ID, "Widget Notification PC")
    tokens = JwtTokenService(Settings(jwt_secret="test-secret-with-at-least-32-bytes-long"))
    access_token, _ = tokens.issue_access_token(
        Principal(
            subject_id=DEVICE_ID,
            subject_type=SubjectType.DEVICE,
            roles=frozenset({"device"}),
            permissions=frozenset({"workstations.connect"}),
        )
    )
    server = grpc.aio.server()
    rpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(workstations, tokens, widget_notifications=service), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    try:
        yield (
            rpc.DeviceControlServiceStub(channel),
            (("authorization", f"Bearer {access_token}"),),
        )
    finally:
        await channel.close()
        await server.stop(None)


async def test_heartbeat_delivers_only_enabled_in_display_order_and_reserves_field_17() -> None:
    """Проверяет поле 18 heartbeat: только включённые в порядке создания, поле 17 не заполняется."""
    repository = InMemoryWidgetNotificationRepository()
    service = WidgetNotificationService(repository, clock=lambda: NOW)
    disabled = _notification(created_at=NOW, enabled=False, qr_url="https://example.com/off")
    older = _notification(
        created_at=NOW + datetime.timedelta(seconds=1),
        text="Старое",
        qr_url="https://example.com/older",
        audience_guests=True,
        audience_clients=False,
        duration_seconds=30,
    )
    newer = _notification(created_at=NOW + datetime.timedelta(seconds=2), text="Новое")
    for item in (disabled, newer, older):
        await repository.create_with_audit(item, lambda _: None)

    descriptor = pb.DeviceHeartbeatResponse.DESCRIPTOR
    assert 17 not in descriptor.fields_by_number
    assert 18 in descriptor.fields_by_number

    async for client, metadata in _heartbeat_client(service):
        response = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
    assert [(item.id, item.text) for item in response.widget_notifications] == [
        (str(older.id), "Старое"),
        (str(newer.id), "Новое"),
    ]
    first, second = response.widget_notifications
    assert first.revision == 1
    assert first.audience_clients is False
    assert first.audience_guests is True
    assert first.duration_seconds == 30
    assert first.qr_png
    assert second.qr_png == b""
    assert second.audience_clients is True
    assert second.audience_guests is False


async def test_heartbeat_qr_png_is_real_png_and_empty_without_url_or_on_encoding_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет PNG для ссылки и пустые байты без ссылки или при сбое кодирования."""
    repository = InMemoryWidgetNotificationRepository()
    service = WidgetNotificationService(repository, clock=lambda: NOW)
    url = "https://example.com/promo?code=42"
    with_qr = _notification(created_at=NOW, text="С ссылкой", qr_url=url)
    without_qr = _notification(created_at=NOW + datetime.timedelta(seconds=1), text="Без ссылки")
    for item in (with_qr, without_qr):
        await repository.create_with_audit(item, lambda _: None)

    expected_qr = qrcode.QRCode()
    expected_qr.add_data(url)
    expected_qr.make(fit=True)
    expected_buffer = io.BytesIO()
    expected_qr.make_image(fill_color="black", back_color="white").save(
        expected_buffer, format="PNG"
    )

    async for client, metadata in _heartbeat_client(service):
        response = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
    png_bytes = response.widget_notifications[0].qr_png
    assert response.widget_notifications[1].qr_png == b""
    with Image.open(io.BytesIO(png_bytes)) as image:
        assert image.format == "PNG"
        assert image.size[0] > 0 and image.size[1] > 0
    assert png_bytes == expected_buffer.getvalue()

    def _overflow(self: qrcode.QRCode, *args: object, **kwargs: object) -> None:
        raise DataOverflowError("too large")

    monkeypatch.setattr(qrcode.QRCode, "add_data", _overflow)
    broken = _notification(
        created_at=NOW + datetime.timedelta(seconds=3),
        text="Сбой QR",
        qr_url="https://example.com/broken",
        revision=2,
    )
    assert service.qr_png(broken) == b""
    await repository.create_with_audit(broken, lambda _: None)
    async for client, metadata in _heartbeat_client(service):
        failed_response = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
    assert [item.text for item in failed_response.widget_notifications] == [
        "С ссылкой",
        "Без ссылки",
        "Сбой QR",
    ]
    assert failed_response.widget_notifications[2].qr_png == b""


async def test_heartbeat_reuses_cached_qr_png_for_same_id_and_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет генерацию QR раз в (id, revision) и перегенерацию при смене revision."""
    repository = InMemoryWidgetNotificationRepository()
    service = WidgetNotificationService(repository, clock=lambda: NOW)
    notification = _notification(
        created_at=NOW, text="Кэш", qr_url="https://example.com/cached", revision=1
    )
    await repository.create_with_audit(notification, lambda _: None)
    calls = 0
    original_qrcode = qrcode.QRCode

    class _CountingQRCode(original_qrcode):  # type: ignore[misc, valid-type]
        def __init__(self, *args: object, **kwargs: object) -> None:
            nonlocal calls
            calls += 1
            super().__init__(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        "gameclub_backend.modules.widget_notifications.application.service.qrcode.QRCode",
        _CountingQRCode,
    )
    async for client, metadata in _heartbeat_client(service):
        first = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
        second = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
        assert first.widget_notifications[0].qr_png == second.widget_notifications[0].qr_png
        assert calls == 1

        updated = dataclasses.replace(notification, text="Кэш 2", revision=2)
        await repository.update_with_audit(updated, lambda _: None)
        third = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
        assert third.widget_notifications[0].qr_png
        assert calls == 2


async def test_invalid_legacy_qr_url_is_ignored_by_domain_and_repositories() -> None:
    """Проверяет сброс невалидной legacy-ссылки при чтении без поломки heartbeat."""
    stored = from_stored(
        id=uuid.uuid4(),
        enabled=True,
        audience_clients=True,
        audience_guests=False,
        duration_seconds=20,
        text="Legacy",
        qr_url="",
        revision=1,
        created_at=NOW,
        updated_at=NOW,
    )
    object.__setattr__(stored, "qr_url", "javascript:alert(1)")

    model = WidgetNotificationModel(
        id=stored.id,
        enabled=True,
        audience_clients=True,
        audience_guests=False,
        duration_seconds=20,
        text="Legacy",
        qr_url="ftp://legacy.example.com",
        revision=1,
        created_at=NOW,
        updated_at=NOW,
    )
    repository = InMemoryWidgetNotificationRepository()
    await repository.create_with_audit(stored, lambda _: None)

    assert model.to_domain().qr_url == ""
    assert (await repository.list())[0].qr_url == ""
    service = WidgetNotificationService(repository, clock=lambda: NOW)
    async for client, metadata in _heartbeat_client(service):
        response = await client.Heartbeat(
            pb.DeviceHeartbeatRequest(device_id=DEVICE_ID), metadata=metadata
        )
    assert len(response.widget_notifications) == 1
    assert response.widget_notifications[0].text == "Legacy"
    assert response.widget_notifications[0].qr_png == b""
