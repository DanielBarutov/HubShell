from __future__ import annotations

import dataclasses
import datetime
import logging
import uuid

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.billing.application.ports import (
    CatalogQuoter,
    ChargeReconciliationRepository,
    ChargeRepository,
    ClientBilling,
    Clock,
    EntitlementMeter,
    MeterRepository,
    SessionLookup,
    WorkstationLookup,
)
from gameclub_backend.modules.billing.domain import (
    ChargeReconciliation,
    MeterStatus,
    ReconciliationStatus,
    RevenueSummary,
    SessionCharge,
    SessionMeter,
)
from gameclub_backend.modules.catalog.domain import BillingMode, Quote, TariffAudience
from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.modules.sessions.domain import SessionStatus
from gameclub_backend.modules.workstations.domain import effective_workstation_group_id

logger = logging.getLogger(__name__)


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class BillingService:
    def __init__(
        self,
        repository: ChargeRepository,
        sessions: SessionLookup,
        workstations: WorkstationLookup,
        clients: ClientBilling,
        catalog: CatalogQuoter,
        clock: Clock | None = None,
        reconciliation: ChargeReconciliationRepository | None = None,
        meter_repository: MeterRepository | None = None,
        entitlements: EntitlementMeter | None = None,
    ) -> None:
        self._repository = repository
        self._sessions = sessions
        self._workstations = workstations
        self._clients = clients
        self._catalog = catalog
        self._clock = clock or UtcClock()
        self._reconciliation = reconciliation
        self._meter_repository = meter_repository
        self._entitlements = entitlements

    async def get_meter(self, session_id: uuid.UUID) -> SessionMeter:
        if self._meter_repository is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "Session metering is not configured",
            )
        meter = await self._meter_repository.get(session_id)
        if meter is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Session meter not found")
        return meter

    async def meter_session(
        self,
        session_id: uuid.UUID,
        now: datetime.datetime | None = None,
        charged_by: str = "system",
        allow_completed: bool = False,
    ) -> SessionMeter | None:
        if self._meter_repository is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "Session metering is not configured",
            )
        async with self._meter_repository.acquire(session_id):
            return await self._meter_session_locked(
                session_id=session_id,
                now=now,
                charged_by=charged_by,
                allow_completed=allow_completed,
            )

    async def _meter_session_locked(
        self,
        session_id: uuid.UUID,
        now: datetime.datetime | None = None,
        charged_by: str = "system",
        allow_completed: bool = False,
    ) -> SessionMeter | None:
        """Charge the monotonic per-minute delta for an active session."""
        if self._meter_repository is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "Session metering is not configured",
            )
        session = await self._sessions.get(session_id)
        if session is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Session not found")
        if session.status is not SessionStatus.ACTIVE and not allow_completed:
            raise ApplicationError(ErrorCode.CONFLICT, "Only an active session can be metered")
        if session.client_id is None:
            return None
        client_id = session.client_id
        workstation = await self._workstations.get(session.workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        moment = now or self._clock.now()
        active_entitlement = None
        if self._entitlements is not None:
            active_entitlement = await self._entitlements.get_active_for_client(session.client_id)
            if (
                active_entitlement is None
                and self._elapsed_minutes(session.started_at, moment) >= session.login_grant_minutes
            ):
                # Пакет может остаться в очереди после окончания login grant,
                # например если покупка совпала с тиком worker. Совместимый
                # оплаченный пакет имеет приоритет над исчерпанием баланса.
                active_entitlement = await self._entitlements.activate_next_compatible(
                    session.client_id,
                    workstation.group_id,
                    moment,
                )
        tariff_id = session.tariff_id
        quote_moment = session.started_at
        if tariff_id is None and active_entitlement is not None:
            tariff_id = active_entitlement.tariff_id
        selected_tariff = (
            await self._catalog.get_tariff(tariff_id) if tariff_id is not None else None
        )
        if (
            selected_tariff is not None
            and selected_tariff.billing_mode is BillingMode.PER_MINUTE
            and (
                not selected_tariff.applies_at(
                    session.started_at,
                    effective_workstation_group_id(workstation.group_id),
                )
                or not await self._catalog.is_tariff_current_for_group(
                    selected_tariff,
                    effective_workstation_group_id(workstation.group_id),
                    session.ended_at or moment,
                )
            )
        ):
            # Сессия может продолжиться после замены snapshot зоны. Для старой
            # сессии используем текущий snapshot, а не пытаемся бесконечно
            # рассчитать цену по архивному или устаревшему тарифу.
            tariff_id = None

        if tariff_id is None:
            fallback_tariff = await self._catalog.find_per_minute_tariff(
                effective_workstation_group_id(workstation.group_id),
                moment,
            )
            if fallback_tariff is not None:
                tariff_id = fallback_tariff.id
                quote_moment = moment
        if tariff_id is None:
            elapsed_minutes = self._elapsed_minutes(session.started_at, moment)
            if session.status is SessionStatus.COMPLETED and self._meter_repository is not None:
                current_meter = await self._meter_repository.get(session.id)
                if current_meter is not None and (
                    current_meter.billed_cents > 0
                    or current_meter.billed_minutes > 0
                    or current_meter.billed_before_discount_cents > 0
                    or current_meter.billed_discount_cents > 0
                ):
                    client = await self._clients.get(session.client_id)
                    return await self._settle_meter_without_tariff(
                        current_meter,
                        now=moment,
                        tariff_id=selected_tariff.id if selected_tariff is not None else None,
                        group_id=effective_workstation_group_id(workstation.group_id),
                        started_at=session.started_at,
                        discount_category=client.discount_category,
                        free_minutes=(
                            selected_tariff.free_minutes if selected_tariff is not None else 0
                        ),
                    )
            if elapsed_minutes >= session.login_grant_minutes:
                raise ApplicationError(ErrorCode.CONFLICT, "Session time exhausted")
            return None
        tariff = await self._catalog.get_tariff(tariff_id)
        if tariff is None:
            return None
        client = await self._clients.get(session.client_id)
        end_at = session.ended_at or moment
        elapsed_minutes = self._elapsed_minutes(session.started_at, end_at)
        current = await self._meter_repository.get(session.id)
        if current is None:
            current = await self._meter_repository.ensure(
                SessionMeter(
                    session_id=session.id,
                    client_id=session.client_id,
                    tariff_id=tariff.id,
                    billed_minutes=0,
                    billed_cents=0,
                    status=MeterStatus.RUNNING,
                    last_operation_id=None,
                    created_at=session.started_at,
                    updated_at=moment,
                )
            )
        if current.status is MeterStatus.EXHAUSTED:
            return current
        package_minutes = current.package_minutes
        active_entitlement_id = current.active_entitlement_id
        package_window_end: datetime.datetime | None = None
        package_delta = 0
        package_consumed_delta = 0
        package_coverage_end: datetime.datetime | None = None
        if self._entitlements is not None:
            # Для всего entitlement нужен один исходный момент. Если брать
            # current.updated_at, reconnect теряет секунды: например, между
            # тиками в 15:18 и 15:34 пропадут 16 секунд до следующей полной
            # минуты пакета. Расход уже сохранён, поэтому каждый тик считает
            # новую дельту от той же границы активации или grant.
            package_anchor = session.started_at
            grant_end = session.started_at + datetime.timedelta(minutes=session.login_grant_minutes)
            package_anchor = max(package_anchor, grant_end)
            if active_entitlement is not None and active_entitlement.activated_at is not None:
                package_anchor = max(package_anchor, active_entitlement.activated_at)
            if active_entitlement is not None:
                package_window_end = active_entitlement.usage_window_ends_at(package_anchor)
            eligible_package_minutes = self._eligible_package_minutes(
                active_entitlement,
                package_anchor,
                end_at,
            )
            consumed_by_active_entitlement = 0
            if (
                active_entitlement is not None
                and current.active_entitlement_id == active_entitlement.id
            ):
                consumed_by_active_entitlement = (
                    active_entitlement.duration_minutes - active_entitlement.remaining_minutes
                )
            package_delta = max(0, eligible_package_minutes - consumed_by_active_entitlement)
            if package_delta:
                package_moment = self._latest_package_moment(
                    active_entitlement,
                    package_anchor,
                    end_at,
                )
                package_result = await self._entitlements.consume_for_session(
                    client_id=session.client_id,
                    zone_id=workstation.group_id,
                    minutes=package_delta,
                    now=package_moment or moment,
                    initial_entitlement_id=(
                        session.entitlement_id if current.package_minutes == 0 else None
                    ),
                )
                package_minutes += package_result.consumed_minutes
                package_consumed_delta = package_result.consumed_minutes
                active_entitlement_id = package_result.active_entitlement_id
            if (
                package_window_end is not None
                and package_window_end <= end_at
                and active_entitlement_id == getattr(active_entitlement, "id", None)
            ):
                await self._entitlements.burn_active_for_client(
                    session.client_id,
                    "usage_window_ended",
                )
                active_entitlement_id = None
                if session.status is SessionStatus.ACTIVE:
                    session = await self._sessions.save(session.stop(package_window_end))
            if active_entitlement is not None and not active_entitlement.time_restricted:
                package_coverage_end = package_anchor + datetime.timedelta(
                    minutes=consumed_by_active_entitlement + package_consumed_delta
                )
        package_progressed = package_minutes > current.package_minutes
        if (
            tariff.billing_mode is BillingMode.PER_MINUTE
            and active_entitlement is not None
            and package_delta == 0
            and not package_progressed
            and active_entitlement_id is None
            and session.status is SessionStatus.ACTIVE
        ):
            if current.active_entitlement_id != active_entitlement.id:
                return await self._meter_repository.save(
                    current.advance(
                        billed_minutes=current.billed_minutes,
                        billed_cents=current.billed_cents,
                        operation_id=current.last_operation_id,
                        now=moment,
                        package_minutes=package_minutes,
                        active_entitlement_id=active_entitlement.id,
                    )
                )
            return current
        package_finished = active_entitlement_id is None and (
            package_progressed or (current.package_minutes > 0 and active_entitlement is None)
        )
        if (
            tariff.billing_mode is not BillingMode.PER_MINUTE
            and package_finished
            and session.status is SessionStatus.ACTIVE
        ):
            fallback_tariff = await self._catalog.find_per_minute_tariff(
                effective_workstation_group_id(workstation.group_id),
                moment,
            )
            if fallback_tariff is not None:
                tariff_id = fallback_tariff.id
                quote_moment = moment
                tariff = fallback_tariff
            else:
                await self._exhaust_meter(
                    current,
                    now=moment,
                    package_minutes=package_minutes,
                    active_entitlement_id=active_entitlement_id,
                )
                raise ApplicationError(ErrorCode.CONFLICT, "Session time exhausted")
        if tariff.billing_mode is not BillingMode.PER_MINUTE:
            if not package_progressed:
                if (
                    session.status is SessionStatus.COMPLETED
                    and current.status is not MeterStatus.SETTLED
                ):
                    return await self._meter_repository.save(
                        current.advance(
                            billed_minutes=current.billed_minutes,
                            billed_cents=current.billed_cents,
                            operation_id=current.last_operation_id,
                            now=moment,
                            status=MeterStatus.SETTLED,
                            package_minutes=package_minutes,
                            active_entitlement_id=active_entitlement_id,
                        )
                    )
                return None
            status = (
                MeterStatus.SETTLED
                if session.status is SessionStatus.COMPLETED
                else MeterStatus.RUNNING
            )
            return await self._meter_repository.save(
                current.advance(
                    billed_minutes=current.billed_minutes,
                    billed_cents=current.billed_cents,
                    operation_id=current.last_operation_id,
                    now=moment,
                    status=status,
                    package_minutes=package_minutes,
                    active_entitlement_id=active_entitlement_id,
                )
            )
        if package_coverage_end is not None:
            billable_minutes = max(
                0,
                int((end_at - package_coverage_end).total_seconds() // 60),
            )
        else:
            billable_minutes = max(
                0,
                elapsed_minutes
                - tariff.free_minutes
                - session.login_grant_minutes
                - package_minutes,
            )
        group_id = effective_workstation_group_id(workstation.group_id)
        next_billed_minutes = max(billable_minutes, current.billed_minutes)
        (
            total_quote_cents,
            total_before_cents,
            total_discount_cents,
            total_discount_bps,
            total_discount_category,
        ) = await self._paid_minutes_quote(
            tariff_id=tariff.id,
            group_id=group_id,
            moment=quote_moment,
            discount_category=client.discount_category,
            paid_minutes=next_billed_minutes,
            free_minutes=tariff.free_minutes,
        )
        (
            previous_quote_cents,
            previous_before_cents,
            previous_discount_cents,
            previous_discount_bps,
            previous_discount_category,
        ) = await self._paid_minutes_quote(
            tariff_id=tariff.id,
            group_id=group_id,
            moment=quote_moment,
            discount_category=client.discount_category,
            paid_minutes=current.billed_minutes,
            free_minutes=tariff.free_minutes,
        )
        incremental_cents = max(0, total_quote_cents - previous_quote_cents)
        incremental_before_cents = max(0, total_before_cents - previous_before_cents)
        incremental_discount_cents = max(0, total_discount_cents - previous_discount_cents)
        meter_before_cents = current.billed_before_discount_cents
        meter_discount_cents = current.billed_discount_cents
        legacy_amounts_restored = False
        if (
            meter_before_cents == 0
            and meter_discount_cents == 0
            and (current.billed_cents > 0 or current.billed_minutes > 0)
        ):
            if previous_quote_cents == current.billed_cents:
                meter_before_cents = previous_before_cents
                meter_discount_cents = previous_discount_cents
                legacy_amounts_restored = True
            elif current.billed_cents > 0:
                meter_before_cents = current.billed_cents
                meter_discount_cents = 0
        target_cents = current.billed_cents + incremental_cents
        target_before_cents = meter_before_cents + incremental_before_cents
        target_discount_cents = meter_discount_cents + incremental_discount_cents
        has_billing_progress = (
            next_billed_minutes > current.billed_minutes
            or incremental_cents > 0
            or incremental_before_cents > 0
            or incremental_discount_cents > 0
        )
        if has_billing_progress:
            applied_discount_bps = total_discount_bps
            applied_discount_category = total_discount_category
        else:
            applied_discount_bps = current.discount_percent_bps
            applied_discount_category = current.discount_category
            if legacy_amounts_restored:
                if applied_discount_bps == 0:
                    applied_discount_bps = previous_discount_bps
                if applied_discount_category is None:
                    applied_discount_category = previous_discount_category
        login_grant_finished_without_package = (
            session.login_grant_minutes > 0
            and elapsed_minutes >= session.login_grant_minutes
            and active_entitlement is None
            and current.package_minutes == 0
        )
        debit_delta_cents = max(0, target_cents - current.billed_cents)
        first_paid_minute_is_unavailable = (
            login_grant_finished_without_package
            and current.billed_minutes == 0
            and billable_minutes == 0
        )
        package_finished_without_fallback_charge = (
            package_finished and package_progressed and debit_delta_cents == 0
        )
        required_cents = debit_delta_cents
        if required_cents == 0 and (
            first_paid_minute_is_unavailable or package_finished_without_fallback_charge
        ):
            # На точной границе нового списания ещё нет, но сервер должен
            # проверить доступность следующей минуты. Нельзя брать для этого
            # всю накопленную стоимость сессии.
            next_quote_cents, _, _, _, _ = await self._paid_minutes_quote(
                tariff_id=tariff.id,
                group_id=group_id,
                moment=quote_moment,
                discount_category=client.discount_category,
                paid_minutes=next_billed_minutes + 1,
                free_minutes=tariff.free_minutes,
            )
            required_cents = max(0, next_quote_cents - total_quote_cents)
        if (
            required_cents > 0
            and (package_finished or login_grant_finished_without_package)
            and active_entitlement_id is None
            and not await self._clients.can_debit(
                client_id,
                required_cents,
                allow_negative_balance=True,
            )
        ):
            logger.warning(
                "session_meter_debit_rejected session_id=%s client_id=%s "
                "required_cents=%s balance_cents=%s target_cents=%s "
                "billed_cents=%s billed_minutes=%s tariff_id=%s",
                session.id,
                session.client_id,
                required_cents,
                client.balance_cents,
                target_cents,
                current.billed_cents,
                current.billed_minutes,
                tariff.id,
            )
            await self._exhaust_meter(
                current,
                now=moment,
                package_minutes=package_minutes,
                active_entitlement_id=active_entitlement_id,
                tariff_id=tariff.id,
            )
            raise ApplicationError(ErrorCode.CONFLICT, "Insufficient balance")
        operation_id: uuid.UUID | None = current.last_operation_id
        if debit_delta_cents > 0:
            client, operation = await self._debit_meter_delta(
                client_id=client_id,
                amount_cents=debit_delta_cents,
                session_id=session.id,
                billed_minutes=next_billed_minutes,
                charged_by=charged_by,
            )
            del client
            operation_id = operation.id
        status = (
            MeterStatus.SETTLED
            if session.status is SessionStatus.COMPLETED
            else MeterStatus.RUNNING
        )
        return await self._meter_repository.save(
            current.advance(
                billed_minutes=next_billed_minutes,
                billed_cents=target_cents,
                operation_id=operation_id,
                now=moment,
                status=status,
                package_minutes=package_minutes,
                active_entitlement_id=active_entitlement_id,
                tariff_id=tariff.id,
                billed_before_discount_cents=target_before_cents,
                billed_discount_cents=target_discount_cents,
                discount_percent_bps=applied_discount_bps,
                discount_category=applied_discount_category,
            )
        )

    async def _settle_meter_without_tariff(
        self,
        meter: SessionMeter,
        *,
        now: datetime.datetime,
        tariff_id: uuid.UUID | None,
        group_id: str | None,
        started_at: datetime.datetime,
        discount_category: str | None,
        free_minutes: int,
    ) -> SessionMeter:
        if self._meter_repository is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "Meter repository is not configured",
            )
        before_cents = meter.billed_before_discount_cents
        discount_cents = meter.billed_discount_cents
        discount_bps = meter.discount_percent_bps
        discount_cat = meter.discount_category
        if (
            before_cents == 0
            and discount_cents == 0
            and (meter.billed_cents > 0 or meter.billed_minutes > 0)
        ):
            before_cents = meter.billed_cents
            if tariff_id is not None and meter.billed_minutes > 0:
                try:
                    quote = await self._catalog.quote_for_tariff(
                        tariff_id=tariff_id,
                        group_id=group_id,
                        moment=started_at,
                        discount_category=discount_category,
                        audience=TariffAudience.REGISTERED,
                        duration_minutes=meter.billed_minutes + max(0, free_minutes),
                    )
                except ApplicationError:
                    pass
                else:
                    if quote.price_cents == meter.billed_cents:
                        before_cents = quote.price_before_discount_cents
                        discount_cents = quote.discount_amount_cents
                        discount_bps = quote.discount_percent_bps
                        discount_cat = quote.discount_category
        return await self._meter_repository.save(
            meter.advance(
                billed_minutes=meter.billed_minutes,
                billed_cents=meter.billed_cents,
                operation_id=meter.last_operation_id,
                now=now,
                status=MeterStatus.SETTLED,
                package_minutes=meter.package_minutes,
                active_entitlement_id=meter.active_entitlement_id,
                billed_before_discount_cents=before_cents,
                billed_discount_cents=discount_cents,
                discount_percent_bps=discount_bps,
                discount_category=discount_cat,
            )
        )

    async def _paid_minutes_quote(
        self,
        *,
        tariff_id: uuid.UUID,
        group_id: str | None,
        moment: datetime.datetime,
        discount_category: str | None,
        paid_minutes: int,
        free_minutes: int,
    ) -> tuple[int, int, int, int, str | None]:
        if paid_minutes <= 0:
            return 0, 0, 0, 0, None
        quote = await self._catalog.quote_for_tariff(
            tariff_id=tariff_id,
            group_id=group_id,
            moment=moment,
            discount_category=discount_category,
            audience=TariffAudience.REGISTERED,
            duration_minutes=paid_minutes + max(0, free_minutes),
        )
        return (
            quote.price_cents,
            quote.price_before_discount_cents,
            quote.discount_amount_cents,
            quote.discount_percent_bps,
            quote.discount_category,
        )

    async def _exhaust_meter(
        self,
        meter: SessionMeter,
        *,
        now: datetime.datetime,
        package_minutes: int,
        active_entitlement_id: uuid.UUID | None,
        tariff_id: uuid.UUID | None = None,
    ) -> SessionMeter:
        """Persist final package progress before the worker stops the session."""
        if self._meter_repository is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "Meter repository is not configured",
            )
        return await self._meter_repository.save(
            meter.advance(
                billed_minutes=meter.billed_minutes,
                billed_cents=meter.billed_cents,
                operation_id=meter.last_operation_id,
                now=now,
                status=MeterStatus.EXHAUSTED,
                package_minutes=package_minutes,
                active_entitlement_id=active_entitlement_id,
                tariff_id=tariff_id,
            )
        )

    @staticmethod
    def _eligible_package_minutes(
        entitlement,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> int:
        """Count whole elapsed minutes that fall inside the active package window.

        Metering is minute-granular. Iterating the minute ticks keeps DST behavior
        delegated to the entitlement's timezone-aware availability predicate and
        prevents a package bought or activated mid-session from consuming prior
        minutes.
        """
        if end_at <= start_at:
            return 0
        total_minutes = int((end_at - start_at).total_seconds() // 60)
        if entitlement is None or not entitlement.time_restricted:
            return max(0, total_minutes)
        return sum(
            entitlement.is_available_at(start_at + datetime.timedelta(minutes=offset))
            for offset in range(total_minutes)
        )

    @staticmethod
    def _latest_package_moment(
        entitlement,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> datetime.datetime | None:
        if entitlement is None or not entitlement.time_restricted:
            return end_at
        total_minutes = int((end_at - start_at).total_seconds() // 60)
        for offset in range(total_minutes - 1, -1, -1):
            candidate = start_at + datetime.timedelta(minutes=offset)
            if entitlement.is_available_at(candidate):
                return candidate
        return None

    async def _debit_meter_delta(
        self,
        client_id: uuid.UUID,
        amount_cents: int,
        session_id: uuid.UUID,
        billed_minutes: int,
        charged_by: str,
    ):
        try:
            return await self._clients.debit(
                client_id=client_id,
                amount_cents=amount_cents,
                reason=f"Per-minute session {session_id}",
                actor_id=charged_by or "system",
                idempotency_key=f"session-meter:{session_id}:{billed_minutes}",
                allow_negative_balance=True,
            )
        except ApplicationError as error:
            if error.message == "Insufficient balance":
                if self._meter_repository is None:
                    raise ApplicationError(
                        ErrorCode.DEPENDENCY_UNAVAILABLE,
                        "Meter repository is not configured",
                    ) from error
                meter = await self._meter_repository.get(session_id)
                client = await self._clients.get(client_id)
                logger.warning(
                    "session_meter_debit_failed session_id=%s client_id=%s "
                    "amount_cents=%s balance_cents=%s billed_minutes=%s "
                    "meter_billed_cents=%s meter_status=%s tariff_id=%s",
                    session_id,
                    client_id,
                    amount_cents,
                    client.balance_cents,
                    billed_minutes,
                    meter.billed_cents if meter is not None else None,
                    meter.status.value if meter is not None else None,
                    meter.tariff_id if meter is not None else None,
                )
                if meter is not None:
                    await self._meter_repository.save(
                        meter.advance(
                            billed_minutes=meter.billed_minutes,
                            billed_cents=meter.billed_cents,
                            operation_id=None,
                            now=self._clock.now(),
                            status=MeterStatus.EXHAUSTED,
                            package_minutes=meter.package_minutes,
                            active_entitlement_id=meter.active_entitlement_id,
                        )
                    )
                session = await self._sessions.get(session_id)
                if session is not None and session.status is SessionStatus.ACTIVE:
                    try:
                        await self._sessions.save(session.stop(self._clock.now()))
                    except ValueError:
                        # Исчерпание meter остаётся окончательным результатом,
                        # даже если параллельный stop уже изменил состояние сессии.
                        pass
            raise

    async def get_by_session_id(self, session_id: uuid.UUID) -> SessionCharge:
        charge = await self._repository.get_by_session_id(session_id)
        if charge is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Session charge not found")
        return charge

    async def get_session_charge(self, session_id: uuid.UUID) -> tuple[SessionCharge, Client]:
        charge = await self.get_by_session_id(session_id)
        return charge, await self._clients.get(charge.client_id)

    async def list_reconciliation(self, limit: int = 50) -> list[ChargeReconciliation]:
        if self._reconciliation is None:
            return []
        return await self._reconciliation.list_recent(max(1, min(limit, 500)))

    async def retry_reconciliation(
        self,
        session_id: uuid.UUID,
        reviewed_by: str,
    ) -> ChargeReconciliation:
        """Retry a review row only after an explicit supervisor action."""
        if self._reconciliation is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "Reconciliation is not configured",
            )
        if not reviewed_by.strip():
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Review author is required")
        item = await self._reconciliation.get_by_session_id(session_id)
        if item is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Billing reconciliation not found")
        if item.status is ReconciliationStatus.COMPLETED:
            return item
        if item.status is ReconciliationStatus.NEEDS_REVIEW:
            item = await self._reconciliation.save(item.reopen_for_review(self._clock.now()))
        try:
            await self.charge_session(
                session_id=session_id,
                charged_by=item.charged_by,
                idempotency_key=item.idempotency_key,
            )
        except ApplicationError:
            raise
        refreshed = await self._reconciliation.get_by_session_id(session_id)
        if refreshed is None:
            raise ApplicationError(ErrorCode.INTERNAL, "Reconciliation result is missing")
        return refreshed

    async def revenue_between(
        self,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> RevenueSummary:
        if start_at.tzinfo is None or end_at.tzinfo is None or start_at >= end_at:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Revenue period must contain aware UTC timestamps with start before end",
            )
        start_at = start_at.astimezone(datetime.UTC)
        end_at = end_at.astimezone(datetime.UTC)
        if start_at >= end_at:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Revenue period must contain aware UTC timestamps with start before end",
            )
        return await self._repository.revenue_between(start_at, end_at)

    async def list_charges_for_client(
        self,
        client_id: uuid.UUID,
        limit: int = 50,
    ) -> list[SessionCharge]:
        return await self._repository.list_for_client(client_id, max(1, min(limit, 100)))

    async def read_charge_amounts(
        self, client_id: uuid.UUID, session_ids: tuple[uuid.UUID, ...]
    ) -> dict[uuid.UUID, int]:
        """Return persisted session amounts, omitting sessions without a charge."""
        return await self._repository.read_charge_amounts(client_id, session_ids)

    async def charge_session(
        self,
        session_id: uuid.UUID,
        charged_by: str,
        idempotency_key: str,
    ) -> tuple[SessionCharge, Client]:
        normalized_key = idempotency_key.strip()
        if not normalized_key or len(normalized_key) > 128:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Idempotency key is required")

        existing_by_key = await self._repository.get_by_idempotency_key(normalized_key)
        if existing_by_key is not None:
            if existing_by_key.session_id != session_id:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    "Idempotency key belongs to another session",
                )
            client = await self._clients.get(existing_by_key.client_id)
            await self._complete_reconciliation(existing_by_key)
            return existing_by_key, client

        existing_by_session = await self._repository.get_by_session_id(session_id)
        if existing_by_session is not None:
            client = await self._clients.get(existing_by_session.client_id)
            await self._complete_reconciliation(existing_by_session)
            return existing_by_session, client

        session = await self._sessions.get(session_id)
        if session is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Session not found")
        if session.status is not SessionStatus.COMPLETED or session.ended_at is None:
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Only a completed session can be charged",
            )
        if session.client_id is None:
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Guest sessions require a cashier flow before charging",
            )
        if session.ended_at <= session.started_at:
            raise ApplicationError(ErrorCode.CONFLICT, "Session duration is invalid")

        workstation = await self._workstations.get(session.workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        client = await self._clients.get(session.client_id)
        duration_minutes = self._billable_minutes(session.started_at, session.ended_at)
        meter: SessionMeter | None = (
            await self._meter_repository.get(session.id)
            if self._meter_repository is not None
            else None
        )
        group_id = effective_workstation_group_id(workstation.group_id)
        if session.tariff_id is not None:
            quote_tariff_id = session.tariff_id
            quote_moment = session.started_at
            tariff = await self._catalog.get_tariff(session.tariff_id)
            if tariff is not None and (
                tariff.billing_mode is BillingMode.PER_MINUTE
                or (meter is not None and meter.package_minutes > 0)
            ):
                meter = await self.meter_session(
                    session.id,
                    now=session.ended_at,
                    charged_by=charged_by,
                    allow_completed=True,
                )
            if (
                tariff is not None
                and tariff.billing_mode is BillingMode.PER_MINUTE
                and not await self._catalog.is_tariff_current_for_group(
                    tariff,
                    group_id,
                    session.ended_at,
                )
            ):
                fallback_tariff = await self._catalog.find_per_minute_tariff(
                    group_id,
                    session.ended_at,
                )
                if fallback_tariff is not None:
                    quote_tariff_id = fallback_tariff.id
                    quote_moment = session.ended_at
            try:
                quote = await self._catalog.quote_for_tariff(
                    tariff_id=quote_tariff_id,
                    group_id=group_id,
                    moment=quote_moment,
                    discount_category=client.discount_category,
                    duration_minutes=duration_minutes,
                    quantity=session.tariff_quantity,
                    audience=TariffAudience.REGISTERED,
                )
            except ApplicationError as error:
                if error.code is not ErrorCode.NOT_FOUND or meter is None:
                    raise
                meter_before_cents = meter.billed_before_discount_cents
                meter_discount_cents = meter.billed_discount_cents
                if meter_before_cents == 0 and meter_discount_cents == 0 and meter.billed_cents > 0:
                    meter_before_cents = meter.billed_cents
                quote = Quote(
                    tariff_id=quote_tariff_id,
                    duration_minutes=duration_minutes,
                    price_cents=meter.billed_cents,
                    price_before_discount_cents=meter_before_cents,
                    discount_amount_cents=meter_discount_cents,
                    discount_percent_bps=meter.discount_percent_bps,
                    discount_category=(
                        meter.discount_category
                        if meter.discount_category is not None
                        else client.discount_category
                    ),
                )
        else:
            quote = await self._catalog.quote(
                duration_minutes=duration_minutes,
                group_id=group_id,
                moment=session.started_at,
                discount_category=client.discount_category,
            )

        reconciliation = await self._ensure_reconciliation(
            session_id=session.id,
            charged_by=charged_by,
            idempotency_key=normalized_key,
        )
        if reconciliation is not None:
            if reconciliation.status is ReconciliationStatus.COMPLETED:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    "Reconciliation is completed but its charge is missing",
                )
            if reconciliation.status is ReconciliationStatus.NEEDS_REVIEW:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    reconciliation.last_error or "Billing reconciliation needs review",
                )
            normalized_key = reconciliation.idempotency_key
            charged_by = reconciliation.charged_by

        ledger_key = f"session-charge:{session.id}"
        try:
            package_only = (
                meter is not None
                and meter.package_minutes > 0
                and meter.billed_cents == 0
                and meter.billed_before_discount_cents == 0
                and meter.billed_discount_cents == 0
            )
            if meter is None:
                charged_client, operation = await self._clients.debit(
                    client_id=client.id,
                    amount_cents=quote.price_cents,
                    reason=f"Gaming session {session.id}",
                    actor_id=charged_by,
                    idempotency_key=ledger_key,
                )
                if -operation.amount_cents != quote.price_cents:
                    raise ApplicationError(
                        ErrorCode.CONFLICT,
                        "Existing session debit does not match the current catalog quote",
                    )
                amount_cents = quote.price_cents
                balance_operation_id = operation.id
            else:
                charged_client = await self._clients.get(client.id)
                amount_cents = meter.billed_cents
                balance_operation_id = meter.last_operation_id or uuid.UUID(int=0)
                if package_only:
                    quote = dataclasses.replace(
                        quote,
                        price_cents=0,
                        price_before_discount_cents=0,
                        discount_amount_cents=0,
                        discount_percent_bps=0,
                    )
                else:
                    meter_before_cents = meter.billed_before_discount_cents
                    meter_discount_cents = meter.billed_discount_cents
                    meter_has_amounts = meter_before_cents != 0 or meter_discount_cents != 0
                    if (
                        meter_before_cents == 0
                        and meter_discount_cents == 0
                        and (amount_cents > 0 or meter.billed_minutes > 0)
                    ):
                        if quote.price_cents == amount_cents:
                            gross_cents = quote.price_before_discount_cents
                            discount_cents = quote.discount_amount_cents
                        else:
                            gross_cents, discount_cents = self._consistent_charge_amounts(
                                amount_cents,
                                quote.discount_percent_bps,
                            )
                    else:
                        gross_cents = meter_before_cents
                        discount_cents = meter_discount_cents
                    if (
                        gross_cents < 0
                        or discount_cents < 0
                        or gross_cents - discount_cents != amount_cents
                    ):
                        gross_cents, discount_cents = self._consistent_charge_amounts(
                            amount_cents,
                            quote.discount_percent_bps,
                        )
                        meter_has_amounts = False
                    discount_bps = (
                        meter.discount_percent_bps
                        if meter_has_amounts
                        else quote.discount_percent_bps
                    )
                    discount_category = (
                        meter.discount_category if meter_has_amounts else quote.discount_category
                    )
                    quote = dataclasses.replace(
                        quote,
                        price_cents=amount_cents,
                        price_before_discount_cents=gross_cents,
                        discount_amount_cents=discount_cents,
                        discount_percent_bps=discount_bps,
                        discount_category=discount_category,
                    )
            charge = SessionCharge(
                id=uuid.uuid4(),
                session_id=session.id,
                client_id=client.id,
                balance_operation_id=balance_operation_id,
                tariff_id=quote.tariff_id,
                duration_minutes=quote.duration_minutes,
                amount_cents=amount_cents,
                amount_before_discount_cents=quote.price_before_discount_cents,
                discount_amount_cents=quote.discount_amount_cents,
                discount_percent_bps=quote.discount_percent_bps,
                discount_category=quote.discount_category,
                charged_by=charged_by,
                idempotency_key=normalized_key,
                created_at=self._clock.now(),
            )
            saved = await self._repository.save(charge)
        except ValueError as error:
            application_error = ApplicationError(ErrorCode.CONFLICT, str(error))
            await self._record_reconciliation_failure(reconciliation, application_error)
            raise application_error from error
        except ApplicationError as error:
            await self._record_reconciliation_failure(reconciliation, error)
            raise
        except Exception as error:
            await self._record_reconciliation_failure(reconciliation, error)
            raise
        await self._complete_reconciliation(saved)
        return saved, charged_client

    async def _ensure_reconciliation(
        self,
        session_id: uuid.UUID,
        charged_by: str,
        idempotency_key: str,
    ) -> ChargeReconciliation | None:
        if self._reconciliation is None:
            return None
        now = self._clock.now()
        item = ChargeReconciliation(
            session_id=session_id,
            idempotency_key=idempotency_key,
            charged_by=charged_by,
            status=ReconciliationStatus.PENDING,
            attempts=0,
            next_attempt_at=now,
            last_error=None,
            charge_id=None,
            created_at=now,
            updated_at=now,
        )
        try:
            return await self._reconciliation.ensure_pending(item)
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def _complete_reconciliation(self, charge: SessionCharge) -> None:
        if self._reconciliation is None:
            return
        item = await self._reconciliation.get_by_session_id(charge.session_id)
        if item is None:
            now = self._clock.now()
            item = ChargeReconciliation(
                session_id=charge.session_id,
                idempotency_key=charge.idempotency_key,
                charged_by=charge.charged_by,
                status=ReconciliationStatus.PENDING,
                attempts=0,
                next_attempt_at=now,
                last_error=None,
                charge_id=None,
                created_at=now,
                updated_at=now,
            )
            item = await self._reconciliation.ensure_pending(item)
        await self._reconciliation.save(item.mark_completed(charge.id, self._clock.now()))

    async def _record_reconciliation_failure(
        self,
        item: ChargeReconciliation | None,
        error: Exception,
    ) -> None:
        if item is None or self._reconciliation is None:
            return
        now = self._clock.now()
        message = str(error) or error.__class__.__name__
        retryable = not isinstance(error, ApplicationError)
        if isinstance(error, ApplicationError):
            retryable = (
                error.code
                in {
                    ErrorCode.DEPENDENCY_UNAVAILABLE,
                    ErrorCode.INTERNAL,
                }
                or error.message == "Insufficient balance"
            )
        updated = (
            item.schedule_retry(message, now) if retryable else item.mark_needs_review(message, now)
        )
        try:
            await self._reconciliation.save(updated)
        except Exception:
            # Сохраняем исходную ошибку списания. Следующая попытка API или worker
            # восстановит постоянное состояние, если репозиторий снова доступен.
            return

    @staticmethod
    def _consistent_charge_amounts(
        net_cents: int,
        discount_percent_bps: int,
    ) -> tuple[int, int]:
        """Rebuild gross and discount amounts that match the already debited net."""
        if net_cents <= 0 or discount_percent_bps <= 0 or discount_percent_bps >= 10_000:
            return max(0, net_cents), 0
        remaining_bps = 10_000 - discount_percent_bps
        gross_cents = (net_cents * 10_000 + remaining_bps - 1) // remaining_bps
        while (
            gross_cents > net_cents
            and gross_cents - gross_cents * discount_percent_bps // 10_000 > net_cents
        ):
            gross_cents -= 1
        while gross_cents - gross_cents * discount_percent_bps // 10_000 < net_cents:
            gross_cents += 1
        return gross_cents, gross_cents - net_cents

    @staticmethod
    def _elapsed_minutes(
        started_at: datetime.datetime,
        ended_at: datetime.datetime,
    ) -> int:
        elapsed = ended_at - started_at
        total_microseconds = (
            elapsed.days * 86_400 * 1_000_000 + elapsed.seconds * 1_000_000 + elapsed.microseconds
        )
        return max(0, (total_microseconds + 60_000_000 - 1) // 60_000_000)

    @staticmethod
    def _billable_minutes(
        started_at: datetime.datetime,
        ended_at: datetime.datetime,
    ) -> int:
        elapsed = ended_at - started_at
        elapsed_microseconds = (
            elapsed.days * 86_400 * 1_000_000 + elapsed.seconds * 1_000_000 + elapsed.microseconds
        )
        return max(1, (elapsed_microseconds + 60_000_000 - 1) // 60_000_000)
