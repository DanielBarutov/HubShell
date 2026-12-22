import datetime
import logging
import typing
import uuid

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.clients.application.bonus import BonusCommand, BonusOperation
from gameclub_backend.modules.clients.application.ports import ClientRepository
from gameclub_backend.modules.clients.application.service import ClientService, UtcClock
from gameclub_backend.modules.clients.bonus import BonusOperationKind
from gameclub_backend.modules.clients.loyalty import (
    GAME_CATALOG,
    MAX_CENTS,
    ClientLoyalty,
    CompletedSession,
    LoyaltyGame,
    LoyaltyGameInterval,
    LoyaltyGameSummary,
    LoyaltyPromotion,
    LoyaltyPromotionProgress,
    LoyaltyReward,
    PromotionCondition,
    loyalty_games,
    max_streak,
    promotion_data_equal,
    total_minutes,
    total_seconds,
    visit_dates,
)

logger = logging.getLogger(__name__)


class LoyaltyRepository(typing.Protocol):
    async def list_promotions(self) -> list[LoyaltyPromotion]:
        """Return promotions, newest first."""

    async def get_promotion(self, promotion_id: uuid.UUID) -> LoyaltyPromotion | None:
        """Return a promotion by id."""

    async def save_promotion_with_audit(
        self,
        promotion: LoyaltyPromotion,
        audit_event: AuditEvent | None,
        audit: AuditRepository | None,
    ) -> LoyaltyPromotion:
        """Persist a promotion and its audit event atomically."""

    async def record_game_interval(self, interval: LoyaltyGameInterval) -> None:
        """Store a confirmed game interval once."""

    async def read_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        """Return confirmed intervals overlapping the period."""

    async def read_game_intervals_all(self, client_id: uuid.UUID) -> list[LoyaltyGameInterval]:
        """Return all confirmed intervals for the client."""

    async def list_rewards(self, client_id: uuid.UUID) -> list[LoyaltyReward]:
        """Return issued rewards for the client, newest first."""

    async def save_reward(self, reward: LoyaltyReward) -> LoyaltyReward:
        """Persist a reward once and return the stored row."""


