import asyncio
import datetime
import json

import pytest

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
)
from gameclub_backend.modules.post_login_notification.domain import (
    PostLoginNotificationSettings,
    disabled_settings,
)
from gameclub_backend.modules.post_login_notification.infrastructure.memory import (
    InMemoryPostLoginNotificationRepository,
)

pytestmark = pytest.mark.api

URL = "/api/v1/post-login-notification/settings"
AUDIT_ACTION = "post_login_notification.settings_updated"
RESPONSE_KEYS = {"enabled", "account_text", "guest_text", "qr_url", "revision", "updated_at"}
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


def _principal(permissions: set[str]) -> Principal:
    return Principal(
        subject_id="limited-operator",
        subject_type=SubjectType.OPERATOR,
        roles=frozenset({"operator"}),
        permissions=frozenset(permissions),
    )


def _audit_events(api):
    events = api.application.state.audit_repository.events
    return [event for event in events if event.action == AUDIT_ACTION]


def _headers_for(api, principal: Principal) -> dict[str, str]:
    token, _ = api.application.state.jwt_service.issue_access_token(principal)
    return {"Authorization": f"Bearer {token}"}


def test_post_login_notification_domain_validation():
    """Проверяет обрезку, управляющие символы, обязательность текстов и URL QR."""
    now = datetime.datetime.now(datetime.UTC)
    settings = PostLoginNotificationSettings(
        enabled=True,
        account_text="  Привет\nИграй  ",
        guest_text="  Гость  ",
        qr_url="https://example.com/qr",
        revision=1,
        updated_at=now,
    )
    assert (settings.account_text, settings.guest_text) == ("Привет\nИграй", "Гость")
    assert settings.qr_url == "https://example.com/qr"
    assert not settings.data_equal(disabled_settings())
    assert disabled_settings().data_equal(PostLoginNotificationSettings(False, "", "", "", 0, None))

    for bad in (
        {**EXPECTED_TEXT, "enabled": "true"},
        {**EXPECTED_TEXT, "enabled": True, "account_text": ""},
        {**EXPECTED_TEXT, "enabled": True, "guest_text": "   "},
        {**EXPECTED_TEXT, "account_text": "a" * 513},
        {**EXPECTED_TEXT, "guest_text": "a\tb"},
        {**EXPECTED_TEXT, "guest_text": "a\r\nb"},
        {**EXPECTED_TEXT, "account_text": "a\x00b"},
        {**EXPECTED_TEXT, "qr_url": "ftp://example.com/qr"},
        {**EXPECTED_TEXT, "qr_url": "/relative/path"},
        {**EXPECTED_TEXT, "qr_url": "https://example.com/a b"},
        {**EXPECTED_TEXT, "qr_url": "https://example.com/a\tb"},
        {**EXPECTED_TEXT, "qr_url": "http://"},
        {**EXPECTED_TEXT, "qr_url": "https://example.com/" + "a" * 1005},
    ):
        with pytest.raises(ValueError):
            PostLoginNotificationSettings(**bad)

    PostLoginNotificationSettings(False, "a" * 512, "b\n" * 256, "http://example.com/qr")
    PostLoginNotificationSettings(True, "a", "b", "")
    with pytest.raises(ValueError):
        PostLoginNotificationSettings(True, "a", "b", "", revision=-1, updated_at=now)
    with pytest.raises(ValueError):
        PostLoginNotificationSettings(True, "a", "b", "", updated_at=now.replace(tzinfo=None))


async def test_post_login_notification_service_permissions_revision_and_audit():
    """Проверяет право settings.manage, монотонность revision и аудит сервиса."""
    audit = InMemoryAuditRepository()
    service = PostLoginNotificationService(
        InMemoryPostLoginNotificationRepository(audit), audit=audit
    )

    assert (await service.current_settings()) == disabled_settings()
    limited = _principal({"dashboard.read"})
    with pytest.raises(ApplicationError) as error:
        await service.get_settings(limited)
    assert error.value.code is ErrorCode.PERMISSION_DENIED
    with pytest.raises(ApplicationError) as error:
        await service.update_settings(limited, **EXPECTED_TEXT)
    assert error.value.code is ErrorCode.PERMISSION_DENIED
    assert audit.events == []

    saved = await service.update_settings(OPERATOR, **VALID_BODY)
    assert saved.revision == 1
    assert saved.account_text == EXPECTED_TEXT["account_text"]
    assert saved.updated_at is not None
    assert len(audit.events) == 1
    event = audit.events[0]
    assert event.action == AUDIT_ACTION
    assert event.actor_id == "notification-operator"
    assert event.resource_path == URL
    assert event.status_code == 200
    assert json.loads(event.details or "") == EXPECTED_TEXT

    unchanged = await service.update_settings(OPERATOR, **VALID_BODY)
    assert unchanged == saved
    assert len(audit.events) == 1

    disabled = await service.update_settings(
        OPERATOR, **{**VALID_BODY, "enabled": False, "qr_url": ""}
    )
    assert disabled.revision == 2
    assert len(audit.events) == 2


class _FailingAudit:
    async def record(self, event: AuditEvent) -> AuditEvent:
        del event
        raise RuntimeError("audit unavailable")


