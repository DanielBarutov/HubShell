import datetime
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.modules.post_login_notification.domain import PostLoginNotificationSettings
from gameclub_backend.modules.post_login_notification.infrastructure.postgres import (
    PostgresPostLoginNotificationRepository,
    PostLoginNotificationBase,
)

pytestmark = pytest.mark.postgres


@pytest.mark.postgres
async def test_post_login_notification_postgres_repository_atomic_audit():
    """Проверяет сохранение строки настроек и аудита в PostgreSQL."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip(
            "Set GAMECLUB_TEST_POSTGRES_DSN to run post-login notification PostgreSQL tests"
        )
    engine = create_async_engine(dsn)
    audit_id = uuid.uuid4()
    now = datetime.datetime.now(datetime.UTC)
    body = {
        "enabled": True,
        "account_text": "Добро пожаловать",
        "guest_text": "Бонусы после входа",
        "qr_url": "https://example.com/qr",
    }
    event = AuditEvent(
        audit_id,
        "notification-operator",
        "post_login_notification.settings_updated",
        "/api/v1/post-login-notification/settings",
        "success",
        200,
        None,
        now,
        "{}",
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(PostLoginNotificationBase.metadata.create_all)
        repository = PostgresPostLoginNotificationRepository(lambda: engine)
        assert await repository.get() is None
        saved = await repository.save_with_audit(
            PostLoginNotificationSettings(**body, revision=1, updated_at=now), event
        )
        assert saved.revision == 1 and await repository.get() == saved
        assert (
            await repository.save_with_audit(
                PostLoginNotificationSettings(**body, revision=2, updated_at=now), None
            )
            == saved
        )
        changed = await repository.save_with_audit(
            PostLoginNotificationSettings(**{**body, "enabled": False}, revision=2, updated_at=now),
            None,
        )
        assert changed.revision == 2 and await repository.get() == changed
        async with engine.begin() as connection:
            assert (
                await connection.scalar(
                    text("SELECT details FROM audit_events WHERE id = :id"), {"id": audit_id}
                )
                == "{}"
            )
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM audit_events WHERE id = :id"), {"id": audit_id}
            )
            await connection.execute(
                text("DELETE FROM post_login_notification_settings WHERE id = 1")
            )
        await engine.dispose()
