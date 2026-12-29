import uuid

import pytest

from _widget_notification_helpers import NOW, OPERATOR, body, notification
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.widget_notifications.application import service as service_module
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.domain import (
    HEARTBEAT_BUDGET_BYTES,
    HEARTBEAT_OVERHEAD_BYTES,
    from_stored,
    validate_qr_url,
)
from gameclub_backend.modules.widget_notifications.infrastructure.memory import (
    InMemoryWidgetNotificationRepository,
)

pytestmark = [pytest.mark.unit, pytest.mark.api]

UUID_BYTES = 36


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://example.com:notaport/", id="non_numeric"),
        pytest.param("https://example.com:99999/", id="port_above_range"),
        pytest.param("https://example.com:-1/", id="negative_port"),
    ],
)
def test_domain_rejects_invalid_qr_ports(url: str) -> None:
    """Проверяет, что домен отклоняет нечисловой и внедиапазонный порт в qr_url."""
    with pytest.raises(ValueError):
        notification(qr_url=url)
    with pytest.raises(ValueError):
        validate_qr_url(url)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://example.com:8080/", id="numeric_port"),
        pytest.param("https://example.com/", id="no_port"),
    ],
)
def test_domain_accepts_valid_qr_ports(url: str) -> None:
    """Проверяет, что корректный порт и ссылка без порта проходят доменную валидацию."""
    assert notification(qr_url=url).qr_url == url


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://example.com:notaport/", id="non_numeric"),
        pytest.param("https://example.com:99999/", id="port_above_range"),
    ],
)
async def test_http_rejects_invalid_qr_ports_with_400(url: str, api_context) -> None:
    """Проверяет, что HTTP API возвращает 400 invalid_argument для невалидного порта QR."""
    response = await api_context.client.post(
        "/api/v1/widget-notifications",
        json=body(qr_url=url),
        headers=api_context.headers,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_argument"


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://example.com:8080/", id="numeric_port"),
        pytest.param("https://example.com/", id="no_port"),
    ],
)
async def test_http_accepts_valid_qr_ports(url: str, api_context) -> None:
    """Проверяет, что HTTP API сохраняет ссылку с корректным портом или без него."""
    response = await api_context.client.post(
        "/api/v1/widget-notifications",
        json=body(qr_url=url),
        headers=api_context.headers,
    )
    assert response.status_code == 201
    assert response.json()["qr_url"] == url


def test_legacy_invalid_port_qr_is_treated_as_empty() -> None:
    """Проверяет, что legacy-ссылка с невалидным портом при чтении сбрасывается в пустую."""
    stored = from_stored(
        id=uuid.uuid4(),
        enabled=True,
        audience_clients=True,
        audience_guests=False,
        duration_seconds=20,
        text="Legacy",
        qr_url="https://example.com:notaport/",
        revision=1,
        created_at=NOW,
        updated_at=NOW,
    )
    assert stored.qr_url == ""