async def test_in_memory_post_login_notification_concurrent_saves_and_audit_failure():
    """Проверяет compare-and-save при гонке и отказ аудита без изменения настроек."""
    audit = InMemoryAuditRepository()
    service = PostLoginNotificationService(
        InMemoryPostLoginNotificationRepository(audit), audit=audit
    )
    results = await asyncio.gather(
        service.update_settings(OPERATOR, **VALID_BODY),
        service.update_settings(OPERATOR, **VALID_BODY),
    )
    assert results[0] == results[1]
    assert results[0].revision == 1
    assert len(audit.events) == 1

    failing_audit = _FailingAudit()
    failing_service = PostLoginNotificationService(
        InMemoryPostLoginNotificationRepository(failing_audit), audit=failing_audit
    )
    with pytest.raises(RuntimeError):
        await failing_service.update_settings(OPERATOR, **VALID_BODY)
    assert (await failing_service.current_settings()).revision == 0


@pytest.mark.parametrize("method", ["get", "put"])
async def test_settings_require_jwt(api_context, method):
    """Проверяет, что GET и PUT без JWT возвращают 401 без аудита."""
    response = await getattr(api_context.client, method)(
        URL, **({"json": VALID_BODY} if method == "put" else {})
    )
    assert response.status_code == 401
    assert _audit_events(api_context) == []


@pytest.mark.parametrize("subject_type", [SubjectType.CLIENT, SubjectType.DEVICE])
async def test_settings_deny_non_operator_with_manage_permission(api_context, subject_type):
    """Проверяет, что не-оператор с settings.manage получает 403."""
    principal = Principal(
        subject_id="non-operator",
        subject_type=subject_type,
        roles=frozenset(),
        permissions=frozenset({"settings.manage"}),
    )
    headers = _headers_for(api_context, principal)
    assert (await api_context.client.get(URL, headers=headers)).status_code == 403
    assert (await api_context.client.put(URL, json=VALID_BODY, headers=headers)).status_code == 403
    assert _audit_events(api_context) == []

    limited_headers = _headers_for(api_context, _principal({"dashboard.read"}))
    assert (await api_context.client.get(URL, headers=limited_headers)).status_code == 403
    assert (
        await api_context.client.put(URL, json=VALID_BODY, headers=limited_headers)
    ).status_code == 403
    assert _audit_events(api_context) == []


async def test_post_login_notification_http_validation_and_audit(api_context):
    """Проверяет GET/PUT, ISO UTC, коды ошибок тела и аудит."""
    api = api_context
    initial = await api.client.get(URL, headers=api.headers)
    assert initial.status_code == 200
    initial_data = initial.json()
    assert set(initial_data) == RESPONSE_KEYS
    assert not any(initial_data.values())
    assert initial_data["revision"] == 0

    bad_bodies = [
        {"enabled": True, "account_text": "a", "guest_text": "b"},
        {**VALID_BODY, "enabled": "true"},
        {**VALID_BODY, "enabled": 1},
        {**VALID_BODY, "account_text": 123},
        {**VALID_BODY, "account_text": "a" * 513},
        {**VALID_BODY, "account_text": "a\x00b"},
        {**VALID_BODY, "guest_text": "a\tb"},
        {**VALID_BODY, "enabled": True, "guest_text": "   "},
        {**VALID_BODY, "qr_url": "ftp://example.com/qr"},
        {**VALID_BODY, "qr_url": "https://example.com/a b"},
        {**VALID_BODY, "enabled": False, "qr_url": "/relative"},
    ]
    for body in bad_bodies:
        response = await api.client.put(URL, json=body, headers=api.headers)
        assert response.status_code == 400, body
        assert response.json()["code"] == "invalid_argument", body

    response = await api.client.put(
        URL,
        content=b"{broken json",
        headers={**api.headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_argument"
    assert _audit_events(api) == []

    saved = await api.client.put(URL, json=VALID_BODY, headers=api.headers)
    assert saved.status_code == 200
    data = saved.json()
    assert set(data) == RESPONSE_KEYS
    assert data["enabled"] is True
    assert data["account_text"] == EXPECTED_TEXT["account_text"]
    assert data["guest_text"] == EXPECTED_TEXT["guest_text"]
    assert data["revision"] == 1
    parsed = datetime.datetime.fromisoformat(data["updated_at"])
    assert parsed.tzinfo is not None and parsed.utcoffset() == datetime.timedelta(0)
    assert (await api.client.get(URL, headers=api.headers)).json() == data

    events = _audit_events(api)
    assert len(events) == 1
    assert events[0].actor_id == "dev-operator"
    assert events[0].status_code == 200
    assert events[0].resource_path == URL
    assert json.loads(events[0].details or "") == EXPECTED_TEXT

    unchanged = await api.client.put(URL, json=VALID_BODY, headers=api.headers)
    assert unchanged.json() == data
    assert len(_audit_events(api)) == 1

    turned_off = await api.client.put(
        URL,
        json={"enabled": False, "account_text": "", "guest_text": "", "qr_url": ""},
        headers=api.headers,
    )
    assert turned_off.status_code == 200
    assert turned_off.json()["revision"] == 2
    assert turned_off.json()["enabled"] is False
    assert len(_audit_events(api)) == 2


async def test_post_login_notification_http_concurrent_identical_puts(api_context):
    """Проверяет, что параллельные одинаковые PUT дают revision 1 и один аудит."""
    api = api_context
    responses = await asyncio.gather(
        *(api.client.put(URL, json=VALID_BODY, headers=api.headers) for _ in range(2))
    )
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["revision"] == 1
    assert len(_audit_events(api)) == 1

    changed = await api.client.put(
        URL, json={**VALID_BODY, "guest_text": "Другой текст"}, headers=api.headers
    )
    assert changed.status_code == 200
    assert changed.json()["revision"] == 2
    assert len(_audit_events(api)) == 2
