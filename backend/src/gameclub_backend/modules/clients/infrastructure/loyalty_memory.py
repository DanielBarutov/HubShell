import asyncio
import datetime
import uuid

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.modules.clients.loyalty import (
    LoyaltyGameInterval,
    LoyaltyPromotion,
    LoyaltyReward,
    promotion_data_equal,
)


class InMemoryLoyaltyRepository:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._mutation_lock = asyncio.Lock()
        self._promotions: dict[uuid.UUID, LoyaltyPromotion] = {}
        self._intervals: dict[
            tuple[uuid.UUID, uuid.UUID, str, datetime.datetime, datetime.datetime],
            LoyaltyGameInterval,
        ] = {}
        self._rewards: dict[tuple[uuid.UUID, uuid.UUID, int], LoyaltyReward] = {}

    async def list_promotions(self) -> list[LoyaltyPromotion]:
        async with self._lock:
            return sorted(
                self._promotions.values(),
                key=lambda promotion: (promotion.created_at, promotion.id),
                reverse=True,
            )

    async def get_promotion(self, promotion_id: uuid.UUID) -> LoyaltyPromotion | None:
        async with self._lock:
            return self._promotions.get(promotion_id)

    async def save_promotion_with_audit(
        self,
        promotion: LoyaltyPromotion,
        audit_event: AuditEvent | None,
        audit: AuditRepository | None,
    ) -> LoyaltyPromotion:
        async with self._mutation_lock:
            async with self._lock:
                existing = self._promotions.get(promotion.id)
                if existing is not None and promotion_data_equal(existing, promotion):
                    return existing
            if audit_event is not None and audit is not None:
                await audit.record(audit_event)
            async with self._lock:
                self._promotions[promotion.id] = promotion
                return promotion

    async def record_game_interval(self, interval: LoyaltyGameInterval) -> None:
        key = (
            interval.client_id,
            interval.session_id,
            interval.game_key,
            interval.started_at,
            interval.ended_at,
        )
        async with self._lock:
            self._intervals.setdefault(key, interval)

    async def read_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        async with self._lock:
            return [
                interval
                for interval in self._intervals.values()
                if interval.client_id == client_id
                and interval.started_at < end_at
                and interval.ended_at > start_at
            ]

    async def read_game_intervals_all(self, client_id: uuid.UUID) -> list[LoyaltyGameInterval]:
        async with self._lock:
            return [
                interval for interval in self._intervals.values() if interval.client_id == client_id
            ]

    async def list_rewards(self, client_id: uuid.UUID) -> list[LoyaltyReward]:
        async with self._lock:
            return sorted(
                (reward for reward in self._rewards.values() if reward.client_id == client_id),
                key=lambda reward: (reward.issued_at, reward.id),
                reverse=True,
            )

    async def save_reward(self, reward: LoyaltyReward) -> LoyaltyReward:
        key = (reward.client_id, reward.promotion_id, reward.achievement_number)
        async with self._lock:
            return self._rewards.setdefault(key, reward)
