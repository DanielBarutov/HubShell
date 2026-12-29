import asyncio
import json
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from _widget_notification_helpers import OPERATOR, Clock, body
from gameclub_backend.infrastructure.audit_postgres import AuditBase, PostgresAuditRepository
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.infrastructure.postgres import (
    PostgresWidgetNotificationRepository,
    WidgetNotificationBase,
)

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def _pg_body(**changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "text": "Текст из PostgreSQL",
        "qr_url": "https://example.com/pg",
    }
    values.update(changes)
    return body(**values)


async def test_postgres_repository_crud_audit_race_and_legacy_qr() -> None:
    """Проверяет CRUD, аудит, неизменённый PUT, гонку и невалидный QR в PostgreSQL."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run widget notifications PostgreSQL tests")
    engine = create_async_engine(dsn)
    created_ids: list[uuid.UUID] = []
    try:
        async with engine.begin() as connection:
            await connection.run_sync(WidgetNotificationBase.metadata.create_all)
            await connection.run_sync(AuditBase.metadata.create_all)
        repository = PostgresWidgetNotificationRepository(lambda: engine)
        audit_repository = PostgresAuditRepository(lambda: engine)
        service = WidgetNotificationService(repository, audit=audit_repository, clock=Clock())

        created = await service.create(OPERATOR, **_pg_body(), request_id="pg-create")  # type: ignore[arg-type]
        created_ids.append(created.id)
        assert created.revision == 1
        assert await repository.get(created.id) == created

        unchanged = await service.update(OPERATOR, created.id, **_pg_body(), request_id="pg-noop")  # type: ignore[arg-type]
        assert unchanged == created

        changed = await service.update(
            OPERATOR,
            created.id,
            **_pg_body(text="Изменено"),
            request_id="pg-update",  # type: ignore[arg-type]
        )
        assert changed.revision == 2
        assert changed.created_at == created.created_at
        assert changed.updated_at > created.updated_at

        racing = await asyncio.gather(
            service.update(OPERATOR, created.id, **_pg_body(text="Гонка 1")),  # type: ignore[arg-type]
            service.update(OPERATOR, created.id, **_pg_body(text="Гонка 2")),  # type: ignore[arg-type]
        )
        assert sorted(item.revision for item in racing) == [3, 4]
        final = await repository.get(created.id)
        assert final is not None and final.revision == 4
        assert final.text in {"Гонка 1", "Гонка 2"}

        events = await audit_repository.list_recent(100)
        own_events = sorted(
            (
                event
                for event in events
                if event.resource_path.startswith("/api/v1/widget-notifications/")
                and str(created.id) in event.resource_path
            ),
            key=lambda event: event.created_at,
        )
        assert [(e.action, e.status_code) for e in own_events] == [
            ("widget_notification.created", 201),
            ("widget_notification.updated", 200),
            ("widget_notification.updated", 200),
            ("widget_notification.updated", 200),
        ]
        assert json.loads(own_events[0].details or "")["revision"] == 1
        assert json.loads(own_events[-1].details or "")["revision"] == 4
        assert {e.request_id for e in own_events} >= {"pg-create", "pg-update"}

        # Невалидная legacy-ссылка в БД не ломает чтение и heartbeat.
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE widget_notifications SET qr_url = :bad WHERE id = :id"),
                {"bad": "javascript:alert(1)", "id": created.id},
            )
        stored = await repository.get(created.id)
        assert stored is not None and stored.qr_url == ""
        assert await service.enabled_notifications() == [stored]

        await service.delete(OPERATOR, created.id, request_id="pg-delete")
        assert await repository.get(created.id) is None
        recent_after_delete = await audit_repository.list_recent(100)
        assert any(
            e.action == "widget_notification.deleted"
            and e.resource_path == f"/api/v1/widget-notifications/{created.id}"
            for e in recent_after_delete
        )
    finally:
        async with engine.begin() as connection:
            for notification_id in created_ids:
                await connection.execute(
                    text("DELETE FROM widget_notifications WHERE id = :id"),
                    {"id": notification_id},
                )
                await connection.execute(
                    text("DELETE FROM audit_events WHERE resource_path LIKE :path"),
                    {"path": f"/api/v1/widget-notifications/{notification_id}"},
                )
        await engine.dispose()
