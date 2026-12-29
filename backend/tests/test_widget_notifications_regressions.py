import asyncio
import io

import pytest
import qrcode

from _widget_notification_helpers import OPERATOR, Clock, body, notification
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.widget_notifications.application import service as service_module
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.infrastructure.memory import (
    InMemoryWidgetNotificationRepository,
)

pytestmark = pytest.mark.unit

URL_A = "https://example.com/qr-a"
URL_B = "https://example.com/qr-b"


def _render_png(url: str) -> bytes:
    qr = qrcode.QRCode()
    qr.add_data(url)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buffer, format="PNG")
    return buffer.getvalue()


async def test_qr_cache_uses_new_url_after_unchanged_put_and_update() -> None:
    """Проверяет, что кэш QR после create → неизменённый PUT → update отдаёт PNG новой ссылки."""
    audit = InMemoryAuditRepository()
    repository = InMemoryWidgetNotificationRepository(audit)
    target = WidgetNotificationService(repository, audit=audit, clock=Clock())

    created = await target.create(OPERATOR, **body(qr_url=URL_A))  # type: ignore[arg-type]
    png_a = target.qr_png(created)
    assert png_a == _render_png(URL_A)

    unchanged = await target.update(OPERATOR, created.id, **body(qr_url=URL_A))  # type: ignore[arg-type]
    assert unchanged.revision == 1
    assert unchanged.qr_url == URL_A
    assert [event.action for event in audit.events] == ["widget_notification.created"]

    updated = await target.update(OPERATOR, created.id, **body(qr_url=URL_B))  # type: ignore[arg-type]
    assert updated.revision == 2
    assert [event.action for event in audit.events] == [
        "widget_notification.created",
        "widget_notification.updated",
    ]

    enabled = await target.enabled_notifications()
    assert len(enabled) == 1
    assert enabled[0].qr_url == URL_B
    png_b = target.qr_png(enabled[0])
    assert png_b != png_a
    assert png_b == _render_png(URL_B)
    assert target.qr_png(created) == png_a


async def test_concurrent_creates_under_budget_allow_only_one_and_one_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет, что гонка двух create на бюджет для одной записи пропускает ровно одну."""
    monkeypatch.setattr(service_module, "HEARTBEAT_BUDGET_BYTES", 110)
    monkeypatch.setattr(service_module, "HEARTBEAT_OVERHEAD_BYTES", 64)
    audit = InMemoryAuditRepository()
    repository = InMemoryWidgetNotificationRepository(audit)
    target = WidgetNotificationService(repository, audit=audit, clock=Clock())
    payload = body(text="a" * 10, qr_url="")

    results = await asyncio.gather(
        target.create(OPERATOR, **payload),  # type: ignore[arg-type]
        target.create(OPERATOR, **payload),  # type: ignore[arg-type]
        return_exceptions=True,
    )
    successes = [item for item in results if not isinstance(item, Exception)]
    errors = [item for item in results if isinstance(item, Exception)]
    assert len(successes) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], ApplicationError)
    assert errors[0].code is ErrorCode.INVALID_ARGUMENT
    assert len(await repository.list()) == 1
    assert [event.action for event in audit.events] == ["widget_notification.created"]


async def test_unchanged_put_bypasses_budget_while_changing_put_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет, что неизменённый PUT обходит бюджет, а изменение сверх лимита отклоняется."""
    monkeypatch.setattr(service_module, "HEARTBEAT_BUDGET_BYTES", 110)
    monkeypatch.setattr(service_module, "HEARTBEAT_OVERHEAD_BYTES", 64)
    audit = InMemoryAuditRepository()
    repository = InMemoryWidgetNotificationRepository(audit)
    target = WidgetNotificationService(repository, audit=audit, clock=Clock())
    payload = body(text="a" * 10, qr_url="")

    created = await target.create(OPERATOR, **payload)  # type: ignore[arg-type]
    unchanged = await target.update(OPERATOR, created.id, **payload)  # type: ignore[arg-type]
    assert unchanged == created
    with pytest.raises(ApplicationError) as error:
        await target.update(OPERATOR, created.id, **body(text="a" * 11, qr_url=""))  # type: ignore[arg-type]
    assert error.value.code is ErrorCode.INVALID_ARGUMENT
    assert await repository.get(created.id) == created
    assert [event.action for event in audit.events] == ["widget_notification.created"]

    # Уже превышенный бюджет: добавляем записи в обход валидатора.
    audit.events.clear()
    seeded = notification(text="a" * 10, qr_url="", enabled=True)
    await repository.create_with_audit(seeded, lambda _: None)
    await repository.create_with_audit(
        notification(text="b" * 10, qr_url="", enabled=True), lambda _: None
    )
    unchanged_at_excess = await target.update(
        OPERATOR,
        seeded.id,
        **body(text="a" * 10, qr_url=""),  # type: ignore[arg-type]
    )
    assert unchanged_at_excess == seeded
    with pytest.raises(ApplicationError) as error:
        await target.update(
            OPERATOR,
            seeded.id,
            **body(text="a" * 9, qr_url=""),  # type: ignore[arg-type]
        )
    assert error.value.code is ErrorCode.INVALID_ARGUMENT
    assert audit.events == []
