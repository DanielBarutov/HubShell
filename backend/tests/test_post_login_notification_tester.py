import asyncio
import json

import pytest

from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
)

pytestmark = pytest.mark.api

URL = "/api/v1/post-login-notification/settings"
AUDIT_ACTION = "post_login_notification.settings_updated"
VALID = {
    "enabled": True,
    "account_text": "Добро пожаловать!\nПриятной игры",
    "guest_text": "Бонусы доступны после входа",
    "qr_url": "https://example.com/club?ref=login",
}


def _audit_events(api):
    return [e for e in api.application.state.audit_repository.events if e.action == AUDIT_ACTION]


def _headers_for(api, principal):
    token, _ = api.application.state.jwt_service.issue_access_token(principal)
    return {"Authorization": f"Bearer {token}"}


async def _put(api, body):
    return await api.client.put(URL, json=body, headers=api.headers)


async def test_settings_enforce_jwt_and_operator_role(api_context):
    """Проверяет регистрацию маршрута, 401 без JWT, 403 не-оператору и отсутствие аудита."""
    app = api_context.application
    assert isinstance(app.state.post_login_notification, PostLoginNotificationService)
    assert {"get", "put"} <= set(app.openapi()["paths"][URL])
    current = (await api_context.client.get(URL, headers=api_context.headers)).json()
    assert current["revision"] == 0 and current["enabled"] is False
    assert not any(
        current[field] for field in ("account_text", "guest_text", "qr_url", "updated_at")
    )
    for headers in (
        {},
        {"Authorization": "Bearer invalid.jwt.token"},
        {"Authorization": "Basic ZGV2Om9w"},
    ):
        assert (await api_context.client.get(URL, headers=headers)).status_code == 401
        assert (await api_context.client.put(URL, json=VALID, headers=headers)).status_code == 401
    for subject_type, permissions in (
        (SubjectType.UPDATER, {"settings.manage"}),
        (SubjectType.CLIENT, {"*"}),
    ):
        principal = Principal("non-operator", subject_type, frozenset(), frozenset(permissions))
        headers = _headers_for(api_context, principal)
        assert (await api_context.client.get(URL, headers=headers)).status_code == 403
        assert (await api_context.client.put(URL, json=VALID, headers=headers)).status_code == 403
    assert _audit_events(api_context) == []


async def test_settings_reject_empty_broken_json_and_wrong_types(api_context):
    """Проверяет, что пустое, битрое JSON-тело и неверные типы полей дают 400 без аудита."""
    json_headers = {**api_context.headers, "Content-Type": "application/json"}
    for content in (b"", b"null", b"[]", b"{broken", b'{"enabled": true'):
        response = await api_context.client.put(URL, content=content, headers=json_headers)
        assert response.status_code == 400, content
        assert response.json()["code"] == "invalid_argument"
    for field, value in (
        ("enabled", None),
        ("enabled", "true"),
        ("account_text", None),
        ("account_text", 42),
        ("guest_text", ["a"]),
        ("qr_url", 42),
    ):
        assert (await _put(api_context, {**VALID, field: value})).status_code == 400
    assert _audit_events(api_context) == []


async def test_settings_validate_texts_newlines_controls_and_lengths(api_context):
    """Проверяет обязательность текстов, перевод строки, управляющие символы и длину 511/512/513."""
    for body in (
        {**VALID, "account_text": "   "},
        {**VALID, "guest_text": ""},
        {**VALID, "account_text": "a\x00b"},
        {**VALID, "account_text": "a\x1bb"},
        {**VALID, "guest_text": "a\x7fb"},
        {**VALID, "guest_text": "a\vb"},
    ):
        assert (await _put(api_context, body)).status_code == 400
    multiline = "Первая\nВторая\nТретья"
    saved = await _put(api_context, {**VALID, "account_text": multiline, "guest_text": multiline})
    assert saved.json()["account_text"] == saved.json()["guest_text"] == multiline
    for length in (511, 512):
        for field in ("account_text", "guest_text"):
            response = await _put(api_context, {**VALID, field: "а" * length})
            assert response.status_code == 200 and len(response.json()[field]) == length
    for field in ("account_text", "guest_text"):
        assert (await _put(api_context, {**VALID, field: "а" * 513})).status_code == 400