async def test_service_enforces_real_heartbeat_budget_at_exact_boundary() -> None:
    """Проверяет бюджет 1 000 000 байт на границе «ровно / на 1 байт больше» и роль enabled."""
    audit = InMemoryAuditRepository()
    repository = InMemoryWidgetNotificationRepository(audit)
    target = WidgetNotificationService(repository, audit=audit, clock=lambda: NOW)

    heavy_text = "ё" * 512
    heavy_cost = UUID_BYTES + len(heavy_text.encode("utf-8")) + HEARTBEAT_OVERHEAD_BYTES
    count = HEARTBEAT_BUDGET_BYTES // heavy_cost
    remaining = HEARTBEAT_BUDGET_BYTES - count * heavy_cost
    exact_text = "ё" * ((remaining - UUID_BYTES - HEARTBEAT_OVERHEAD_BYTES) // 2)
    over_by_one = exact_text + "a"
    assert UUID_BYTES + len(exact_text.encode("utf-8")) + HEARTBEAT_OVERHEAD_BYTES == remaining
    assert UUID_BYTES + len(over_by_one.encode("utf-8")) + HEARTBEAT_OVERHEAD_BYTES == remaining + 1

    for _ in range(count):
        await repository.create_with_audit(notification(text=heavy_text, qr_url=""), lambda _: None)
    assert len(audit.events) == 0

    with pytest.raises(ApplicationError) as error:
        await target.create(
            OPERATOR,
            **body(enabled=True, text=over_by_one, qr_url=""),  # type: ignore[arg-type]
        )
    assert error.value.code is ErrorCode.INVALID_ARGUMENT
    assert len(await repository.list()) == count
    assert audit.events == []

    exact = await target.create(
        OPERATOR,
        **body(enabled=True, text=exact_text, qr_url=""),  # type: ignore[arg-type]
    )
    assert exact.text == exact_text
    assert len(audit.events) == 1

    with pytest.raises(ApplicationError) as error:
        await target.update(
            OPERATOR,
            exact.id,
            **body(text=over_by_one, qr_url=""),  # type: ignore[arg-type]
        )
    assert error.value.code is ErrorCode.INVALID_ARGUMENT
    assert (await repository.get(exact.id)) == exact
    assert len(audit.events) == 1

    disabled = await target.create(
        OPERATOR,
        **body(enabled=False, text=heavy_text, qr_url=""),  # type: ignore[arg-type]
    )
    await target.delete(OPERATOR, disabled.id)
    heavy = (await repository.list())[0]
    turned_off = await target.update(
        OPERATOR,
        heavy.id,
        **body(enabled=False, text=heavy_text, qr_url=""),  # type: ignore[arg-type]
    )
    assert turned_off.enabled is False

    allowed = await target.create(
        OPERATOR,
        **body(enabled=True, text=over_by_one, qr_url=""),  # type: ignore[arg-type]
    )
    assert allowed.text == over_by_one
    assert [event.action for event in audit.events] == [
        "widget_notification.created",
        "widget_notification.created",
        "widget_notification.deleted",
        "widget_notification.updated",
        "widget_notification.created",
    ]


async def test_http_budget_rejects_excess_and_allows_delete_and_disabled(
    api_context, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет 400 при превышении бюджета через HTTP и незаблокированные удаление и выключение."""
    monkeypatch.setattr(service_module, "HEARTBEAT_BUDGET_BYTES", 300)
    monkeypatch.setattr(service_module, "HEARTBEAT_OVERHEAD_BYTES", 64)
    api = api_context
    audit = api.application.state.audit_repository

    first = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(text="a" * 10, qr_url=""),
        headers=api.headers,
    )
    second = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(text="a" * 10, qr_url=""),
        headers=api.headers,
    )
    assert first.status_code == second.status_code == 201

    excess = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(text="a" * 10, qr_url=""),
        headers=api.headers,
    )
    assert excess.status_code == 400
    assert excess.json()["code"] == "invalid_argument"
    assert len([e for e in audit.events if e.action.startswith("widget_notification.")]) == 2

    disabled = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(enabled=False, text="a" * 100, qr_url=""),
        headers=api.headers,
    )
    assert disabled.status_code == 201

    first_id = first.json()["id"]
    exact_update = await api.client.put(
        f"/api/v1/widget-notifications/{first_id}",
        json=body(text="a" * 90, qr_url=""),
        headers=api.headers,
    )
    assert exact_update.status_code == 200
    over_update = await api.client.put(
        f"/api/v1/widget-notifications/{first_id}",
        json=body(text="a" * 91, qr_url=""),
        headers=api.headers,
    )
    assert over_update.status_code == 400
    assert over_update.json()["code"] == "invalid_argument"
    assert (await api.client.get("/api/v1/widget-notifications", headers=api.headers)).json()[0][
        "text"
    ] == "a" * 90

    deleted = await api.client.delete(
        f"/api/v1/widget-notifications/{second.json()['id']}", headers=api.headers
    )
    assert deleted.status_code == 204
    after_delete = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(text="a" * 10, qr_url=""),
        headers=api.headers,
    )
    assert after_delete.status_code == 201
