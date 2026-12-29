import asyncio
import json
import uuid

import pytest

from _widget_notification_helpers import (
    DEVICE_WITH_STAR,
    NO_PERMISSION,
    NOW,
    OPERATOR,
    QR_PREFIX,
    Clock,
    FailingAudit,
    body,
    notification,
    service,
)
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.infrastructure.memory import (
    InMemoryWidgetNotificationRepository,
)

pytestmark = pytest.mark.unit


async def test_service_requires_operator_with_settings_manage() -> None:
    """Проверяет, что все операции сервиса требуют оператора с правом settings.manage."""
    target = service()
    created = await target.create(OPERATOR, **body())  # type: ignore[arg-type]
    for principal in (NO_PERMISSION, DEVICE_WITH_STAR):
        with pytest.raises(ApplicationError) as error:
            await target.list(principal)
        assert error.value.code is ErrorCode.PERMISSION_DENIED
        with pytest.raises(ApplicationError):
            await target.create(principal, **body())  # type: ignore[arg-type]
        with pytest.raises(ApplicationError):
            await target.update(principal, created.id, **body())  # type: ignore[arg-type]
        with pytest.raises(ApplicationError):
            await target.delete(principal, created.id)
    assert len(await target.list(OPERATOR)) == 1


async def test_service_create_update_unchanged_put_delete_and_audit() -> None:
    """Проверяет полный жизненный цикл, revision, timestamps и аудит всех операций."""
    audit = InMemoryAuditRepository()
    target = service(audit)

    created = await target.create(OPERATOR, **body(), request_id="create-req")  # type: ignore[arg-type]
    assert created.revision == 1
    assert created.created_at == created.updated_at == NOW
    assert created.text == "Новое уведомление"
    assert await target.list(OPERATOR) == [created]

    unchanged = await target.update(OPERATOR, created.id, **body(), request_id="noop-req")  # type: ignore[arg-type]
    assert unchanged == created
    assert len(audit.events) == 1

    changed = await target.update(
        OPERATOR,
        created.id,
        **body(text="Обновлённый текст", enabled=False, qr_url=""),  # type: ignore[arg-type]
        request_id="update-req",
    )
    assert changed.revision == 2
    assert changed.created_at == NOW
    assert changed.updated_at > NOW
    assert changed.enabled is False
    assert changed.qr_url == ""

    await target.delete(OPERATOR, created.id, request_id="delete-req")
    assert await target.list(OPERATOR) == []
    assert await target.enabled_notifications() == []

    assert [(event.action, event.status_code) for event in audit.events] == [
        ("widget_notification.created", 201),
        ("widget_notification.updated", 200),
        ("widget_notification.deleted", 204),
    ]
    assert [event.request_id for event in audit.events] == [
        "create-req",
        "update-req",
        "delete-req",
    ]
    for event in audit.events:
        assert event.resource_path == f"/api/v1/widget-notifications/{created.id}"
        assert event.actor_id == OPERATOR.subject_id
        assert event.outcome == "success"
    assert json.loads(audit.events[0].details or "") == {
        "id": str(created.id),
        "enabled": True,
        "audience_clients": True,
        "audience_guests": False,
        "duration_seconds": 20,
        "text": "Новое уведомление",
        "qr_url": QR_PREFIX + "promo",
        "revision": 1,
    }
    assert json.loads(audit.events[1].details or "") == {
        "id": str(created.id),
        "enabled": False,
        "audience_clients": True,
        "audience_guests": False,
        "duration_seconds": 20,
        "text": "Обновлённый текст",
        "qr_url": "",
        "revision": 2,
    }
    assert json.loads(audit.events[2].details or "")["revision"] == 2


async def test_service_truncates_request_id_and_rejects_missing_or_invalid_data() -> None:
    """Проверяет ограничение request_id, ошибки 404/invalid_argument и очистку состояния."""
    audit = InMemoryAuditRepository()
    target = service(audit)
    created = await target.create(OPERATOR, **body(), request_id="r" * 200)  # type: ignore[arg-type]
    assert audit.events[0].request_id == "r" * 128

    with pytest.raises(ApplicationError) as error:
        await target.create(OPERATOR, **body(duration_seconds=0))  # type: ignore[arg-type]
    assert error.value.code is ErrorCode.INVALID_ARGUMENT
    assert len(await target.list(OPERATOR)) == 1

    missing_id = uuid.uuid4()
    with pytest.raises(ApplicationError) as error:
        await target.update(OPERATOR, missing_id, **body())  # type: ignore[arg-type]
    assert error.value.code is ErrorCode.NOT_FOUND
    with pytest.raises(ApplicationError) as error:
        await target.delete(OPERATOR, missing_id)
    assert error.value.code is ErrorCode.NOT_FOUND
    assert len(audit.events) == 1
    assert created in await target.list(OPERATOR)


async def test_service_does_not_persist_changes_when_audit_fails() -> None:
    """Проверяет, что отказ аудита откатывает создание, обновление и удаление в памяти."""
    failing_audit = FailingAudit()
    repository = InMemoryWidgetNotificationRepository(failing_audit)
    target = WidgetNotificationService(repository, audit=failing_audit, clock=Clock())
    with pytest.raises(RuntimeError, match="audit unavailable"):
        await target.create(OPERATOR, **body())  # type: ignore[arg-type]
    assert await repository.list() == []

    stored = notification()
    await repository.create_with_audit(stored, lambda _: None)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        await target.update(OPERATOR, stored.id, **body(text="Другое"))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="audit unavailable"):
        await target.delete(OPERATOR, stored.id)
    assert await repository.get(stored.id) == stored


async def test_service_concurrent_updates_do_not_lose_revisions_or_audits() -> None:
    """Проверяет сериализацию параллельных одинаковых и разных обновлений без потери правок."""
    audit = InMemoryAuditRepository()
    target = service(audit)
    created = await target.create(OPERATOR, **body())  # type: ignore[arg-type]

    identical = await asyncio.gather(
        target.update(OPERATOR, created.id, **body()),  # type: ignore[arg-type]
        target.update(OPERATOR, created.id, **body()),  # type: ignore[arg-type]
    )
    assert identical[0] == identical[1] == created
    assert [event.action for event in audit.events].count("widget_notification.updated") == 0

    different = await asyncio.gather(
        target.update(OPERATOR, created.id, **body(text="Первое")),  # type: ignore[arg-type]
        target.update(OPERATOR, created.id, **body(text="Второе")),  # type: ignore[arg-type]
    )
    assert sorted(item.revision for item in different) == [2, 3]
    final = (await target.list(OPERATOR))[0]
    assert final.revision == 3
    assert final.text in {"Первое", "Второе"}
    updates = [event for event in audit.events if event.action == "widget_notification.updated"]
    assert [json.loads(event.details or "")["revision"] for event in updates] == [2, 3]
