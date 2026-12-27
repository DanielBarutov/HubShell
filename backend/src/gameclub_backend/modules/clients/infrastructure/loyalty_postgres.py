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
    UniqueConstraint,
    select,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.game_catalog import is_custom_game_key, is_known_game
from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.modules.clients.application.bonus import BonusCommand, BonusOperation
from gameclub_backend.modules.clients.bonus import BonusOperationKind
from gameclub_backend.modules.clients.infrastructure.bonus_postgres import apply_bonus_locked
from gameclub_backend.modules.clients.infrastructure.postgres import ClientModel
from gameclub_backend.modules.clients.loyalty import (
    LoyaltyGameProcess,
    LoyaltyPromotion,
    LoyaltyReward,
    PromotionCondition,
    game_process_data_equal,
    loyalty_reward_key,
    loyalty_reward_reason,
    promotion_data_equal,
)


class LoyaltyBase(DeclarativeBase):
    pass


class LoyaltyPromotionModel(LoyaltyBase):
    __tablename__ = "client_loyalty_promotions"
    __table_args__ = (
        CheckConstraint(
            "condition IN ('game_time', 'total_time', 'visits', 'streak', 'spend')",
            name="ck_loyalty_promotion_condition",
        ),
        CheckConstraint(
            "threshold > 0 AND reward_cents > 0 AND reward_cents <= 1000000000000"
            " AND ends_at > starts_at",
            name="ck_loyalty_promotion_bounds",
        ),
        CheckConstraint(
            "(condition = 'game_time') = (game_key IS NOT NULL)",
            name="ck_loyalty_promotion_game_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    title: Mapped[str] = mapped_column(String(128))
    starts_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    condition: Mapped[str] = mapped_column(String(32))
    game_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    threshold: Mapped[int] = mapped_column(BigInteger)
    reward_cents: Mapped[int] = mapped_column(BigInteger)
    repeatable: Mapped[bool] = mapped_column(Boolean)
    active: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))

    def to_domain(self) -> LoyaltyPromotion:
        return LoyaltyPromotion(
            id=self.id,
            title=self.title,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            condition=PromotionCondition(self.condition),
            game_key=self.game_key,
            threshold=self.threshold,
            reward_cents=self.reward_cents,
            repeatable=self.repeatable,
            active=self.active,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    @classmethod
    def from_domain(cls, promotion: LoyaltyPromotion) -> LoyaltyPromotionModel:
        return cls(
            id=promotion.id,
            title=promotion.title,
            starts_at=promotion.starts_at,
            ends_at=promotion.ends_at,
            condition=promotion.condition.value,
            game_key=promotion.game_key,
            threshold=promotion.threshold,
            reward_cents=promotion.reward_cents,
            repeatable=promotion.repeatable,
            active=promotion.active,
            created_at=promotion.created_at,
            updated_at=promotion.updated_at,
        )


class LoyaltyRewardModel(LoyaltyBase):
    __tablename__ = "client_loyalty_rewards"
    __table_args__ = (
        UniqueConstraint(
            "client_id",
            "promotion_id",
            "achievement_number",
            name="uq_loyalty_reward_achievement",
        ),
        CheckConstraint(
            "achievement_number > 0 AND reward_cents > 0",
            name="ck_loyalty_reward_bounds",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    promotion_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    promotion_title: Mapped[str] = mapped_column(String(128))
    achievement_number: Mapped[int] = mapped_column(Integer)
    reward_cents: Mapped[int] = mapped_column(BigInteger)
    issued_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    bonus_operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))

    def to_domain(self) -> LoyaltyReward:
        return LoyaltyReward(
            id=self.id,
            client_id=self.client_id,
            promotion_id=self.promotion_id,
            promotion_title=self.promotion_title,
            achievement_number=self.achievement_number,
            reward_cents=self.reward_cents,
            issued_at=self.issued_at,
            bonus_operation_id=self.bonus_operation_id,
        )


class LoyaltyGameProcessModel(LoyaltyBase):
    __tablename__ = "client_loyalty_game_processes"
    __table_args__ = (
        CheckConstraint(
            "btrim(title) <> '' AND length(title) <= 128",
            name="ck_loyalty_process_title",
        ),
        CheckConstraint(
            "btrim(process_name) <> '' AND length(process_name) <= 128"
            " AND process_name LIKE '%.exe'",
            name="ck_loyalty_process_name",
        ),
        CheckConstraint("revision >= 1", name="ck_loyalty_process_revision"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    key: Mapped[str] = mapped_column(String(32), unique=True)
    title: Mapped[str] = mapped_column(String(128))
    process_name: Mapped[str] = mapped_column(String(128), unique=True)
    active: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(BigInteger, server_default="1")

    def to_domain(self) -> LoyaltyGameProcess:
        return LoyaltyGameProcess(
            id=self.id,
            key=self.key,
            title=self.title,
            process_name=self.process_name,
            active=self.active,
            created_at=self.created_at,
            updated_at=self.updated_at,
            revision=self.revision,
        )

    @classmethod
    def from_domain(cls, process: LoyaltyGameProcess) -> LoyaltyGameProcessModel:
        return cls(
            id=process.id,
            key=process.key,
            title=process.title,
            process_name=process.process_name,
            active=process.active,
            created_at=process.created_at,
            updated_at=process.updated_at,
            revision=process.revision,
        )


class PostgresLoyaltyGameKeyValidator:
    """Определяет состояние добавленного оператором процесса в транзакции факта."""

    async def state(self, transaction: AsyncSession, game_key: str) -> str:
        if is_known_game(game_key):
            return "active"
        if not is_custom_game_key(game_key):
            return "unknown"
        active = await transaction.scalar(
            select(LoyaltyGameProcessModel.active).where(LoyaltyGameProcessModel.key == game_key)
        )
        if active is None:
            return "unknown"
        return "active" if active else "inactive"

    async def accepts(self, transaction: AsyncSession, game_key: str) -> bool:
        return await self.state(transaction, game_key) == "active"


class PostgresLoyaltyRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def list_promotions(self) -> list[LoyaltyPromotion]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(LoyaltyPromotionModel).order_by(
                    LoyaltyPromotionModel.created_at.desc(), LoyaltyPromotionModel.id.desc()
                )
            )
            return [row.to_domain() for row in rows]

    async def get_promotion(self, promotion_id: uuid.UUID) -> LoyaltyPromotion | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(LoyaltyPromotionModel, promotion_id)
            return model.to_domain() if model else None

    async def save_promotion_with_audit(
        self,
        promotion: LoyaltyPromotion,
        audit_event: AuditEvent | None,
        audit: AuditRepository | None,
    ) -> LoyaltyPromotion:
        del audit
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                model = await session.get(LoyaltyPromotionModel, promotion.id, with_for_update=True)
                if model is None:
                    session.add(LoyaltyPromotionModel.from_domain(promotion))
                else:
                    existing = model.to_domain()
                    if promotion_data_equal(existing, promotion):
                        return existing
                    model.title = promotion.title
                    model.starts_at = promotion.starts_at
                    model.ends_at = promotion.ends_at
                    model.condition = promotion.condition.value
                    model.game_key = promotion.game_key
                    model.threshold = promotion.threshold
                    model.reward_cents = promotion.reward_cents
                    model.repeatable = promotion.repeatable
                    model.active = promotion.active
                    model.updated_at = promotion.updated_at
                if audit_event is not None:
                    session.add(AuditEventModel.from_domain(audit_event))
                return promotion

    async def list_game_processes(self) -> list[LoyaltyGameProcess]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(LoyaltyGameProcessModel).order_by(
                    LoyaltyGameProcessModel.created_at, LoyaltyGameProcessModel.id
                )
            )
            return [row.to_domain() for row in rows]

    async def get_game_process(self, process_id: uuid.UUID) -> LoyaltyGameProcess | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(LoyaltyGameProcessModel, process_id)
            return model.to_domain() if model else None

    async def get_game_process_by_key(self, key: str) -> LoyaltyGameProcess | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(LoyaltyGameProcessModel).where(LoyaltyGameProcessModel.key == key)
            )
            return model.to_domain() if model else None

    async def save_game_process_with_audit(
        self,
        process: LoyaltyGameProcess,
        audit_event: AuditEvent | None,
        audit: AuditRepository | None,
    ) -> LoyaltyGameProcess:
        del audit
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                model = await session.get(LoyaltyGameProcessModel, process.id, with_for_update=True)
                if model is not None:
                    existing = model.to_domain()
                    if game_process_data_equal(existing, process):
                        return existing
                    model.key = process.key
                    model.title = process.title
                    model.process_name = process.process_name
                    model.active = process.active
                    model.updated_at = process.updated_at
                    model.revision = process.revision
                else:
                    session.add(LoyaltyGameProcessModel.from_domain(process))
                if audit_event is not None:
                    session.add(AuditEventModel.from_domain(audit_event))
                try:
                    await session.flush()
                except IntegrityError as error:
                    raise ApplicationError(ErrorCode.CONFLICT, "Процесс уже существует") from error
                return process

    async def list_rewards(self, client_id: uuid.UUID) -> list[LoyaltyReward]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(LoyaltyRewardModel)
                .where(LoyaltyRewardModel.client_id == client_id)
                .order_by(LoyaltyRewardModel.issued_at.desc(), LoyaltyRewardModel.id.desc())
            )
            return [row.to_domain() for row in rows]

    async def save_reward(self, reward: LoyaltyReward) -> LoyaltyReward:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                await session.execute(
                    pg_insert(LoyaltyRewardModel)
                    .values(
                        id=reward.id,
                        client_id=reward.client_id,
                        promotion_id=reward.promotion_id,
                        promotion_title=reward.promotion_title,
                        achievement_number=reward.achievement_number,
                        reward_cents=reward.reward_cents,
                        issued_at=reward.issued_at,
                        bonus_operation_id=reward.bonus_operation_id,
                    )
                    .on_conflict_do_nothing()
                )
                existing = await session.scalar(
                    select(LoyaltyRewardModel).where(
                        LoyaltyRewardModel.client_id == reward.client_id,
                        LoyaltyRewardModel.promotion_id == reward.promotion_id,
                        LoyaltyRewardModel.achievement_number == reward.achievement_number,
                    )
                )
                return existing.to_domain() if existing else reward

    async def issue_reward_if_active(
        self,
        client_id: uuid.UUID,
        promotion_id: uuid.UUID,
        achievement_number: int,
        now: datetime.datetime,
    ) -> tuple[BonusOperation, LoyaltyReward] | None:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                promotion_model = await session.scalar(
                    select(LoyaltyPromotionModel)
                    .where(LoyaltyPromotionModel.id == promotion_id)
                    .with_for_update(read=True)
                )
                if promotion_model is None or not promotion_model.active:
                    return None
                promotion = promotion_model.to_domain()
                command = BonusCommand(
                    client_id,
                    BonusOperationKind.ADJUST,
                    promotion.reward_cents,
                    "loyalty",
                    loyalty_reward_reason(promotion_id, achievement_number),
                    loyalty_reward_key(client_id, promotion_id, achievement_number),
                )
                client = await session.scalar(
                    select(ClientModel).where(ClientModel.id == client_id).with_for_update()
                )
                if client is None:
                    raise ValueError("Client not found")
                operation = await apply_bonus_locked(session, client, command, now)
                reward = LoyaltyReward(
                    id=uuid.uuid4(),
                    client_id=client_id,
                    promotion_id=promotion_id,
                    promotion_title=promotion.title,
                    achievement_number=achievement_number,
                    reward_cents=operation.command.amount_cents,
                    issued_at=operation.created_at,
                    bonus_operation_id=operation.id,
                )
                await session.execute(
                    pg_insert(LoyaltyRewardModel)
                    .values(
                        id=reward.id,
                        client_id=reward.client_id,
                        promotion_id=reward.promotion_id,
                        promotion_title=reward.promotion_title,
                        achievement_number=reward.achievement_number,
                        reward_cents=reward.reward_cents,
                        issued_at=reward.issued_at,
                        bonus_operation_id=reward.bonus_operation_id,
                    )
                    .on_conflict_do_nothing()
                )
                existing = await session.scalar(
                    select(LoyaltyRewardModel).where(
                        LoyaltyRewardModel.client_id == client_id,
                        LoyaltyRewardModel.promotion_id == promotion_id,
                        LoyaltyRewardModel.achievement_number == achievement_number,
                    )
                )
                return operation, existing.to_domain() if existing else reward
