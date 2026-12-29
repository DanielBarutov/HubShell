import json
import uuid

import pytest

from _widget_notification_helpers import (
    DEVICE_WITH_STAR,
    NO_PERMISSION,
    QR_PREFIX,
    body,
)

pytestmark = pytest.mark.api


async def test_http_requires_authentication_and_permissions(api_context) -> None:
    """Проверяет 401 без JWT и 403 без права settings.manage или для не-оператора."""
    api = api_context
    payload = body()
    for method, path in (
        ("GET", "/api/v1/widget-notifications"),
        ("POST", "/api/v1/widget-notifications"),
        ("PUT", f"/api/v1/widget-notifications/{uuid.uuid4()}"),
        ("DELETE", f"/api/v1/widget-notifications/{uuid.uuid4()}"),
    ):
        response = await api.client.request(method, path, json=payload)
        assert response.status_code == 401, (method, path)

    restricted_token, _ = api.application.state.jwt_service.issue_access_token(NO_PERMISSION)
    device_token, _ = api.application.state.jwt_service.issue_access_token(DEVICE_WITH_STAR)
    for token in (restricted_token, device_token):
        headers = {"Authorization": f"Bearer {token}"}
        assert (
            await api.client.get("/api/v1/widget-notifications", headers=headers)
        ).status_code == 403
        assert (
            await api.client.post("/api/v1/widget-notifications", headers=headers, json=payload)
        ).status_code == 403
        assert (
            await api.client.put(
                f"/api/v1/widget-notifications/{uuid.uuid4()}", headers=headers, json=payload
            )
        ).status_code == 403
        assert (
            await api.client.delete(f"/api/v1/widget-notifications/{uuid.uuid4()}", headers=headers)
        ).status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({k: v for k, v in body().items() if k != "text"}, id="missing_text"),
        pytest.param({**body(), "enabled": "true"}, id="strict_bool"),
        pytest.param({**body(), "duration_seconds": True}, id="strict_int_bool"),
        pytest.param({**body(), "duration_seconds": 0}, id="duration_zero"),
        pytest.param({**body(), "duration_seconds": 86401}, id="duration_above_max"),
        pytest.param({**body(), "text": "   "}, id="blank_text"),
        pytest.param({**body(), "text": "a" * 513}, id="text_too_long"),
        pytest.param({**body(), "text": "a\tb"}, id="text_tab"),
        pytest.param(
            {**body(), "audience_clients": False, "audience_guests": False}, id="no_audience"
        ),
        pytest.param({**body(), "qr_url": "ftp://example.com"}, id="qr_invalid_scheme"),
        pytest.param({**body(), "qr_url": QR_PREFIX + "ё" * 503}, id="qr_utf8_too_long"),
    ],
)
async def test_http_rejects_invalid_body_with_400(payload: dict[str, object], api_context) -> None:
    """Проверяет, что ошибочные тела и нарушения валидации дают 400 invalid_argument без аудита."""
    api = api_context
    audit = api.application.state.audit_repository
    before = len([e for e in audit.events if e.action.startswith("widget_notification.")])
    response = await api.client.post(
        "/api/v1/widget-notifications", json=payload, headers=api.headers
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_argument"
    assert len([e for e in audit.events if e.action.startswith("widget_notification.")]) == before


async def test_http_crud_order_audit_and_request_id(api_context) -> None:
    """Проверяет полный HTTP-сценарий CRUD, порядок списка, ISO-время и аудит с X-Request-ID."""
    api = api_context
    audit = api.application.state.audit_repository

    malformed = await api.client.post(
        "/api/v1/widget-notifications",
        content=b"{broken json",
        headers={**api.headers, "Content-Type": "application/json"},
    )
    assert malformed.status_code == 400
    assert malformed.json()["code"] == "invalid_argument"

    first_response = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(text="Первое", qr_url="  https://example.com/one  "),
        headers={**api.headers, "X-Request-ID": "create-first"},
    )
    assert first_response.status_code == 201
    first = first_response.json()
    assert first["revision"] == 1
    assert first["created_at"] == first["updated_at"]
    assert first["created_at"].endswith("+00:00")
    assert first["qr_url"] == "https://example.com/one"
    assert set(first) == {
        "id",
        "enabled",
        "audience_clients",
        "audience_guests",
        "duration_seconds",
        "text",
        "qr_url",
        "revision",
        "created_at",
        "updated_at",
    }

    second_response = await api.client.post(
        "/api/v1/widget-notifications",
        json=body(text="Второе", qr_url=""),
        headers=api.headers,
    )
    assert second_response.status_code == 201
    second = second_response.json()
    assert second["qr_url"] == ""

    listed = await api.client.get("/api/v1/widget-notifications", headers=api.headers)
    assert listed.status_code == 200
    assert listed.json() == sorted(
        [first, second], key=lambda item: (item["created_at"], item["id"])
    )

    unchanged = await api.client.put(
        f"/api/v1/widget-notifications/{first['id']}",
        json=body(text="Первое", qr_url="https://example.com/one"),
        headers=api.headers,
    )
    assert unchanged.status_code == 200
    assert unchanged.json() == first

    changed = await api.client.put(
        f"/api/v1/widget-notifications/{first['id']}",
        json=body(text="Изменённое", duration_seconds=300),
        headers={**api.headers, "X-Request-ID": "x" * 200},
    )
    assert changed.status_code == 200
    assert changed.json()["revision"] == 2
    assert changed.json()["duration_seconds"] == 300
    assert changed.json()["created_at"] == first["created_at"]
    assert changed.json()["updated_at"] >= first["updated_at"]

    deleted = await api.client.delete(
        f"/api/v1/widget-notifications/{first['id']}",
        headers={**api.headers, "X-Request-ID": "delete-first"},
    )
    assert deleted.status_code == 204
    assert (await api.client.get("/api/v1/widget-notifications", headers=api.headers)).json() == [
        second
    ]

    events = [e for e in audit.events if e.action.startswith("widget_notification.")]
    assert [(e.action, e.status_code) for e in events] == [
        ("widget_notification.created", 201),
        ("widget_notification.created", 201),
        ("widget_notification.updated", 200),
        ("widget_notification.deleted", 204),
    ]
    assert events[0].request_id == "create-first"
    assert events[2].request_id == "x" * 128
    assert events[3].request_id == "delete-first"
    assert events[3].resource_path == f"/api/v1/widget-notifications/{first['id']}"
    assert json.loads(events[2].details or "")["text"] == "Изменённое"


async def test_http_rejects_missing_and_malformed_ids_and_removed_legacy_endpoint(
    api_context,
) -> None:
    """Проверяет 404 not_found, 400 invalid_argument для id и удаление старого API TASK-103."""
    api = api_context
    missing_id = uuid.uuid4()
    for response in (
        await api.client.put(
            f"/api/v1/widget-notifications/{missing_id}", json=body(), headers=api.headers
        ),
        await api.client.delete(f"/api/v1/widget-notifications/{missing_id}", headers=api.headers),
    ):
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"

    for response in (
        await api.client.put(
            "/api/v1/widget-notifications/not-a-uuid", json=body(), headers=api.headers
        ),
        await api.client.delete("/api/v1/widget-notifications/not-a-uuid", headers=api.headers),
    ):
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_argument"

    legacy = await api.client.get("/api/v1/post-login-notification/settings", headers=api.headers)
    assert legacy.status_code == 404