async def test_settings_validate_qr_url_scheme_spaces_control_and_length(api_context):
    """Проверяет абсолютный HTTP/HTTPS URL, запрет пробелов и границу 1024/1025 символов."""
    prefix = "https://example.com/"
    max_url = prefix + "a" * (1024 - len(prefix))
    for url in ("", "http://example.com", "HTTPS://example.com/path?x=1&y=2", max_url):
        response = await _put(api_context, {**VALID, "qr_url": url})
        assert response.status_code == 200 and response.json()["qr_url"] == url
    for url in (
        max_url + "a",
        "https://example.com/a b",
        "https://example.com/a\nb",
        "https://example.com/a\x7f",
        "//example.com",
        "mailto:user@example.com",
        "https:///only-path",
        "http://",
    ):
        response = await _put(api_context, {**VALID, "qr_url": url})
        assert response.status_code == 400, url
        assert response.json()["code"] == "invalid_argument"
    current = await api_context.client.get(URL, headers=api_context.headers)
    assert current.json()["qr_url"] == max_url


async def test_disabled_settings_allow_empty_but_validate_filled_fields(api_context):
    """Проверяет, что выключенная настройка допускает пустые поля и проверяет заполненные."""
    empty = await _put(
        api_context, {"enabled": False, "account_text": "", "guest_text": "", "qr_url": ""}
    )
    assert empty.status_code == 200 and empty.json()["revision"] == 1
    filled = {
        "enabled": False,
        "account_text": "Заполнено",
        "guest_text": "Заполнено",
        "qr_url": "http://example.com/qr",
    }
    saved = await _put(api_context, filled)
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    events = _audit_events(api_context)
    assert len(events) == 2 and events[-1].details == json.dumps(
        filled, sort_keys=True, ensure_ascii=False
    )
    for bad in (
        {**filled, "account_text": "а" * 513},
        {**filled, "guest_text": "a\x00b"},
        {**filled, "qr_url": "ftp://example.com/qr"},
    ):
        assert (await _put(api_context, bad)).status_code == 400
    assert (await api_context.client.get(URL, headers=api_context.headers)).json() == saved.json()
    assert len(_audit_events(api_context)) == 2


async def test_unchanged_put_and_audit_failure_leave_settings_intact(api_context, monkeypatch):
    """Проверяет, что неизменённый PUT и отказ аудита не меняют revision, updated_at и данные."""
    first = await _put(
        api_context, {**VALID, "account_text": "  Текст  ", "guest_text": "  Гость  "}
    )
    assert first.status_code == 200 and first.json()["revision"] == 1
    for body in (
        {**VALID, "account_text": "  Текст  ", "guest_text": "  Гость  "},
        {**VALID, "account_text": "Текст", "guest_text": "Гость"},
    ):
        assert (await _put(api_context, body)).json() == first.json()
    events = _audit_events(api_context)
    assert len(events) == 1
    expected = {
        "enabled": True,
        "account_text": "Текст",
        "guest_text": "Гость",
        "qr_url": VALID["qr_url"],
    }
    assert events[0].details == json.dumps(expected, sort_keys=True, ensure_ascii=False)

    async def fail(event):
        del event
        raise RuntimeError("audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(api_context.application.state.audit_repository, "record", fail)
        with pytest.raises(RuntimeError):
            await _put(api_context, {**VALID, "guest_text": "Новый текст"})
    assert (await api_context.client.get(URL, headers=api_context.headers)).json() == first.json()
    assert len(_audit_events(api_context)) == 1


async def test_concurrent_distinct_puts_keep_revisions_and_audit_consistent(api_context):
    """Проверяет, что параллельные разные PUT дают уникальные revision и полный аудит."""
    bodies = [{**VALID, "account_text": f"Текст {index}"} for index in range(3)]
    responses = await asyncio.gather(*(_put(api_context, body) for body in bodies))
    assert all(response.status_code == 200 for response in responses)
    assert sorted(response.json()["revision"] for response in responses) == [1, 2, 3]
    latest = max((response.json() for response in responses), key=lambda data: data["revision"])
    assert (await api_context.client.get(URL, headers=api_context.headers)).json() == latest
    events = _audit_events(api_context)
    assert len(events) == 3
    assert {json.loads(e.details or "")["account_text"] for e in events} == {
        body["account_text"] for body in bodies
    }
