import asyncio
import datetime
import uuid

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.clients.application.bonus import BonusCommand, BonusOperation
from gameclub_backend.modules.clients.bonus import BonusOperationKind
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.clients.loyalty import (
    LoyaltyGameProcess,
    LoyaltyPromotion,
    LoyaltyReward,
    game_process_data_equal,
    loyalty_reward_key,
    loyalty_reward_reason,
    promotion_data_equal,
)


class InMemoryLoyaltyRepository:
    def __init__(self, clients: InMemoryClientRepository) -> None:
        self._lock = asyncio.Lock()
        self._mutation_lock = asyncio.Lock()
        self._clients = clients
        self._promotions: dict[uuid.UUID, LoyaltyPromotion] = {}
        self._game_processes: dict[uuid.UUID, LoyaltyGameProcess] = {}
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

    async def list_game_processes(self) -> list[LoyaltyGameProcess]:
        async with self._lock:
            return sorted(
                self._game_processes.values(),
                key=lambda process: (process.created_at, process.id),
            )

    async def get_game_process(self, process_id: uuid.UUID) -> LoyaltyGameProcess | None:
        async with self._lock:
            return self._game_processes.get(process_id)

    async def get_game_process_by_key(self, key: str) -> LoyaltyGameProcess | None:
        async with self._lock:
            return next(
                (process for process in self._game_processes.values() if process.key == key), None
            )

    async def save_game_process_with_audit(
        self,
        process: LoyaltyGameProcess,
        audit_event: AuditEvent | None,
        audit: AuditRepository | None,
    ) -> LoyaltyGameProcess:
        async with self._mutation_lock:
            async with self._lock:
                existing = self._game_processes.get(process.id)
                if existing is not None and game_process_data_equal(existing, process):
                    return existing
                for other in self._game_processes.values():
                    if other.id == process.id:
                        continue
                    if other.key == process.key or other.process_name == process.process_name:
                        raise ApplicationError(ErrorCode.CONFLICT, "Процесс уже существует")
            if audit_event is not None and audit is not None:
                await audit.record(audit_event)
            async with self._lock:
                self._game_processes[process.id] = process
                return process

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

    async def issue_reward_if_active(
        self,
        client_id: uuid.UUID,
        promotion_id: uuid.UUID,
        achievement_number: int,
        now: datetime.datetime,
    ) -> tuple[BonusOperation, LoyaltyReward] | None:
        async with self._mutation_lock:
            async with self._lock:
                promotion = self._promotions.get(promotion_id)
            if promotion is None or not promotion.active:
                return None
            command = BonusCommand(
                client_id,
                BonusOperationKind.ADJUST,
                promotion.reward_cents,
                "loyalty",
                loyalty_reward_reason(promotion_id, achievement_number),
                loyalty_reward_key(client_id, promotion_id, achievement_number),
            )
            operation = await self._clients.apply_bonus_operation(command, now)
            key = (client_id, promotion_id, achievement_number)
            reward = self._rewards.get(key)
            if reward is None:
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
                self._rewards[key] = reward
            return operation, reward
