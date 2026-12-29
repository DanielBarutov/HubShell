from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    String,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.modules.widget_notifications.application.ports import (
    AuditBuilder,
    BudgetValidator,
)
from gameclub_backend.modules.widget_notifications.domain import (
    MAX_QR_URL_LENGTH,
    MAX_TEXT_LENGTH,
    WidgetNotification,
    from_stored,
)

# Общий ключ сериализует проверку бюджета heartbeat для всех записей таблицы.
HEARTBEAT_ADVISORY_LOCK_KEY = 750_105_2026


class WidgetNotificationBase(DeclarativeBase):
    pass


class WidgetNotificationModel(WidgetNotificationBase):
    __tablename__ = "widget_notifications"
    __table_args__ = (
        CheckConstraint(
            "duration_seconds BETWEEN 1 AND 86400",
            name="ck_widget_notifications_duration",
        ),
        CheckConstraint("revision >= 1", name="ck_widget_notifications_revision"),
        CheckConstraint(
            "audience_clients OR audience_guests",
            name="ck_widget_notifications_audience",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    audience_clients: Mapped[bool] = mapped_column(Boolean, nullable=False)
    audience_guests: Mapped[bool] = mapped_column(Boolean, nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(String(MAX_TEXT_LENGTH), nullable=False)
    qr_url: Mapped[str] = mapped_column(
        String(MAX_QR_URL_LENGTH), nullable=False, server_default=""
    )
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def to_domain(self) -> WidgetNotification:
        return from_stored(
            id=self.id,
            enabled=self.enabled,
            audience_clients=self.audience_clients,
            audience_guests=self.audience_guests,
            duration_seconds=self.duration_seconds,
            text=self.text,
            qr_url=self.qr_url,
            revision=self.revision,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    @classmethod
    def from_domain(cls, notification: WidgetNotification) -> WidgetNotificationModel:
        return cls(
            id=notification.id,
            enabled=notification.enabled,
            audience_clients=notification.audience_clients,
            audience_guests=notification.audience_guests,
            duration_seconds=notification.duration_seconds,
            text=notification.text,
            qr_url=notification.qr_url,
            revision=notification.revision,
            created_at=notification.created_at,
            updated_at=notification.updated_at,
        )


class PostgresWidgetNotificationRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def list(self) -> list[WidgetNotification]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(WidgetNotificationModel).order_by(
                    WidgetNotificationModel.created_at,
                    WidgetNotificationModel.id,
                )
            )
            return [row.to_domain() for row in rows]

    async def get(self, notification_id: uuid.UUID) -> WidgetNotification | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(WidgetNotificationModel, notification_id)
            return model.to_domain() if model is not None else None

    @staticmethod
    async def _lock_heartbeat_budget(session: AsyncSession) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": HEARTBEAT_ADVISORY_LOCK_KEY},
        )

    @staticmethod
    async def _read_all(session: AsyncSession) -> list[WidgetNotification]:
        rows = await session.scalars(
            select(WidgetNotificationModel).order_by(
                WidgetNotificationModel.created_at,
                WidgetNotificationModel.id,
            )
        )
        return [row.to_domain() for row in rows]

    async def create_with_audit(
        self,
        notification: WidgetNotification,
        audit_builder: AuditBuilder,
        validate: BudgetValidator | None = None,
    ) -> WidgetNotification:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                await self._lock_heartbeat_budget(session)
                if validate is not None:
                    validate(await self._read_all(session) + [notification], notification)
                model = WidgetNotificationModel.from_domain(notification)
                session.add(model)
                await session.flush()
                event = audit_builder(model.to_domain())
                if event is not None:
                    session.add(AuditEventModel.from_domain(event))
                return model.to_domain()

    async def update_with_audit(
        self,
        notification: WidgetNotification,
        audit_builder: AuditBuilder,
        validate: BudgetValidator | None = None,
    ) -> WidgetNotification | None:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                await self._lock_heartbeat_budget(session)
                # FOR UPDATE сериализует параллельные обновления одной записи.
                result = await session.execute(
                    select(WidgetNotificationModel)
                    .where(WidgetNotificationModel.id == notification.id)
                    .with_for_update()
                )
                model = result.scalar_one_or_none()
                if model is None:
                    return None
                existing = model.to_domain()
                if existing.data_equal(notification):
                    return existing
                if validate is not None:
                    others = [
                        item for item in await self._read_all(session) if item.id != notification.id
                    ]
                    validate(others + [notification], notification)
                for field in (
                    "enabled",
                    "audience_clients",
                    "audience_guests",
                    "duration_seconds",
                    "text",
                    "qr_url",
                    "updated_at",
                ):
                    setattr(model, field, getattr(notification, field))
                model.revision = existing.revision + 1
                await session.flush()
                stored = model.to_domain()
                event = audit_builder(stored)
                if event is not None:
                    session.add(AuditEventModel.from_domain(event))
                return stored

    async def delete_with_audit(
        self,
        notification_id: uuid.UUID,
        audit_builder: AuditBuilder,
    ) -> bool:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                result = await session.execute(
                    select(WidgetNotificationModel)
                    .where(WidgetNotificationModel.id == notification_id)
                    .with_for_update()
                )
                model = result.scalar_one_or_none()
                if model is None:
                    return False
                event = audit_builder(model.to_domain())
                if event is not None:
                    session.add(AuditEventModel.from_domain(event))
                await session.delete(model)
                return True
