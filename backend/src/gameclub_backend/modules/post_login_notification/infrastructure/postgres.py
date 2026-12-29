from __future__ import annotations

import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Integer, String, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.modules.post_login_notification.domain import (
    MAX_QR_URL_LENGTH,
    MAX_TEXT_LENGTH,
    PostLoginNotificationSettings,
)

SETTINGS_ID = 1


class PostLoginNotificationBase(DeclarativeBase):
    pass


class PostLoginNotificationSettingsModel(PostLoginNotificationBase):
    __tablename__ = "post_login_notification_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_post_login_notification_singleton"),
        CheckConstraint("revision >= 0", name="ck_post_login_notification_revision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    account_text: Mapped[str] = mapped_column(String(MAX_TEXT_LENGTH), server_default="")
    guest_text: Mapped[str] = mapped_column(String(MAX_TEXT_LENGTH), server_default="")
    qr_url: Mapped[str] = mapped_column(String(MAX_QR_URL_LENGTH), server_default="")
    revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    updated_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def to_domain(self) -> PostLoginNotificationSettings:
        return PostLoginNotificationSettings(
            enabled=self.enabled,
            account_text=self.account_text,
            guest_text=self.guest_text,
            qr_url=self.qr_url,
            revision=self.revision,
            updated_at=self.updated_at,
        )


class PostgresPostLoginNotificationRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def get(self) -> PostLoginNotificationSettings | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(PostLoginNotificationSettingsModel, SETTINGS_ID)
            return model.to_domain() if model is not None else None

    async def save_with_audit(
        self,
        settings: PostLoginNotificationSettings,
        audit_event: AuditEvent | None,
    ) -> PostLoginNotificationSettings:
        values = {
            "enabled": settings.enabled,
            "account_text": settings.account_text,
            "guest_text": settings.guest_text,
            "qr_url": settings.qr_url,
            "updated_at": settings.updated_at,
        }
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                # RETURNING отличает первый insert от гонки, FOR UPDATE сериализует обновления.
                inserted = await session.execute(
                    pg_insert(PostLoginNotificationSettingsModel)
                    .values(id=SETTINGS_ID, revision=1, **values)
                    .on_conflict_do_nothing(index_elements=[PostLoginNotificationSettingsModel.id])
                    .returning(PostLoginNotificationSettingsModel)
                )
                model = inserted.scalar_one_or_none()
                if model is None:
                    result = await session.execute(
                        select(PostLoginNotificationSettingsModel)
                        .where(PostLoginNotificationSettingsModel.id == SETTINGS_ID)
                        .with_for_update()
                    )
                    model = result.scalar_one()
                    existing = model.to_domain()
                    if existing.data_equal(settings):
                        return existing
                    for field, value in values.items():
                        setattr(model, field, value)
                    model.revision = existing.revision + 1
                if audit_event is not None:
                    session.add(AuditEventModel.from_domain(audit_event))
                return model.to_domain()
