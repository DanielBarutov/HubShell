import datetime
import json
import logging
import typing
import uuid

import dramatiq

from gameclub_backend.application.errors import ApplicationError
from gameclub_backend.config import get_settings
from gameclub_backend.infrastructure.audit_postgres import PostgresAuditRepository
from gameclub_backend.infrastructure.database import application_transaction
from gameclub_backend.infrastructure.resources import create_resources
from gameclub_backend.jobs.broker import broker as shared_broker
from gameclub_backend.modules.billing.application.service import BillingService
from gameclub_backend.modules.billing.infrastructure.postgres import (
    PostgresChargeReconciliationRepository,
    PostgresChargeRepository,
    PostgresMeterRepository,
)
from gameclub_backend.modules.cash_shifts.application.service import CashShiftService
from gameclub_backend.modules.cash_shifts.infrastructure.postgres import PostgresCashShiftRepository
from gameclub_backend.modules.catalog.application.service import CatalogService
from gameclub_backend.modules.catalog.infrastructure.postgres import PostgresCatalogRepository
from gameclub_backend.modules.client_groups.infrastructure.postgres import (
    PostgresClientGroupRepository,
)
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.postgres import PostgresClientRepository
from gameclub_backend.modules.direct_payments.application.service import GuestSessionPaymentService
from gameclub_backend.modules.direct_payments.infrastructure.cash import (
    CashShiftGuestPaymentSettlement,
)
from gameclub_backend.modules.direct_payments.infrastructure.postgres import (
    PostgresGuestSessionPaymentRepository,
)
from gameclub_backend.modules.entitlements.application.service import EntitlementService
from gameclub_backend.modules.entitlements.infrastructure.cash import CashShiftEntitlementSettlement
from gameclub_backend.modules.entitlements.infrastructure.postgres import (
    PostgresEntitlementRepository,
)
from gameclub_backend.modules.sales.application.service import ProductSaleService
from gameclub_backend.modules.sales.infrastructure.cash import CashShiftSaleSettlement
from gameclub_backend.modules.sales.infrastructure.postgres import PostgresProductSaleRepository
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.domain import Session
from gameclub_backend.modules.sessions.infrastructure.postgres import PostgresSessionRepository
from gameclub_backend.modules.workstations.application.commands import WorkstationCommandService
from gameclub_backend.modules.workstations.infrastructure.commands_memory import (
    InMemoryCommandNotifier,
)
from gameclub_backend.modules.workstations.infrastructure.commands_postgres import (
    PostgresWorkstationCommandRepository,
)
from gameclub_backend.modules.workstations.infrastructure.commands_redis import RedisCommandNotifier
from gameclub_backend.modules.workstations.infrastructure.groups_postgres import (
    PostgresWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.postgres import (
    PostgresWorkstationRepository,
)

logger = logging.getLogger(__name__)
dramatiq.set_broker(shared_broker)


class ActiveSessionReader(typing.Protocol):
    async def list(
        self,
        workstation_id: uuid.UUID | None = None,
        active_only: bool = False,
    ) -> list[Session]:
        """Return active sessions for one metering run."""


class SessionStopper(typing.Protocol):
    async def stop(self, session_id: typing.Any) -> Session:
        """Stop a server session after its paid time is exhausted."""


class WorkstationCommandDispatcher(typing.Protocol):
    async def dispatch(
        self,
        workstation_id: typing.Any,
        command_type: str,
        payload_json: str,
        idempotency_key: str,
    ) -> typing.Any:
        """Queue one durable command for the workstation client."""


async def meter_sessions_once(
    billing: BillingService,
    session_reader: ActiveSessionReader,
    sessions: SessionStopper,
    commands: WorkstationCommandDispatcher,
) -> int:
    """Meter active sessions and queue stop commands when their paid time ends."""
    stopped = 0
    for session in await session_reader.list(active_only=True):
        if session.source in SessionService.LOCAL_SOURCES or session.source == "xbox":
            continue
        try:
            await billing.meter_session(session.id)
        except ApplicationError as error:
            if error.message not in {"Insufficient balance", "Session time exhausted"}:
                logger.warning(
                    "session_meter_failed session_id=%s code=%s message=%s",
                    session.id,
                    error.code.value,
                    error.message,
                )
                continue
            await sessions.stop(session.id)
            reason = (
                "balance_exhausted" if error.message == "Insufficient balance" else "time_exhausted"
            )
            logger.warning(
                "session_meter_stopped session_id=%s workstation_id=%s client_id=%s "
                "reason=%s error=%s",
                session.id,
                session.workstation_id,
                session.client_id,
                reason,
                error.message,
            )
            payload = json.dumps({"session_id": str(session.id), "reason": reason})
            for command_type in ("session.stop", "display.lock"):
                try:
                    await commands.dispatch(
                        session.workstation_id,
                        command_type,
                        payload,
                        f"auto-meter:{session.id}:{command_type}",
                    )
                except ApplicationError as command_error:
                    logger.warning(
                        "session_meter_command_failed session_id=%s command=%s code=%s",
                        session.id,
                        command_type,
                        command_error.code.value,
                    )
            stopped += 1
    return stopped


def _parse_sweep_time(value: str | None) -> datetime.datetime:
    if value is None:
        return datetime.datetime.now(datetime.UTC)
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Reconciliation time must include timezone")
    return parsed


def _engine_provider_or_raise(resources):
    engine = resources.engine
    if engine is None:
        raise RuntimeError("PostgreSQL resources are not configured")
    return engine


@dramatiq.actor(queue_name="billing", max_retries=3)  # type: ignore[arg-type]
async def reconcile_billing_charges(
    now_iso: str | None = None,
    limit: int = 100,
) -> None:
    """Retry charge records left between the ledger debit and charge save."""
    settings = get_settings()
    if not settings.postgres_dsn:
        raise RuntimeError("GAMECLUB_POSTGRES_DSN is required for billing workers")
    resources = create_resources(settings)
    try:
        engine = _engine_provider_or_raise(resources)

        def engine_provider():
            return engine

        reconciliation = PostgresChargeReconciliationRepository(engine_provider)
        sessions = PostgresSessionRepository(engine_provider)
        workstations = PostgresWorkstationRepository(engine_provider)
        workstation_groups = PostgresWorkstationGroupRepository(engine_provider)
        clients = ClientService(
            PostgresClientRepository(engine_provider),
            groups=PostgresClientGroupRepository(engine_provider),
        )
        catalog = CatalogService(
            PostgresCatalogRepository(engine_provider),
            zones=workstation_groups,
        )
        entitlements = EntitlementService(
            PostgresEntitlementRepository(engine_provider),
            tariffs=catalog,
            clients=clients,
            active_sessions=sessions,
            workstations=workstations,
            bonuses=clients,
            transaction=lambda: application_transaction(engine_provider),
        )
        billing = BillingService(
            PostgresChargeRepository(engine_provider),
            sessions=sessions,
            workstations=workstations,
            clients=clients,
            catalog=catalog,
            reconciliation=reconciliation,
            meter_repository=PostgresMeterRepository(engine_provider),
            entitlements=entitlements,
        )
        items = await reconciliation.list_due(_parse_sweep_time(now_iso), limit)
        completed = 0
        for item in items:
            try:
                await billing.charge_session(
                    session_id=item.session_id,
                    charged_by=item.charged_by,
                    idempotency_key=item.idempotency_key,
                )
            except ApplicationError as error:
                logger.warning(
                    "billing_reconciliation_failed session_id=%s code=%s message=%s",
                    item.session_id,
                    error.code.value,
                    error.message,
                )
            except Exception:
                logger.exception(
                    "billing_reconciliation_unexpected_failure session_id=%s",
                    item.session_id,
                )
            else:
                completed += 1
        logger.info("billing_reconciliation_completed completed_count=%s", completed)
    finally:
        await resources.close()


@dramatiq.actor(queue_name="metering", max_retries=3)  # type: ignore[arg-type]
async def meter_active_sessions() -> None:
    """Charge minute deltas and stop devices whose spendable balance is exhausted."""
    settings = get_settings()
    if not settings.postgres_dsn:
        raise RuntimeError("GAMECLUB_POSTGRES_DSN is required for billing workers")
    resources = create_resources(settings)
    try:
        engine = _engine_provider_or_raise(resources)

        def engine_provider():
            return engine

        session_repository = PostgresSessionRepository(engine_provider)
        workstation_repository = PostgresWorkstationRepository(engine_provider)
        workstation_groups = PostgresWorkstationGroupRepository(engine_provider)
        client_repository = PostgresClientRepository(engine_provider)
        clients = ClientService(
            client_repository,
            groups=PostgresClientGroupRepository(engine_provider),
        )
        catalog = CatalogService(
            PostgresCatalogRepository(engine_provider),
            zones=workstation_groups,
        )
        entitlements = EntitlementService(
            PostgresEntitlementRepository(engine_provider),
            tariffs=catalog,
            clients=clients,
            active_sessions=session_repository,
            workstations=workstation_repository,
            bonuses=clients,
            transaction=lambda: application_transaction(engine_provider),
        )
        sessions = SessionService(
            session_repository,
            workstations=workstation_repository,
            clients=client_repository,
            entitlements=entitlements,
            meters=PostgresMeterRepository(engine_provider),
            login_grant_minutes=settings.login_grant_minutes,
            bonuses=clients,
        )
        commands = WorkstationCommandService(
            PostgresWorkstationCommandRepository(engine_provider),
            workstations=workstation_repository,
            notifier=(
                RedisCommandNotifier(lambda: resources.redis)
                if resources.redis is not None
                else InMemoryCommandNotifier()
            ),
            command_ttl_seconds=settings.workstation_command_ttl_seconds,
        )
        billing = BillingService(
            PostgresChargeRepository(engine_provider),
            sessions=session_repository,
            workstations=workstation_repository,
            clients=clients,
            catalog=catalog,
            meter_repository=PostgresMeterRepository(engine_provider),
            entitlements=entitlements,
        )
        from gameclub_backend.modules.direct_payments.application.xbox import XboxService
        from gameclub_backend.modules.direct_payments.infrastructure.xbox_relay import (
            PostgresXboxRelayRepository,
        )
        from gameclub_backend.modules.direct_payments.infrastructure.xbox_transaction import (
            PostgresXboxTransaction,
        )
        from gameclub_backend.modules.workstations.application.service import UtcClock
        from gameclub_backend.modules.workstations.infrastructure.relay_http import (
            DiyHttpRelayControl,
        )

        xbox_payments = GuestSessionPaymentService(
            PostgresGuestSessionPaymentRepository(engine_provider),
            tariffs=catalog,
            cash=CashShiftGuestPaymentSettlement(
                CashShiftService(PostgresCashShiftRepository(engine_provider))
            ),
        )
        xbox = XboxService(
            xbox_payments,
            sessions,
            workstation_repository,
            PostgresXboxTransaction(engine_provider),
            UtcClock(),
            audit=PostgresAuditRepository(engine_provider),
            relay=DiyHttpRelayControl(),
            relay_repository=PostgresXboxRelayRepository(engine_provider),
        )
        await xbox.expire()
        stopped = await meter_sessions_once(
            billing,
            session_repository,
            sessions,
            commands,
        )
        logger.info("session_meter_completed stopped_count=%s", stopped)
    finally:
        await resources.close()


@dramatiq.actor(queue_name="billing", max_retries=3)  # type: ignore[arg-type]
async def reconcile_pending_settlements(
    now_iso: str | None = None,
    limit: int = 100,
) -> None:
    """Recover durable pending cash/sale facts without touching review rows.

    A pending row is the only state safe for automatic replay. Rows marked
    needs_review stay operator-visible until the supervisor retry endpoint is
    called explicitly.
    """
    settings = get_settings()
    if not settings.postgres_dsn:
        raise RuntimeError("GAMECLUB_POSTGRES_DSN is required for settlement workers")
    resources = create_resources(settings)
    try:
        engine = _engine_provider_or_raise(resources)

        def engine_provider():
            return engine

        audit = PostgresAuditRepository(engine_provider)

        cash_shifts = CashShiftService(
            PostgresCashShiftRepository(engine_provider),
        )
        catalog_repository = PostgresCatalogRepository(engine_provider)
        catalog = CatalogService(catalog_repository)
        guest_repository = PostgresGuestSessionPaymentRepository(engine_provider)
        session_repository = PostgresSessionRepository(engine_provider)
        guest_payments = GuestSessionPaymentService(
            guest_repository,
            tariffs=catalog,
            cash=CashShiftGuestPaymentSettlement(cash_shifts),
            audit=audit,
            workstations=PostgresWorkstationRepository(engine_provider),
            active_sessions=session_repository,
        )
        clients = ClientService(PostgresClientRepository(engine_provider))
        workstation_repository = PostgresWorkstationRepository(engine_provider)
        sales_repository = PostgresProductSaleRepository(engine_provider, catalog_repository)
        sales = ProductSaleService(
            sales_repository,
            products=catalog,
            clients=clients,
            cash=CashShiftSaleSettlement(cash_shifts),
            audit=audit,
            bonuses=clients,
            transaction=lambda: application_transaction(engine_provider),
            active_sessions=session_repository,
        )
        entitlements = EntitlementService(
            PostgresEntitlementRepository(engine_provider),
            tariffs=catalog,
            clients=clients,
            cash=CashShiftEntitlementSettlement(cash_shifts),
            active_sessions=session_repository,
            workstations=workstation_repository,
            bonuses=clients,
            transaction=lambda: application_transaction(engine_provider),
        )
        sweep_now = _parse_sweep_time(now_iso)
        recovered_payments = 0
        for payment in await guest_repository.list_recoverable(limit, now=sweep_now):
            try:
                await guest_payments.retry_pending(payment.id)
            except Exception:
                logger.exception("guest_payment_reconciliation_failed payment_id=%s", payment.id)
            else:
                recovered_payments += 1
        recovered_sales = 0
        for sale in await sales_repository.list_recoverable(limit, now=sweep_now):
            try:
                await sales.reconcile(sale.id)
            except Exception:
                logger.exception("product_sale_reconciliation_failed sale_id=%s", sale.id)
            else:
                recovered_sales += 1
        recovered_entitlements = 0
        for entitlement in await entitlements.list_recoverable_settlements(limit, now=sweep_now):
            try:
                await entitlements.retry_pending_settlement(entitlement.id)
            except Exception:
                logger.exception(
                    "entitlement_settlement_reconciliation_failed entitlement_id=%s",
                    entitlement.id,
                )
            else:
                recovered_entitlements += 1
        logger.info(
            "pending_settlements_completed guest_payments=%s product_sales=%s entitlements=%s",
            recovered_payments,
            recovered_sales,
            recovered_entitlements,
        )
    finally:
        await resources.close()
