import dataclasses
import datetime
import json
import logging
import typing
import uuid

from gameclub_backend.application.audit import AuditEvent, AuditRepository
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.game_catalog import game_name, is_custom_game_key
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.clients.application.bonus import BonusOperation
from gameclub_backend.modules.clients.application.portal import ClientPortalTask
from gameclub_backend.modules.clients.application.ports import ClientRepository
from gameclub_backend.modules.clients.application.service import ClientService, UtcClock
from gameclub_backend.modules.clients.bonus import BonusOperationKind, BonusStorageLimitError
from gameclub_backend.modules.clients.loyalty import (
    MAX_CENTS,
    ClientLoyalty,
    ClientSessions,
    CompletedSession,
    LoyaltyGame,
    LoyaltyGameInterval,
    LoyaltyGameProcess,
    LoyaltyGameProcessConflict,
    LoyaltyGameSummary,
    LoyaltyPromotion,
    LoyaltyPromotionProgress,
    LoyaltyReward,
    PromotionCondition,
    display_reward_promotion_title,
    is_loyalty_reward_reason,
    loyalty_games,
    loyalty_reward_key,
    loyalty_reward_prefix,
    make_game_process,
    parse_loyalty_reward_key,
    promotion_condition_summary,
    promotion_data_equal,
    promotion_progress_unit,
    streak_progress,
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

    async def list_game_processes(self) -> list[LoyaltyGameProcess]:
        """Return custom game processes, oldest first."""

    async def get_game_process(self, process_id: uuid.UUID) -> LoyaltyGameProcess | None:
        """Return a custom game process by id."""

    async def get_game_process_by_key(self, key: str) -> LoyaltyGameProcess | None:
        """Return a custom game process by its server-issued key."""

    async def save_game_process_with_audit(
        self,
        process: LoyaltyGameProcess,
        audit_event: AuditEvent | None,
        audit: AuditRepository | None,
    ) -> LoyaltyGameProcess:
        """Persist a custom game process and its audit event atomically."""

    async def list_rewards(self, client_id: uuid.UUID) -> list[LoyaltyReward]:
        """Return issued rewards for the client, newest first."""

    async def save_reward(self, reward: LoyaltyReward) -> LoyaltyReward:
        """Persist a reward once and return the stored row."""

    async def issue_reward_if_active(
        self,
        client_id: uuid.UUID,
        promotion_id: uuid.UUID,
        achievement_number: int,
        now: datetime.datetime,
    ) -> tuple[BonusOperation, LoyaltyReward] | None:
        """Atomically issue a reward while the promotion is still active."""


class LoyaltySessionHistory(typing.Protocol):
    async def read_client_sessions(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> ClientSessions:
        """Return completed and active sessions from one consistent snapshot."""


class LoyaltyGameIntervalReader(typing.Protocol):
    async def read_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        """Return confirmed COMPLETED-session launch intervals overlapping the period."""

    async def read_live_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        """Return confirmed launch intervals from all sessions overlapping the period."""

    async def read_game_intervals_all(self, client_id: uuid.UUID) -> list[LoyaltyGameInterval]:
        """Return all confirmed game launch intervals for the client."""


MAX_REWARDS_PER_EVALUATION = 100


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
        == loyalty_reward_key(client_id, promotion_id, achievement_number)
        and command.kind is BonusOperationKind.ADJUST
        and command.actor_id == "loyalty"
        and is_loyalty_reward_reason(command.reason, promotion_id, achievement_number)
        and 1 <= command.amount_cents <= MAX_CENTS
    )


class LoyaltyService:
    def __init__(
        self,
        repository: LoyaltyRepository,
        clients: ClientService,
        client_repository: ClientRepository,
        sessions: LoyaltySessionHistory,
        intervals: LoyaltyGameIntervalReader,
        clock: UtcClock | None = None,
        audit: AuditRepository | None = None,
    ) -> None:
        self._repository = repository
        self._clients = clients
        self._client_repository = client_repository
        self._sessions = sessions
        self._intervals = intervals
        self._clock = clock or UtcClock()
        self._audit = audit

    @staticmethod
    def _require_permission(principal: Principal, permission: str, message: str) -> None:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(permission):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, message)

    async def _game_titles(self) -> dict[str, str]:
        titles = {game.key: game.title for game in loyalty_games()}
        titles.update(
            (process.key, process.title) for process in await self._repository.list_game_processes()
        )
        return titles

    async def list_games(self, principal: Principal) -> list[LoyaltyGame]:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        games = loyalty_games()
        games.extend(
            LoyaltyGame(process.key, process.title)
            for process in await self._repository.list_game_processes()
        )
        return games

    async def list_processes(self, principal: Principal) -> list[LoyaltyGameProcess]:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        return await self._repository.list_game_processes()

    async def create_process(
        self,
        principal: Principal,
        *,
        title: str,
        process_name: str,
    ) -> LoyaltyGameProcess:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        now = self._clock.now()
        try:
            process = make_game_process(title=title, process_name=process_name, created_at=now)
        except LoyaltyGameProcessConflict as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        event = self._build_audit_event(
            "loyalty_process.created",
            process.id,
            principal,
            201,
            "processes",
            details=json.dumps(
                {"key": process.key, "active": process.active},
                sort_keys=True,
                ensure_ascii=False,
            ),
        )
        return await self._repository.save_game_process_with_audit(process, event, self._audit)

    async def update_process(
        self,
        process_id: uuid.UUID,
        principal: Principal,
        *,
        active: bool,
    ) -> LoyaltyGameProcess:
        self._require_permission(principal, "settings.manage", "Loyalty settings are not permitted")
        existing = await self._repository.get_game_process(process_id)
        if existing is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Процесс не найден")
        if existing.active == active:
            return existing
        candidate = dataclasses.replace(
            existing,
            active=active,
            revision=existing.revision + 1,
            updated_at=self._clock.now(),
        )
        event = self._build_audit_event(
            "loyalty_process.updated",
            candidate.id,
            principal,
            200,
            "processes",
            details=json.dumps(
                {"key": candidate.key, "active": candidate.active},
                sort_keys=True,
                ensure_ascii=False,
            ),
        )
        return await self._repository.save_game_process_with_audit(candidate, event, self._audit)

    async def device_game_processes(self) -> tuple[tuple[str, str, bool, int], ...]:
        processes = await self._repository.list_game_processes()
        return tuple(
            sorted(
                (process.key, process.process_name, process.active, process.revision)
                for process in processes
            )
        )

    async def _validate_promotion_game_key(self, game_key: str | None) -> None:
        if isinstance(game_key, str) and is_custom_game_key(game_key):
            if await self._repository.get_game_process_by_key(game_key) is None:
                raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Игра задания неизвестна")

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
        await self._validate_promotion_game_key(promotion.game_key)
        event = self._build_audit_event(
            "loyalty_promotion.created", promotion.id, principal, 201, "promotions"
        )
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
            raise ApplicationError(ErrorCode.NOT_FOUND, "Задание не найдено")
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
        await self._validate_promotion_game_key(candidate.game_key)
        if promotion_data_equal(existing, candidate):
            return existing
        event = self._build_audit_event(
            "loyalty_promotion.updated", candidate.id, principal, 200, "promotions"
        )
        return await self._repository.save_promotion_with_audit(candidate, event, self._audit)

    async def get_client_loyalty(self, client_id: uuid.UUID, principal: Principal) -> ClientLoyalty:
        self._require_permission(principal, "clients.manage", "Client loyalty is not permitted")
        await self._clients.get(client_id)
        promotion_progress, rewards = await self._evaluate_promotions(client_id, self._clock.now())
        games = await self._game_summaries(client_id)
        return ClientLoyalty(games=games, promotions=promotion_progress, rewards=rewards)

    async def portal_tasks(self, client_id: uuid.UUID) -> list[ClientPortalTask]:
        await self._clients.get(client_id)
        promotion_progress, _ = await self._evaluate_promotions(client_id, self._clock.now())
        game_titles = await self._game_titles()
        return [
            ClientPortalTask(
                id=str(progress.promotion.id),
                title=progress.promotion.title,
                condition_summary=promotion_condition_summary(progress.promotion, game_titles),
                progress_unit=promotion_progress_unit(progress.promotion.condition),
                progress_value=progress.progress,
                threshold_value=progress.promotion.threshold,
                repeatable=progress.promotion.repeatable,
                deadline_at=progress.promotion.ends_at.isoformat(),
                reward_bonus_cents=progress.promotion.reward_cents,
                awarded_bonus_cents=progress.rewarded_cents,
                award_count=progress.awarded_count,
            )
            for progress in promotion_progress
            if progress.promotion.active and progress.status == "active"
        ]

    async def _evaluate_promotions(
        self, client_id: uuid.UUID, now: datetime.datetime
    ) -> tuple[list[LoyaltyPromotionProgress], list[LoyaltyReward]]:
        all_promotions = await self._repository.list_promotions()
        promotions = [p for p in all_promotions if p.active]
        rewards_before = await self._repository.list_rewards(client_id)
        awarded: dict[uuid.UUID, set[int]] = {}
        for reward in rewards_before:
            awarded.setdefault(reward.promotion_id, set()).add(reward.achievement_number)
        await self._recover_reward_history(client_id, all_promotions, awarded)
        progress_by_promotion: dict[uuid.UUID, int] = {}
        target_by_promotion: dict[uuid.UUID, int] = {}
        for promotion in promotions:
            target, progress = await self._promotion_progress(client_id, promotion, now)
            target_by_promotion[promotion.id] = target
            progress_by_promotion[promotion.id] = progress
        # shortcut: issue at most MAX_REWARDS_PER_EVALUATION new rewards total per read;
        # remaining achievements continue on later reads; move to a background job later.
        issued = 0
        for promotion in promotions:
            if issued >= MAX_REWARDS_PER_EVALUATION:
                break
            target = target_by_promotion[promotion.id]
            try:
                number = 1
                awarded_numbers = awarded.setdefault(promotion.id, set())
                while number <= target and issued < MAX_REWARDS_PER_EVALUATION:
                    if number in awarded_numbers:
                        number += 1
                        continue
                    if not await self._issue_reward(client_id, promotion, number):
                        break
                    awarded_numbers.add(number)
                    issued += 1
                    number += 1
            except ApplicationError as error:
                if error.code is not ErrorCode.CONFLICT or not isinstance(
                    error.__cause__, BonusStorageLimitError
                ):
                    raise
                logger.warning(
                    "loyalty_reward_issue_stopped client_id=%s promotion_id=%s reason=%s",
                    client_id,
                    promotion.id,
                    error.message,
                )
        rewards = await self._repository.list_rewards(client_id)
        promotion_exists: dict[uuid.UUID, bool] = {
            promotion.id: True for promotion in all_promotions
        }
        displayed_rewards: list[LoyaltyReward] = []
        for reward in rewards:
            exists = promotion_exists.get(reward.promotion_id)
            if exists is None and reward.promotion_title == f"Акция {reward.promotion_id}":
                # The promotion may have been created after list_promotions; recheck
                # once per promotion per read so a real title is kept.
                exists = await self._repository.get_promotion(reward.promotion_id) is not None
                promotion_exists[reward.promotion_id] = exists
            title = display_reward_promotion_title(
                reward.promotion_title,
                reward.promotion_id,
                promotion_exists=bool(exists),
            )
            displayed_rewards.append(
                reward
                if title == reward.promotion_title
                else dataclasses.replace(reward, promotion_title=title)
            )
        rewards = displayed_rewards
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
        return promotion_progress, rewards

    async def _promotion_progress(
        self, client_id: uuid.UUID, promotion: LoyaltyPromotion, now: datetime.datetime
    ) -> tuple[int, int]:
        condition = promotion.condition
        if condition is PromotionCondition.STREAK:
            sessions = await self._sessions.read_client_sessions(
                client_id, promotion.starts_at, promotion.ends_at
            )
            completed_sessions = sessions.completed
            active_sessions = sessions.active
            completed_dates = visit_dates(
                completed_sessions, promotion.starts_at, promotion.ends_at
            )
            live_dates = visit_dates(
                list(completed_sessions)
                + [CompletedSession(s.started_at, s.started_at) for s in active_sessions],
                promotion.starts_at,
                promotion.ends_at,
            )
            completed_target, _ = streak_progress(
                completed_dates, promotion.threshold, promotion.repeatable
            )
            live_target, live_remainder = streak_progress(
                live_dates, promotion.threshold, promotion.repeatable
            )
            if promotion.repeatable:
                display = promotion.threshold if live_target > completed_target else live_remainder
            else:
                display = live_remainder
            return completed_target, display
        live_value, completed_value = await self._raw_progress(client_id, promotion, now)
        threshold = promotion.threshold
        if promotion.repeatable:
            target = completed_value // threshold
            display = min(max(live_value - target * threshold, 0), threshold)
            return target, display
        target = min(completed_value // threshold, 1)
        return target, min(live_value, threshold)

    async def _raw_progress(
        self, client_id: uuid.UUID, promotion: LoyaltyPromotion, now: datetime.datetime
    ) -> tuple[int, int]:
        condition = promotion.condition
        if condition is PromotionCondition.GAME_TIME:
            completed_intervals = await self._intervals.read_game_intervals(
                client_id, promotion.starts_at, promotion.ends_at
            )
            live_intervals = await self._intervals.read_live_game_intervals(
                client_id, promotion.starts_at, promotion.ends_at
            )
            return (
                total_minutes(
                    (
                        (interval.started_at, interval.ended_at)
                        for interval in live_intervals
                        if interval.game_key == promotion.game_key
                    ),
                    promotion.starts_at,
                    promotion.ends_at,
                ),
                total_minutes(
                    (
                        (interval.started_at, interval.ended_at)
                        for interval in completed_intervals
                        if interval.game_key == promotion.game_key
                    ),
                    promotion.starts_at,
                    promotion.ends_at,
                ),
            )
        if condition is PromotionCondition.SPEND:
            debits = await self._client_repository.read_debits(
                client_id, promotion.starts_at, promotion.ends_at
            )
            active_sessions = (
                await self._sessions.read_client_sessions(
                    client_id, promotion.starts_at, promotion.ends_at
                )
            ).active
            live_value = sum(debit.paid_cents for debit in debits)
            completed_value = sum(
                debit.paid_cents
                for debit in debits
                if not any(session.started_at <= debit.created_at for session in active_sessions)
            )
            return live_value, completed_value
        sessions = await self._sessions.read_client_sessions(
            client_id, promotion.starts_at, promotion.ends_at
        )
        completed_sessions = sessions.completed
        active_sessions = sessions.active
        if condition is PromotionCondition.TOTAL_TIME:
            completed_intervals = [
                (session.started_at, session.ended_at) for session in completed_sessions
            ]
            live_intervals = completed_intervals + [
                (session.started_at, now) for session in active_sessions
            ]
            return (
                total_minutes(live_intervals, promotion.starts_at, promotion.ends_at),
                total_minutes(completed_intervals, promotion.starts_at, promotion.ends_at),
            )
        completed_dates = visit_dates(completed_sessions, promotion.starts_at, promotion.ends_at)
        live_dates = visit_dates(
            list(completed_sessions)
            + [CompletedSession(s.started_at, s.started_at) for s in active_sessions],
            promotion.starts_at,
            promotion.ends_at,
        )
        return len(live_dates), len(completed_dates)

    async def _issue_reward(
        self, client_id: uuid.UUID, promotion: LoyaltyPromotion, achievement_number: int
    ) -> bool:
        try:
            try:
                outcome = await self._repository.issue_reward_if_active(
                    client_id, promotion.id, achievement_number, self._clock.now()
                )
            except ApplicationError:
                raise
            except ValueError as error:
                code = (
                    ErrorCode.NOT_FOUND if str(error) == "Client not found" else ErrorCode.CONFLICT
                )
                raise ApplicationError(code, str(error)) from error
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
            return True
        return outcome is not None

    async def _find_existing_reward_operation(
        self, client_id: uuid.UUID, promotion_id: uuid.UUID, achievement_number: int
    ) -> BonusOperation | None:
        key = loyalty_reward_key(client_id, promotion_id, achievement_number)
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
        prefix = loyalty_reward_prefix(client_id)
        operations = await self._clients.list_bonus_operations_by_prefix(client_id, prefix)
        for operation in operations:
            key = operation.command.idempotency_key
            if not key.startswith(prefix):
                continue
            parsed = parse_loyalty_reward_key(key)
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
                promotion_title=titles.get(promotion_id, f"Задание {promotion_id}")[:128],
                achievement_number=achievement_number,
                reward_cents=operation.command.amount_cents,
                issued_at=operation.created_at,
                bonus_operation_id=operation.id,
            )
            await self._repository.save_reward(reward)
            awarded.setdefault(promotion_id, set()).add(achievement_number)

    async def _game_summaries(self, client_id: uuid.UUID) -> list[LoyaltyGameSummary]:
        intervals = await self._intervals.read_game_intervals_all(client_id)
        by_game: dict[str, list[tuple[datetime.datetime, datetime.datetime]]] = {}
        for interval in intervals:
            by_game.setdefault(interval.game_key, []).append(
                (interval.started_at, interval.ended_at)
            )
        titles = await self._game_titles()
        games = [
            LoyaltyGameSummary(
                game_key,
                titles.get(game_key) or game_name(game_key),
                total_seconds(spans) // 60,
            )
            for game_key, spans in by_game.items()
        ]
        return sorted(games, key=lambda game: (-game.minutes, game.game_key))

    def _build_audit_event(
        self,
        action: str,
        entity_id: uuid.UUID,
        principal: Principal,
        status_code: int,
        resource: str,
        *,
        details: str | None = None,
    ) -> AuditEvent | None:
        if self._audit is None:
            return None
        return AuditEvent(
            id=uuid.uuid4(),
            actor_id=principal.subject_id.strip() or None,
            action=action,
            resource_path=f"/api/v1/loyalty/{resource}/{entity_id}",
            outcome="success",
            status_code=status_code,
            request_id=None,
            created_at=self._clock.now(),
            details=details,
        )
