import datetime
import uuid

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.domain import WidgetNotification
from gameclub_backend.modules.widget_notifications.infrastructure.memory import (
    InMemoryWidgetNotificationRepository,
)

NOW = datetime.datetime(2026, 12, 29, 12, tzinfo=datetime.UTC)
QR_PREFIX = "https://example.com/"
OPERATOR = Principal(
    subject_id="widget-notifications-operator",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage"}),
)
NO_PERMISSION = Principal(
    subject_id="cashier-01",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"cashier"}),
    permissions=frozenset({"cashier.manage"}),
)
DEVICE_WITH_STAR = Principal(
    subject_id="device-01",
    subject_type=SubjectType.DEVICE,
    roles=frozenset({"device"}),
    permissions=frozenset({"*"}),
)


def body(**changes: object) -> dict[str, object]:
    """Формирует валидное тело уведомления с переопределением отдельных полей."""
    payload: dict[str, object] = {
        "enabled": True,
        "audience_clients": True,
        "audience_guests": False,
        "duration_seconds": 20,
        "text": "Новое уведомление",
        "qr_url": "https://example.com/promo",
    }
    payload.update(changes)
    return payload


def notification(**changes: object) -> WidgetNotification:
    """Формирует доменную запись уведомления для проверок валидации и аудита."""
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "revision": 1,
        "created_at": NOW,
        "updated_at": NOW,
        **body(),
    }
    values.update(changes)
    return WidgetNotification(**values)  # type: ignore[arg-type]


class Clock:
    """Детерминированные метки времени с шагом в одну секунду."""

    def __init__(self) -> None:
        self._values = iter(NOW + datetime.timedelta(seconds=step) for step in range(100))

    def __call__(self) -> datetime.datetime:
        return next(self._values)


class FailingAudit:
    """Имитирует отказ записи аудита."""

    async def record(self, event: AuditEvent) -> AuditEvent:
        del event
        raise RuntimeError("audit unavailable")


def service(
    audit: InMemoryAuditRepository | FailingAudit | None = None,
) -> WidgetNotificationService:
    """Создаёт сервис на in-memory репозитории с управляемыми часами."""
    repository = InMemoryWidgetNotificationRepository(audit)
    return WidgetNotificationService(repository, audit=audit, clock=Clock())
