from __future__ import annotations

import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Integer, String, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.modules.game_saves.domain import (
    MAX_LOCAL_PATH_LENGTH,
    MAX_SMB_FOLDER_LENGTH,
    GameSavesSettings,
)

SETTINGS_ID = 1


class GameSavesBase(DeclarativeBase):
    pass


class GameSavesSettingsModel(GameSavesBase):
    __tablename__ = "game_saves_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_game_saves_singleton"),
        CheckConstraint("revision >= 0", name="ck_game_saves_revision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    smb_folder: Mapped[str] = mapped_column(String(MAX_SMB_FOLDER_LENGTH), server_default="")
    local_path: Mapped[str] = mapped_column(String(MAX_LOCAL_PATH_LENGTH), server_default="")
    process_names: Mapped[list[str]] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    updated_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def to_domain(self) -> GameSavesSettings:
        return GameSavesSettings(
            enabled=self.enabled,
            smb_folder=self.smb_folder,
            local_path=self.local_path,
            process_names=tuple(self.process_names),
            revision=self.revision,
            updated_at=self.updated_at,
        )


class PostgresGameSavesRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def get(self) -> GameSavesSettings | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(GameSavesSettingsModel, SETTINGS_ID)
            return model.to_domain() if model is not None else None

    async def save_with_audit(
        self,
        settings: GameSavesSettings,
        audit_event: AuditEvent | None,
    ) -> GameSavesSettings:
        values = {
            "enabled": settings.enabled,
            "smb_folder": settings.smb_folder,
            "local_path": settings.local_path,
            "process_names": list(settings.process_names),
            "updated_at": settings.updated_at,
        }
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                # RETURNING отличает первый insert от гонки, FOR UPDATE сериализует обновления.
                inserted = await session.execute(
                    pg_insert(GameSavesSettingsModel)
                    .values(id=SETTINGS_ID, revision=1, **values)
                    .on_conflict_do_nothing(index_elements=[GameSavesSettingsModel.id])
                    .returning(GameSavesSettingsModel)
                )
                model = inserted.scalar_one_or_none()
                if model is None:
                    result = await session.execute(
                        select(GameSavesSettingsModel)
                        .where(GameSavesSettingsModel.id == SETTINGS_ID)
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