class LoyaltySessionHistory(typing.Protocol):
    async def read_completed_sessions(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[CompletedSession]:
        """Return completed sessions overlapping the period."""


_LOYALTY_REWARD_PREFIX = "loyalty-reward"


def _loyalty_reward_prefix(client_id: uuid.UUID) -> str:
    return f"{_LOYALTY_REWARD_PREFIX}:{client_id}:"


def _loyalty_reward_key(
    client_id: uuid.UUID, promotion_id: uuid.UUID, achievement_number: int
) -> str:
    return f"{_LOYALTY_REWARD_PREFIX}:{client_id}:{promotion_id}:{achievement_number}"


def _loyalty_reward_reason(promotion_id: uuid.UUID, achievement_number: int) -> str:
    return f"Награда за акцию {promotion_id} #{achievement_number}"


def _is_loyalty_reward_operation(
    operation: BonusOperation,
    client_id: uuid.UUID,
    promotion_id: uuid.UUID,
    achievement_number: int,
) -> bool:
    command = operation.command
    return (
        command.client_id == client_id
        and command.idempotency_key
        == _loyalty_reward_key(client_id, promotion_id, achievement_number)
        and command.kind is BonusOperationKind.ADJUST
        and command.actor_id == "loyalty"
        and command.reason == _loyalty_reward_reason(promotion_id, achievement_number)
        and 1 <= command.amount_cents <= MAX_CENTS
    )


def _parse_loyalty_reward_key(key: str) -> tuple[uuid.UUID, int] | None:
    parts = key.split(":")
    if len(parts) != 4 or parts[0] != _LOYALTY_REWARD_PREFIX:
        return None
    try:
        promotion_id = uuid.UUID(parts[2])
        achievement_number = int(parts[3])
    except (TypeError, ValueError):
        return None
    if achievement_number <= 0:
        return None
    return promotion_id, achievement_number


class LoyaltyService:
    def __init__(
        self,
        repository: LoyaltyRepository,
        clients: ClientService,
        client_repository: ClientRepository,
        sessions: LoyaltySessionHistory,
        clock: UtcClock | None = None,
        audit: AuditRepository | None = None,
    ) -> None:
        self._repository = repository
        self._clients = clients
        self._client_repository = client_repository
        self._sessions = sessions
        self._clock = clock or UtcClock()
        self._audit = audit

    @staticmethod
    def _require_permission(principal: Principal, permission: str, message: str) -> None:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(permission):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, message)

    async def list_games(self, principal: Principal) -> list[LoyaltyGame]:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        return loyalty_games()

    async def list_promotions(self, principal: Principal) -> list[LoyaltyPromotion]:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        return await self._repository.list_promotions()

    async def create_promotion(
        self,
        principal: Principal,
        *,
        title: str,
        starts_at: datetime.datetime,
        ends_at: datetime.datetime,
        condition: PromotionCondition,
        game_key: str | None,
        threshold: int,
        reward_cents: int,
        repeatable: bool,
        active: bool,
    ) -> LoyaltyPromotion:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        now = self._clock.now()
        try:
            promotion = LoyaltyPromotion(
                id=uuid.uuid4(),
                title=title,
                starts_at=starts_at,
                ends_at=ends_at,
                condition=condition,
                game_key=game_key,
                threshold=threshold,
                reward_cents=reward_cents,
                repeatable=repeatable,
                active=active,
                created_at=now,
                updated_at=now,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        event = self._build_audit_event("loyalty_promotion.created", promotion, principal, 201)
        return await self._repository.save_promotion_with_audit(promotion, event, self._audit)

    async def update_promotion(
        self,
        promotion_id: uuid.UUID,
        principal: Principal,
        *,
        title: str,
        starts_at: datetime.datetime,
        ends_at: datetime.datetime,
        condition: PromotionCondition,
        game_key: str | None,
        threshold: int,
        reward_cents: int,
        repeatable: bool,
        active: bool,
    ) -> LoyaltyPromotion:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        existing = await self._repository.get_promotion(promotion_id)
        if existing is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Promotion not found")
        try:
            candidate = LoyaltyPromotion(
                id=existing.id,
                title=title,
                starts_at=starts_at,
                ends_at=ends_at,
                condition=condition,
                game_key=game_key,
                threshold=threshold,
                reward_cents=reward_cents,
                repeatable=repeatable,
                active=active,
                created_at=existing.created_at,
                updated_at=self._clock.now(),
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        if promotion_data_equal(existing, candidate):
            return existing
        event = self._build_audit_event("loyalty_promotion.updated", candidate, principal, 200)
        return await self._repository.save_promotion_with_audit(candidate, event, self._audit)

    async def record_game_interval(
        self,
        client_id: uuid.UUID,
        session_id: uuid.UUID,
        game_key: str,
        started_at: datetime.datetime,
        ended_at: datetime.datetime,
    ) -> None:
        await self._clients.get(client_id)
        try:
            interval = LoyaltyGameInterval(
                id=uuid.uuid4(),
                client_id=client_id,
                session_id=session_id,
                game_key=game_key,
                started_at=started_at,
                ended_at=ended_at,
                confirmed_at=self._clock.now(),
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        await self._repository.record_game_interval(interval)

    async def get_client_loyalty(self, client_id: uuid.UUID, principal: Principal) -> ClientLoyalty:
        self._require_permission(principal, "clients.manage", "Client loyalty is not permitted")
        await self._clients.get(client_id)
        now = self._clock.now()
        all_promotions = await self._repository.list_promotions()
        promotions = [p for p in all_promotions if p.active]
        rewards_before = await self._repository.list_rewards(client_id)
        awarded: dict[uuid.UUID, set[int]] = {}
        for reward in rewards_before:
            awarded.setdefault(reward.promotion_id, set()).add(reward.achievement_number)
        await self._recover_reward_history(client_id, all_promotions, awarded)
        progress_by_promotion: dict[uuid.UUID, int] = {}
        for promotion in promotions:
            progress = await self._progress(client_id, promotion)
            progress_by_promotion[promotion.id] = (
                progress % promotion.threshold
                if promotion.repeatable
                else min(progress, promotion.threshold)
            )
            target = progress // promotion.threshold
            if not promotion.repeatable:
                target = min(target, 1)
            # shortcut: lazy issuance on GET; move to event/background calculation in TASK-82.
            try:
                for number in range(1, target + 1):
                    if number in awarded.get(promotion.id, set()):
                        continue
                    await self._issue_reward(client_id, promotion, number)
            except ApplicationError as error:
                if error.code is not ErrorCode.CONFLICT or "storage limit" not in error.message:
                    raise
                logger.warning(
                    "loyalty_reward_issue_stopped client_id=%s promotion_id=%s reason=%s",
                    client_id,
                    promotion.id,
                    error.message,
                )
        rewards = await self._repository.list_rewards(client_id)
        counts: dict[uuid.UUID, int] = {}
        totals: dict[uuid.UUID, int] = {}
        for reward in rewards:
            counts[reward.promotion_id] = counts.get(reward.promotion_id, 0) + 1
            totals[reward.promotion_id] = totals.get(reward.promotion_id, 0) + reward.reward_cents
        promotion_progress = [
            LoyaltyPromotionProgress(
                promotion=promotion,
                progress=progress_by_promotion[promotion.id],
                awarded_count=counts.get(promotion.id, 0),
                rewarded_cents=totals.get(promotion.id, 0),
                status=promotion.status_at(now),
            )
            for promotion in promotions
        ]
        games = await self._game_summaries(client_id)
        return ClientLoyalty(games=games, promotions=promotion_progress, rewards=rewards)

    async def _progress(self, client_id: uuid.UUID, promotion: LoyaltyPromotion) -> int:
        condition = promotion.condition
        if condition is PromotionCondition.GAME_TIME:
            intervals = await self._repository.read_game_intervals(
                client_id, promotion.starts_at, promotion.ends_at
            )
            return total_minutes(
                (
                    (interval.started_at, interval.ended_at)
                    for interval in intervals
                    if interval.game_key == promotion.game_key
                ),
                promotion.starts_at,
                promotion.ends_at,
            )
        if condition is PromotionCondition.SPEND:
            return await self._client_repository.read_debit_total(
                client_id, promotion.starts_at, promotion.ends_at
            )
        sessions = await self._sessions.read_completed_sessions(
            client_id, promotion.starts_at, promotion.ends_at
        )
        if condition is PromotionCondition.TOTAL_TIME:
            return total_minutes(
                ((session.started_at, session.ended_at) for session in sessions),
                promotion.starts_at,
                promotion.ends_at,
            )
        dates = visit_dates(sessions, promotion.starts_at, promotion.ends_at)
        if condition is PromotionCondition.VISITS:
            return len(dates)
        return max_streak(dates)

    async def _issue_reward(
        self, client_id: uuid.UUID, promotion: LoyaltyPromotion, achievement_number: int
    ) -> None:
        key = _loyalty_reward_key(client_id, promotion.id, achievement_number)
        reason = _loyalty_reward_reason(promotion.id, achievement_number)
        try:
            command = BonusCommand(
                client_id,
                BonusOperationKind.ADJUST,
                promotion.reward_cents,
                "loyalty",
                reason,
                key,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        try:
            operation = await self._clients.apply_bonus_operation(command)
        except ApplicationError as error:
            if error.code is not ErrorCode.CONFLICT:
                raise
            operation = await self._find_existing_reward_operation(
                client_id, promotion.id, achievement_number
            )
            if operation is None:
                raise
        reward = LoyaltyReward(
            id=uuid.uuid4(),
            client_id=client_id,
            promotion_id=promotion.id,
            promotion_title=promotion.title,
            achievement_number=achievement_number,
            reward_cents=operation.command.amount_cents,
            issued_at=operation.created_at,
            bonus_operation_id=operation.id,
        )
        await self._repository.save_reward(reward)

    async def _find_existing_reward_operation(
        self, client_id: uuid.UUID, promotion_id: uuid.UUID, achievement_number: int
    ) -> BonusOperation | None:
        key = _loyalty_reward_key(client_id, promotion_id, achievement_number)
        operations = await self._clients.list_bonus_operations_by_prefix(client_id, key)
        for operation in operations:
            if operation.command.idempotency_key != key:
                continue
            if _is_loyalty_reward_operation(operation, client_id, promotion_id, achievement_number):
                return operation
        return None

    async def _recover_reward_history(
        self,
        client_id: uuid.UUID,
        promotions: list[LoyaltyPromotion],
        awarded: dict[uuid.UUID, set[int]],
    ) -> None:
        titles = {promotion.id: promotion.title for promotion in promotions}
        prefix = _loyalty_reward_prefix(client_id)
        operations = await self._clients.list_bonus_operations_by_prefix(client_id, prefix)
        for operation in operations:
            key = operation.command.idempotency_key
            if not key.startswith(prefix):
                continue
            parsed = _parse_loyalty_reward_key(key)
            if parsed is None:
                continue
            promotion_id, achievement_number = parsed
            if achievement_number in awarded.get(promotion_id, set()):
                continue
            if not _is_loyalty_reward_operation(
                operation, client_id, promotion_id, achievement_number
            ):
                continue
            reward = LoyaltyReward(
                id=uuid.uuid4(),
                client_id=client_id,
                promotion_id=promotion_id,
                promotion_title=titles.get(promotion_id, f"Акция {promotion_id}")[:128],
                achievement_number=achievement_number,
                reward_cents=operation.command.amount_cents,
                issued_at=operation.created_at,
                bonus_operation_id=operation.id,
            )
            await self._repository.save_reward(reward)
            awarded.setdefault(promotion_id, set()).add(achievement_number)

    async def _game_summaries(self, client_id: uuid.UUID) -> list[LoyaltyGameSummary]:
        intervals = await self._repository.read_game_intervals_all(client_id)
        by_game: dict[str, list[tuple[datetime.datetime, datetime.datetime]]] = {}
        for interval in intervals:
            by_game.setdefault(interval.game_key, []).append(
                (interval.started_at, interval.ended_at)
            )
        games = [
            LoyaltyGameSummary(game_key, title, total_seconds(by_game[game_key]) // 60)
            for game_key, title in GAME_CATALOG.items()
            if game_key in by_game
        ]
        return sorted(games, key=lambda game: (-game.minutes, game.game_key))

    def _build_audit_event(
        self,
        action: str,
        promotion: LoyaltyPromotion,
        principal: Principal,
        status_code: int,
    ) -> AuditEvent | None:
        if self._audit is None:
            return None
        return AuditEvent(
            id=uuid.uuid4(),
            actor_id=principal.subject_id.strip() or None,
            action=action,
            resource_path=f"/api/v1/loyalty/promotions/{promotion.id}",
            outcome="success",
            status_code=status_code,
            request_id=None,
            created_at=self._clock.now(),
        )
