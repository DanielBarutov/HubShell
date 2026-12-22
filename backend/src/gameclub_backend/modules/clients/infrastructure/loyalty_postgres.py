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
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.modules.clients.loyalty import (
    LoyaltyGameInterval,
    LoyaltyPromotion,
    LoyaltyReward,
    PromotionCondition,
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


class LoyaltyGameIntervalModel(LoyaltyBase):
    __tablename__ = "client_loyalty_game_intervals"
    __table_args__ = (
        UniqueConstraint(
            "client_id",
            "session_id",
            "game_key",
            "started_at",
            "ended_at",
            name="uq_loyalty_game_interval",
        ),
        CheckConstraint("ended_at > started_at", name="ck_loyalty_game_interval_bounds"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    game_key: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))

    def to_domain(self) -> LoyaltyGameInterval:
        return LoyaltyGameInterval(
            id=self.id,
            client_id=self.client_id,
            session_id=self.session_id,
            game_key=self.game_key,
            started_at=self.started_at,
            ended_at=self.ended_at,
            confirmed_at=self.confirmed_at,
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

    async def record_game_interval(self, interval: LoyaltyGameInterval) -> None:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                await session.execute(
                    pg_insert(LoyaltyGameIntervalModel)
                    .values(
                        id=interval.id,
                        client_id=interval.client_id,
                        session_id=interval.session_id,
                        game_key=interval.game_key,
                        started_at=interval.started_at,
                        ended_at=interval.ended_at,
                        confirmed_at=interval.confirmed_at,
                    )
                    .on_conflict_do_nothing()
                )

    async def read_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(LoyaltyGameIntervalModel).where(
                    LoyaltyGameIntervalModel.client_id == client_id,
                    LoyaltyGameIntervalModel.started_at < end_at,
                    LoyaltyGameIntervalModel.ended_at > start_at,
                )
            )
            return [row.to_domain() for row in rows]

    async def read_game_intervals_all(self, client_id: uuid.UUID) -> list[LoyaltyGameInterval]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(LoyaltyGameIntervalModel).where(
                    LoyaltyGameIntervalModel.client_id == client_id
                )
            )
            return [row.to_domain() for row in rows]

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
