from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from gameclub_backend.application.audit import AuditRepository
from gameclub_backend.config import Settings
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.infrastructure.audit_postgres import PostgresAuditRepository
from gameclub_backend.infrastructure.database import EngineProvider, application_transaction
from gameclub_backend.infrastructure.resources import InfrastructureResources
from gameclub_backend.modules.analytics.application.finance import FinanceAnalyticsService
from gameclub_backend.modules.analytics.application.ports import (
    AnalyticsRepository,
    FinanceAnalyticsRepository,
)
from gameclub_backend.modules.analytics.application.read_v2 import AnalyticsReadService
from gameclub_backend.modules.analytics.application.service import AnalyticsService
from gameclub_backend.modules.analytics.heavy_memory import InMemoryAnalyticsHeavyRepository
from gameclub_backend.modules.analytics.heavy_postgres import PostgresAnalyticsHeavyRepository
from gameclub_backend.modules.analytics.infrastructure.finance_memory import (
    InMemoryFinanceAnalyticsRepository,
)
from gameclub_backend.modules.analytics.infrastructure.finance_postgres import (
    PostgresFinanceAnalyticsRepository,
)
from gameclub_backend.modules.analytics.infrastructure.game_usage import GameUsageReadAdapter
from gameclub_backend.modules.analytics.infrastructure.memory import InMemoryAnalyticsRepository
from gameclub_backend.modules.analytics.infrastructure.postgres import PostgresAnalyticsRepository
from gameclub_backend.modules.analytics.infrastructure.read_memory import (
    InMemoryAnalyticsReadRepository,
)
from gameclub_backend.modules.analytics.infrastructure.read_postgres import (
    PostgresAnalyticsReadRepository,
)
from gameclub_backend.modules.analytics.projection import AnalyticsProjectionService
from gameclub_backend.modules.analytics.read_v2 import AnalyticsReadRepository
from gameclub_backend.modules.analytics.reporting import ReportJobService
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.billing.application.ports import (
    ChargeReconciliationRepository,
    ChargeRepository,
    MeterRepository,
)
from gameclub_backend.modules.billing.application.service import BillingService
from gameclub_backend.modules.billing.infrastructure.memory import (
    InMemoryChargeReconciliationRepository,
    InMemoryChargeRepository,
    InMemoryMeterRepository,
)
from gameclub_backend.modules.billing.infrastructure.postgres import (
    PostgresChargeReconciliationRepository,
    PostgresChargeRepository,
    PostgresMeterRepository,
)
from gameclub_backend.modules.cash_shifts.application.ports import (
    CashApprovalRepository,
    CashShiftRepository,
)
from gameclub_backend.modules.cash_shifts.application.service import CashShiftService
from gameclub_backend.modules.cash_shifts.infrastructure.memory import (
    InMemoryCashApprovalRepository,
    InMemoryCashShiftRepository,
)
from gameclub_backend.modules.cash_shifts.infrastructure.postgres import (
    PostgresCashApprovalRepository,
    PostgresCashShiftRepository,
)
from gameclub_backend.modules.catalog.application.ports import CatalogRepository
from gameclub_backend.modules.catalog.application.service import CatalogService
from gameclub_backend.modules.catalog.infrastructure.memory import InMemoryCatalogRepository
from gameclub_backend.modules.catalog.infrastructure.postgres import PostgresCatalogRepository
from gameclub_backend.modules.client_groups.application.ports import ClientGroupRepository
from gameclub_backend.modules.client_groups.application.service import ClientGroupService
from gameclub_backend.modules.client_groups.infrastructure.memory import (
    InMemoryClientGroupRepository,
)
from gameclub_backend.modules.client_groups.infrastructure.postgres import (
    PostgresClientGroupRepository,
)
from gameclub_backend.modules.client_updates.application.admission import (
    ClientReleaseAdmissionService,
)
from gameclub_backend.modules.client_updates.application.identity import UpdaterIdentityService
from gameclub_backend.modules.client_updates.application.service import ClientUpdateService
from gameclub_backend.modules.client_updates.infrastructure.credentials_postgres import (
    PostgresUpdaterCredentialRepository,
)
from gameclub_backend.modules.client_updates.infrastructure.postgres import (
    PostgresDeploymentRepository,
)
from gameclub_backend.modules.client_updates.infrastructure.releases import LocalClientReleaseStore
from gameclub_backend.modules.clients.application.guests import GuestService
from gameclub_backend.modules.clients.application.loyalty import (
    LoyaltyRepository,
    LoyaltyService,
)
from gameclub_backend.modules.clients.application.portal import ClientPortalService
from gameclub_backend.modules.clients.application.ports import ClientRepository, GuestRepository
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.balance_transaction import (
    PostgresClientBalanceTransactionWriter,
)
from gameclub_backend.modules.clients.infrastructure.guests_memory import InMemoryGuestRepository
from gameclub_backend.modules.clients.infrastructure.loyalty_memory import (
    InMemoryLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.loyalty_postgres import (
    PostgresLoyaltyRepository,
)
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.clients.infrastructure.postgres import (
    PostgresClientRepository,
    PostgresGuestRepository,
)
from gameclub_backend.modules.clients.loyalty import (
    ActiveSession,
    ClientSessions,
    CompletedSession,
    LoyaltyGameInterval,
)
from gameclub_backend.modules.direct_payments.application.ports import GuestSessionPaymentRepository
from gameclub_backend.modules.direct_payments.application.service import GuestSessionPaymentService
from gameclub_backend.modules.direct_payments.application.xbox import XboxService
from gameclub_backend.modules.direct_payments.infrastructure.cash import (
    CashShiftGuestPaymentSettlement,
)
from gameclub_backend.modules.direct_payments.infrastructure.memory import (
    InMemoryGuestSessionPaymentRepository,
)
from gameclub_backend.modules.direct_payments.infrastructure.postgres import (
    PostgresGuestSessionPaymentRepository,
)
from gameclub_backend.modules.direct_payments.infrastructure.xbox_transaction import (
    MemoryXboxTransaction,
    PostgresXboxTransaction,
)
from gameclub_backend.modules.entitlements.application.ports import EntitlementRepository
from gameclub_backend.modules.entitlements.application.service import EntitlementService
from gameclub_backend.modules.entitlements.infrastructure.cash import CashShiftEntitlementSettlement
from gameclub_backend.modules.entitlements.infrastructure.memory import (
    InMemoryEntitlementRepository,
)
from gameclub_backend.modules.entitlements.infrastructure.postgres import (
    PostgresEntitlementRepository,
    PostgresEntitlementTransactionWriter,
)
from gameclub_backend.modules.eventing_v2.application.bonus_budget import BonusBudgetService
from gameclub_backend.modules.eventing_v2.application.deposit import V2DepositCreditService
from gameclub_backend.modules.eventing_v2.application.guest_access import V2GuestAccessService
from gameclub_backend.modules.eventing_v2.application.guest_transfer_time import GuestTransferClock
from gameclub_backend.modules.eventing_v2.application.login import V2OfflineLoginService
from gameclub_backend.modules.eventing_v2.application.snapshot_issue import V2SnapshotIssueService
from gameclub_backend.modules.eventing_v2.application.transfer_commit import V2TransferCommitService
from gameclub_backend.modules.eventing_v2.application.transfer_start import V2TransferStartService
from gameclub_backend.modules.eventing_v2.application.update_readiness import (
    V2ClientUpdateReadiness,
)
from gameclub_backend.modules.eventing_v2.infrastructure.bonus_budget_postgres import (
    PostgresBonusBudgetRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.deposit_postgres import (
    PostgresV2DepositCreditRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.guest_access_memory import (
    InMemoryGuestAccessGrantRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.guest_access_postgres import (
    PostgresGuestAccessGrantRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.lease_postgres import (
    PostgresV2SessionLeaseRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.postgres import (
    PostgresV2SessionChainRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.snapshot_ed25519 import (
    create_v2_snapshot_signer,
)
from gameclub_backend.modules.eventing_v2.infrastructure.snapshot_issue_postgres import (
    PostgresV2SnapshotIssueRepository,
)
from gameclub_backend.modules.game_saves.application.ports import GameSavesRepository
from gameclub_backend.modules.game_saves.application.service import GameSavesService
from gameclub_backend.modules.game_saves.infrastructure.memory import InMemoryGameSavesRepository
from gameclub_backend.modules.game_saves.infrastructure.postgres import PostgresGameSavesRepository
from gameclub_backend.modules.notifications.application.ports import NotificationRuleRepository
from gameclub_backend.modules.notifications.application.service import NotificationRuleService
from gameclub_backend.modules.notifications.infrastructure.memory import (
    InMemoryNotificationRuleRepository,
)
from gameclub_backend.modules.notifications.infrastructure.postgres import (
    PostgresNotificationRuleRepository,
)
from gameclub_backend.modules.notifications.infrastructure.session import (
    SessionTimeNotificationLookup,
)
from gameclub_backend.modules.offline.application.ports import OfflineReplayRepository
from gameclub_backend.modules.offline.application.service import OfflineReplayService
from gameclub_backend.modules.offline.infrastructure.memory import InMemoryOfflineReplayRepository
from gameclub_backend.modules.offline.infrastructure.postgres import PostgresOfflineReplayRepository
from gameclub_backend.modules.payment_methods.application.ports import PaymentMethodRepository
from gameclub_backend.modules.payment_methods.application.service import PaymentMethodService
from gameclub_backend.modules.payment_methods.infrastructure.memory import (
    InMemoryPaymentMethodRepository,
)
from gameclub_backend.modules.payment_methods.infrastructure.postgres import (
    PostgresPaymentMethodRepository,
)
from gameclub_backend.modules.post_login_notification.application.ports import (
    PostLoginNotificationRepository,
)
from gameclub_backend.modules.post_login_notification.application.service import (
    PostLoginNotificationService,
)
from gameclub_backend.modules.post_login_notification.infrastructure.memory import (
    InMemoryPostLoginNotificationRepository,
)
from gameclub_backend.modules.post_login_notification.infrastructure.postgres import (
    PostgresPostLoginNotificationRepository,
)
from gameclub_backend.modules.reservations.application.bot_bookings import BotBookings
from gameclub_backend.modules.reservations.application.night_requests import NightRequests
from gameclub_backend.modules.reservations.application.ports import ReservationRepository
from gameclub_backend.modules.reservations.application.service import ReservationService
from gameclub_backend.modules.reservations.infrastructure.memory import (
    InMemoryReservationRepository,
)
from gameclub_backend.modules.reservations.infrastructure.postgres import (
    PostgresReservationRepository,
)
from gameclub_backend.modules.sales.application.ports import ProductSaleRepository
from gameclub_backend.modules.sales.application.service import ProductSaleService
from gameclub_backend.modules.sales.infrastructure.cash import CashShiftSaleSettlement
from gameclub_backend.modules.sales.infrastructure.memory import InMemoryProductSaleRepository
from gameclub_backend.modules.sales.infrastructure.postgres import PostgresProductSaleRepository
from gameclub_backend.modules.sessions.application.ports import (
    GameLaunchIntervalRepository,
    SessionRepository,
    SessionTransferRepository,
)
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.application.transfer import SessionTransferService
from gameclub_backend.modules.sessions.application.v2_transfer import (
    ReservedTransferTargets,
    V2TransferPreparationService,
    V2TransferTargetService,
)
from gameclub_backend.modules.sessions.domain import SessionStatus
from gameclub_backend.modules.sessions.infrastructure.memory import (
    InMemoryGameLaunchIntervalRepository,
    InMemorySessionRepository,
)
from gameclub_backend.modules.sessions.infrastructure.postgres import (
    PostgresGameLaunchIntervalRepository,
    PostgresSessionAdmission,
    PostgresSessionRepository,
    PostgresSessionTransactionWriter,
    read_session_in_transaction,
)
from gameclub_backend.modules.sessions.infrastructure.transfers_memory import (
    InMemorySessionTransferRepository,
)
from gameclub_backend.modules.sessions.infrastructure.transfers_postgres import (
    PostgresSessionTransferRepository,
)
from gameclub_backend.modules.sessions.infrastructure.v2_transfers_postgres import (
    PostgresV2TransferReservations,
)
from gameclub_backend.modules.workstations.application.commands import WorkstationCommandService
from gameclub_backend.modules.workstations.application.groups import WorkstationGroupService
from gameclub_backend.modules.workstations.application.ports import (
    WorkstationCommandRepository,
    WorkstationGroupRepository,
    WorkstationRepository,
)
from gameclub_backend.modules.workstations.application.service import UtcClock, WorkstationService
from gameclub_backend.modules.workstations.infrastructure.cache_redis import (
    RedisWorkstationSnapshotCache,
)
from gameclub_backend.modules.workstations.infrastructure.commands_memory import (
    InMemoryCommandNotifier,
    InMemoryWorkstationCommandRepository,
)
from gameclub_backend.modules.workstations.infrastructure.commands_postgres import (
    PostgresWorkstationCommandRepository,
)
from gameclub_backend.modules.workstations.infrastructure.commands_redis import RedisCommandNotifier
from gameclub_backend.modules.workstations.infrastructure.deployment_freeze import (
    PostgresWorkstationDeploymentFreeze,
)
from gameclub_backend.modules.workstations.infrastructure.groups_memory import (
    InMemoryWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.groups_postgres import (
    PostgresWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.modules.workstations.infrastructure.postgres import (
    PostgresWorkstationRepository,
)


class _LoyaltySessionHistory:
    def __init__(self, sessions: SessionRepository) -> None:
        self._sessions = sessions

    async def read_client_sessions(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> ClientSessions:
        rows = await self._sessions.read_client_session_history(client_id, start_at, end_at)
        return ClientSessions(
            completed=[
                CompletedSession(row.started_at, row.ended_at)
                for row in rows
                if row.status is SessionStatus.COMPLETED and row.ended_at is not None
            ],
            active=[
                ActiveSession(row.started_at) for row in rows if row.status is SessionStatus.ACTIVE
            ],
        )


class LoyaltyGameIntervalsAdapter:
    """Read confirmed game launch intervals from Sessions for loyalty calculations."""

    def __init__(self, intervals: GameLaunchIntervalRepository) -> None:
        self.repository = intervals

    async def read_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        return await self._read(client_id, start_at, end_at, completed_only=True)

    async def read_live_game_intervals(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[LoyaltyGameInterval]:
        return await self._read(client_id, start_at, end_at, completed_only=False)

    async def read_game_intervals_all(self, client_id: uuid.UUID) -> list[LoyaltyGameInterval]:
        return await self.read_live_game_intervals(
            client_id,
            datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC),
            datetime.datetime(9999, 12, 31, tzinfo=datetime.UTC),
        )

    async def _read(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        *,
        completed_only: bool,
    ) -> list[LoyaltyGameInterval]:
        rows = await self.repository.list_overlapping(
            start_at, end_at, client_id=client_id, completed_only=completed_only
        )
        return [
            LoyaltyGameInterval(
                id=row.event_id,
                client_id=row.client_id,
                session_id=row.session_id,
                game_key=row.game_key,
                started_at=row.started_at,
                ended_at=row.ended_at,
                confirmed_at=row.confirmed_at,
            )
            for row in rows
        ]


@dataclass(slots=True)
class ApplicationServices:
    workstations: WorkstationService
    workstation_groups: WorkstationGroupService
    clients: ClientService
    loyalty: LoyaltyService
    game_saves: GameSavesService
    post_login_notification: PostLoginNotificationService
    client_groups: ClientGroupService
    notifications: NotificationRuleService
    guests: GuestService
    catalog: CatalogService
    entitlements: EntitlementService
    offline: OfflineReplayService
    xbox: XboxService
    guest_payments: GuestSessionPaymentService
    reservations: ReservationService
    sessions: SessionService
    billing: BillingService
    billing_reconciliation: ChargeReconciliationRepository
    cash_shifts: CashShiftService
    sales: ProductSaleService
    payment_methods: PaymentMethodService
    analytics: AnalyticsService
    finance_analytics: FinanceAnalyticsService
    analytics_read_v2: AnalyticsReadService
    analytics_projection: AnalyticsProjectionService
    report_jobs: ReportJobService
    session_transfers: SessionTransferService
    client_portal: ClientPortalService
    v2_offline_login: V2OfflineLoginService | None
    v2_guest_access: V2GuestAccessService | None
    v2_deposit_credits: V2DepositCreditService | None
    command_service: WorkstationCommandService
    audit_repository: AuditRepository
    client_updates: ClientUpdateService | None = None
    updater_identity: UpdaterIdentityService | None = None
    transfer_reservations: ReservedTransferTargets | None = None
    v2_transfer_targets: V2TransferTargetService | None = None
    v2_transfer_start: V2TransferStartService | None = None
    v2_transfer_commit: V2TransferCommitService | None = None
    v2_transfer_preparation: V2TransferPreparationService | None = None
    bot_bookings: BotBookings | None = None
    night_requests: NightRequests | None = None


def build_application_services(
    settings: Settings,
    resources: InfrastructureResources,
) -> ApplicationServices:
    def engine_provider() -> AsyncEngine | None:
        return resources.engine

    postgres_engine_provider: EngineProvider = engine_provider
    analytics_read_repository: AnalyticsReadRepository
    game_launch_intervals: GameLaunchIntervalRepository
    analytics_heavy_repository: InMemoryAnalyticsHeavyRepository | PostgresAnalyticsHeavyRepository
    if settings.postgres_dsn:
        workstation_repository: WorkstationRepository = PostgresWorkstationRepository(
            postgres_engine_provider
        )
        workstation_group_repository: WorkstationGroupRepository = (
            PostgresWorkstationGroupRepository(postgres_engine_provider)
        )
        client_repository: ClientRepository = PostgresClientRepository(postgres_engine_provider)
        loyalty_repository: LoyaltyRepository = PostgresLoyaltyRepository(postgres_engine_provider)
        game_saves_repository: GameSavesRepository = PostgresGameSavesRepository(
            postgres_engine_provider
        )
        post_login_notification_repository: PostLoginNotificationRepository = (
            PostgresPostLoginNotificationRepository(postgres_engine_provider)
        )
        client_group_repository: ClientGroupRepository = PostgresClientGroupRepository(
            postgres_engine_provider
        )
        notification_repository: NotificationRuleRepository = PostgresNotificationRuleRepository(
            postgres_engine_provider
        )
        guest_repository: GuestRepository = PostgresGuestRepository(postgres_engine_provider)
        postgres_catalog = PostgresCatalogRepository(postgres_engine_provider)
        catalog_repository: CatalogRepository = postgres_catalog
        reservation_repository: ReservationRepository = PostgresReservationRepository(
            postgres_engine_provider
        )
        command_repository: WorkstationCommandRepository = PostgresWorkstationCommandRepository(
            postgres_engine_provider
        )
        release_admission = ClientReleaseAdmissionService(
            PostgresDeploymentRepository(postgres_engine_provider),
            workstation_repository,
        )
        session_repository: SessionRepository = PostgresSessionRepository(
            postgres_engine_provider, release_admission
        )
        game_launch_intervals = PostgresGameLaunchIntervalRepository(postgres_engine_provider)
        v2_session_leases = PostgresV2SessionLeaseRepository(postgres_engine_provider)
        billing_repository: ChargeRepository = PostgresChargeRepository(postgres_engine_provider)
        billing_reconciliation_repository: ChargeReconciliationRepository = (
            PostgresChargeReconciliationRepository(postgres_engine_provider)
        )
        meter_repository: MeterRepository = PostgresMeterRepository(postgres_engine_provider)
        cash_shift_repository: CashShiftRepository = PostgresCashShiftRepository(
            postgres_engine_provider
        )
        cash_approval_repository: CashApprovalRepository = PostgresCashApprovalRepository(
            postgres_engine_provider
        )
        sales_repository: ProductSaleRepository = PostgresProductSaleRepository(
            postgres_engine_provider, postgres_catalog
        )
        payment_method_repository: PaymentMethodRepository = PostgresPaymentMethodRepository(
            postgres_engine_provider
        )
        entitlement_repository: EntitlementRepository = PostgresEntitlementRepository(
            postgres_engine_provider
        )
        postgres_guest_payments = PostgresGuestSessionPaymentRepository(
            postgres_engine_provider, PostgresSessionTransactionWriter()
        )
        guest_payment_repository: GuestSessionPaymentRepository = postgres_guest_payments
        postgres_guest_access = PostgresGuestAccessGrantRepository(
            postgres_engine_provider, postgres_guest_payments.release_transfer_hold
        )
        guest_access_repository = postgres_guest_access

        async def guest_sale_hold(workstation_id: uuid.UUID, session_id: uuid.UUID | None) -> bool:
            return await postgres_guest_payments.has_transfer_hold(workstation_id, session_id) or (
                session_id is None
                and await postgres_guest_access.has_initial_access_pending(workstation_id)
            )

        transfer_repository: SessionTransferRepository = PostgresSessionTransferRepository(
            postgres_engine_provider, release_admission
        )
        offline_repository: OfflineReplayRepository = PostgresOfflineReplayRepository(
            postgres_engine_provider
        )
        analytics_repository: AnalyticsRepository = PostgresAnalyticsRepository(
            postgres_engine_provider
        )
        finance_repository: FinanceAnalyticsRepository = PostgresFinanceAnalyticsRepository(
            postgres_engine_provider
        )
        analytics_read_repository = PostgresAnalyticsReadRepository(postgres_engine_provider)
        audit_repository: AuditRepository = PostgresAuditRepository(postgres_engine_provider)
        analytics_heavy_repository = PostgresAnalyticsHeavyRepository(postgres_engine_provider)
    else:
        workstation_repository = InMemoryWorkstationRepository()
        workstation_group_repository = InMemoryWorkstationGroupRepository()
        client_repository = InMemoryClientRepository()
        loyalty_repository = InMemoryLoyaltyRepository(client_repository)
        client_group_repository = InMemoryClientGroupRepository()
        notification_repository = InMemoryNotificationRuleRepository()
        guest_repository = InMemoryGuestRepository()
        catalog_repository = InMemoryCatalogRepository()
        reservation_repository = InMemoryReservationRepository()
        command_repository = InMemoryWorkstationCommandRepository()
        session_repository = InMemorySessionRepository()
        game_launch_intervals = InMemoryGameLaunchIntervalRepository(session_repository)
        v2_session_leases = None
        billing_repository = InMemoryChargeRepository()
        billing_reconciliation_repository = InMemoryChargeReconciliationRepository()
        meter_repository = InMemoryMeterRepository()
        cash_shift_repository = InMemoryCashShiftRepository()
        cash_approval_repository = InMemoryCashApprovalRepository()
        sales_repository = InMemoryProductSaleRepository(catalog_repository)
        payment_method_repository = InMemoryPaymentMethodRepository()
        entitlement_repository = InMemoryEntitlementRepository()
        guest_payment_repository = InMemoryGuestSessionPaymentRepository()
        guest_access_repository = InMemoryGuestAccessGrantRepository()
        transfer_repository = InMemorySessionTransferRepository()
        offline_repository = InMemoryOfflineReplayRepository()
        analytics_repository = InMemoryAnalyticsRepository()
        finance_repository = InMemoryFinanceAnalyticsRepository()
        analytics_read_repository = InMemoryAnalyticsReadRepository()
        audit_repository = InMemoryAuditRepository()
        game_saves_repository = InMemoryGameSavesRepository(audit_repository)
        post_login_notification_repository = InMemoryPostLoginNotificationRepository(
            audit_repository
        )
        analytics_heavy_repository = InMemoryAnalyticsHeavyRepository()

    workstation_cache = (
        RedisWorkstationSnapshotCache(lambda: resources.redis)
        if resources.redis is not None
        else None
    )
    notifier = (
        RedisCommandNotifier(lambda: resources.redis)
        if resources.redis is not None
        else InMemoryCommandNotifier()
    )
    from gameclub_backend.modules.workstations.infrastructure.relay_http import DiyHttpRelayControl

    async def has_active_session(workstation_id: uuid.UUID) -> bool:
        return await session_repository.get_active_for_workstation(workstation_id) is not None

    workstations = WorkstationService(
        workstation_repository,
        stale_after_seconds=settings.workstation_stale_after_seconds,
        offline_after_seconds=settings.workstation_offline_after_seconds,
        groups=workstation_group_repository,
        cache=workstation_cache,
        cache_ttl_seconds=4,
        relay=DiyHttpRelayControl(),
        has_active_session=has_active_session,
    )
    client_groups = ClientGroupService(client_group_repository, audit=audit_repository)
    notifications = NotificationRuleService(notification_repository)
    session_notifications = SessionTimeNotificationLookup(notifications)
    clients = ClientService(client_repository, groups=client_group_repository)
    loyalty = LoyaltyService(
        loyalty_repository,
        clients,
        client_repository,
        sessions=_LoyaltySessionHistory(session_repository),
        intervals=LoyaltyGameIntervalsAdapter(game_launch_intervals),
        audit=audit_repository,
    )
    game_saves = GameSavesService(game_saves_repository, audit=audit_repository)
    post_login_notification = PostLoginNotificationService(
        post_login_notification_repository, audit=audit_repository
    )
    guests = GuestService(guest_repository)
    catalog = CatalogService(catalog_repository, zones=workstation_group_repository)
    cash_shifts = CashShiftService(cash_shift_repository, approvals=cash_approval_repository)
    workstation_groups = WorkstationGroupService(
        workstation_group_repository,
        zone_rate_synchronizer=catalog,
    )

    class PaidSessions:
        async def paid_session_ends_at(self, workstation_id: uuid.UUID) -> datetime.datetime | None:
            return await sessions.paid_session_ends_at(workstation_id)

    reservations = ReservationService(
        reservation_repository,
        workstations=workstation_repository,
        clients=client_repository,
        guests=guest_repository,
        paid_sessions=PaidSessions(),
        grace_period_minutes=settings.reservation_grace_period_minutes,
    )
    entitlements = EntitlementService(
        entitlement_repository,
        tariffs=catalog,
        clients=clients,
        active_sessions=session_repository,
        workstations=workstation_repository,
        cash=CashShiftEntitlementSettlement(cash_shifts),
        bonuses=clients,
        reservations=reservations,
        transaction=(lambda: application_transaction(postgres_engine_provider))
        if settings.postgres_dsn
        else None,
        lock_and_check_offline_lease=v2_session_leases.lock_and_has_active_lease
        if v2_session_leases is not None
        else None,
    )

    billing = BillingService(
        billing_repository,
        sessions=session_repository,
        workstations=workstation_repository,
        clients=clients,
        catalog=catalog,
        reconciliation=billing_reconciliation_repository,
        meter_repository=meter_repository,
        entitlements=entitlements,
    )
    guest_payments = GuestSessionPaymentService(
        guest_payment_repository,
        tariffs=catalog,
        cash=CashShiftGuestPaymentSettlement(cash_shifts),
        audit=audit_repository,
        workstations=workstation_repository,
        active_sessions=session_repository,
        reservations=reservations,
    )
    sessions = SessionService(
        session_repository,
        workstations=workstation_repository,
        clients=client_repository,
        reservations=reservations,
        guests=guest_repository,
        guest_payments=guest_payments,
        entitlements=entitlements,
        meters=meter_repository,
        tariffs=catalog,
        notifications=session_notifications,
        v2_session_leases=v2_session_leases,
        login_grant_minutes=settings.login_grant_minutes,
        bonuses=clients,
    )
    from gameclub_backend.modules.direct_payments.infrastructure.xbox_relay import (
        MemoryXboxRelayRepository,
        PostgresXboxRelayRepository,
    )

    xbox = XboxService(
        guest_payments,
        sessions,
        workstation_repository,
        PostgresXboxTransaction(postgres_engine_provider)
        if settings.postgres_dsn
        else MemoryXboxTransaction(),
        UtcClock(),
        audit=audit_repository,
        relay=DiyHttpRelayControl(),
        relay_repository=PostgresXboxRelayRepository(postgres_engine_provider)
        if settings.postgres_dsn
        else MemoryXboxRelayRepository(),
    )
    offline = OfflineReplayService(
        offline_repository,
        sessions=sessions,
        session_repository=session_repository,
        workstations=workstation_repository,
        billing=billing,
    )
    sales = ProductSaleService(
        sales_repository,
        products=catalog,
        clients=clients,
        cash=CashShiftSaleSettlement(cash_shifts),
        audit=audit_repository,
        bonuses=clients,
        transaction=(lambda: application_transaction(postgres_engine_provider))
        if settings.postgres_dsn
        else None,
        active_sessions=session_repository,
    )
    payment_methods = PaymentMethodService(payment_method_repository)

    async def custom_game_names() -> dict[str, str]:
        return {
            process.key: process.title for process in await loyalty_repository.list_game_processes()
        }

    analytics = AnalyticsService(
        analytics_repository,
        game_usage=GameUsageReadAdapter(game_launch_intervals, custom_names=custom_game_names),
    )
    finance_analytics = FinanceAnalyticsService(finance_repository, bonuses=clients)
    analytics_read_v2 = AnalyticsReadService(analytics_read_repository)
    analytics_projection = AnalyticsProjectionService(analytics_heavy_repository)
    report_jobs = ReportJobService(analytics_heavy_repository)
    command_service = WorkstationCommandService(
        command_repository,
        workstations=workstation_repository,
        notifier=notifier,
        command_ttl_seconds=settings.workstation_command_ttl_seconds,
    )
    session_transfers = SessionTransferService(
        transfer_repository,
        sessions=session_repository,
        workstations=workstation_repository,
        reservations=reservations,
        entitlements=entitlements,
        commands=command_service,
    )

    client_portal = ClientPortalService(
        clients=clients,
        sessions=sessions,
        charges=billing,
        sales=sales,
        tariffs=catalog,
        entitlements=entitlements,
        workstations=workstation_repository,
        payment_methods=payment_methods,
        reservations=reservation_repository,
        tasks=loyalty,
    )
    v2_offline_login = None
    v2_guest_access = None
    v2_token_service = JwtTokenService(settings) if settings.jwt_secret else None
    v2_deposit_credits = (
        V2DepositCreditService(
            PostgresV2DepositCreditRepository(
                postgres_engine_provider,
                clients=PostgresClientBalanceTransactionWriter(),
                cash_shifts=cash_shifts,
            )
        )
        if settings.postgres_dsn
        else None
    )
    if settings.postgres_dsn and settings.v2_snapshot_signing_key_id:
        signing_key_id, signer = create_v2_snapshot_signer(settings)
        v2_offline_login = V2OfflineLoginService(
            bonus_budgets=BonusBudgetService(
                PostgresBonusBudgetRepository(postgres_engine_provider),
                clients,
                lambda: application_transaction(postgres_engine_provider),
            ),
            workstations=workstations,
            client_portal=client_portal,
            sessions=sessions,
            client_groups=client_groups,
            snapshot_issues=V2SnapshotIssueService(
                PostgresV2SnapshotIssueRepository(
                    postgres_engine_provider,
                    PostgresSessionTransactionWriter(release_admission),
                    PostgresEntitlementTransactionWriter(),
                    read_session=read_session_in_transaction,
                )
            ),
            signing_key_id=signing_key_id,
            signer=signer,
            policy_version=settings.v2_snapshot_policy_version,
            token_service=v2_token_service,
        )
        v2_guest_access = V2GuestAccessService(
            payments=guest_payments,
            workstations=workstations,
            sessions=sessions,
            grants=guest_access_repository,
            signing_key_id=signing_key_id,
            signer=signer,
        )
    client_updates = None
    updater_identity = None
    if settings.postgres_dsn:
        client_updates = ClientUpdateService(
            PostgresDeploymentRepository(postgres_engine_provider),
            PostgresSessionAdmission(postgres_engine_provider),
            workstation_repository,
            PostgresWorkstationDeploymentFreeze(postgres_engine_provider),
            V2ClientUpdateReadiness(
                PostgresV2SessionChainRepository(postgres_engine_provider),
                PostgresV2TransferReservations(postgres_engine_provider),
            ),
            LocalClientReleaseStore(
                settings.client_release_root,
                settings.client_release_public_key,
                settings.server_release_id,
            ),
        )
        if settings.jwt_secret:
            updater_identity = UpdaterIdentityService(
                PostgresUpdaterCredentialRepository(postgres_engine_provider),
                workstation_repository,
                JwtTokenService(
                    settings.model_copy(
                        update={"jwt_access_ttl_seconds": min(settings.jwt_access_ttl_seconds, 900)}
                    )
                ),
            )
    transfer_operations = (
        PostgresV2TransferReservations(
            postgres_engine_provider, release_admission, sale_hold=guest_sale_hold
        )
        if v2_offline_login is not None
        else None
    )
    transfer_targets = (
        V2TransferTargetService(sessions, workstations, reservations, transfer_operations)
        if transfer_operations is not None
        else None
    )
    transfer_start = None
    transfer_commit = None
    if transfer_targets is not None and transfer_operations is not None:
        transfer_start = V2TransferStartService(
            sessions,
            workstations,
            transfer_targets,
            transfer_operations,
            client_portal,
            catalog,
            settings.login_grant_minutes,
            guest_clock=GuestTransferClock(guest_access_repository, guest_access_repository),
        )
        transfer_commit = V2TransferCommitService(
            workstations=workstations,
            reservations=reservations,
            operations=transfer_operations,
            chains=PostgresV2SessionChainRepository(postgres_engine_provider),
            snapshots=PostgresV2SnapshotIssueRepository(
                postgres_engine_provider, read_session=read_session_in_transaction
            ),
            start=transfer_start,
            portal=client_portal,
            client_groups=client_groups,
            entitlements=entitlements,
            signing_key_id=signing_key_id,
            signer=signer,
            guest_transfers=guest_access_repository,
            sessions=sessions,
        )
    return ApplicationServices(
        client_updates=client_updates,
        updater_identity=updater_identity,
        xbox=xbox,
        workstations=workstations,
        workstation_groups=workstation_groups,
        clients=clients,
        loyalty=loyalty,
        game_saves=game_saves,
        post_login_notification=post_login_notification,
        client_groups=client_groups,
        notifications=notifications,
        guests=guests,
        catalog=catalog,
        entitlements=entitlements,
        offline=offline,
        guest_payments=guest_payments,
        reservations=reservations,
        sessions=sessions,
        billing=billing,
        billing_reconciliation=billing_reconciliation_repository,
        cash_shifts=cash_shifts,
        sales=sales,
        payment_methods=payment_methods,
        analytics=analytics,
        finance_analytics=finance_analytics,
        analytics_read_v2=analytics_read_v2,
        analytics_projection=analytics_projection,
        report_jobs=report_jobs,
        session_transfers=session_transfers,
        client_portal=client_portal,
        v2_offline_login=v2_offline_login,
        v2_guest_access=v2_guest_access,
        transfer_reservations=transfer_operations,
        v2_transfer_targets=transfer_targets,
        v2_transfer_start=transfer_start,
        v2_transfer_commit=transfer_commit,
        v2_transfer_preparation=(
            V2TransferPreparationService(
                workstations,
                transfer_operations,
                V2ClientUpdateReadiness(PostgresV2SessionChainRepository(postgres_engine_provider)),
            )
            if transfer_operations is not None
            else None
        ),
        v2_deposit_credits=v2_deposit_credits,
        command_service=command_service,
        audit_repository=audit_repository,
        bot_bookings=(
            BotBookings(
                reservations,
                reservation_repository,
                workstations.booking_pcs,
                sessions.paid_session_ends_at,
                clients.account_password_enabled,
            )
            if isinstance(reservation_repository, PostgresReservationRepository)
            else None
        ),
        night_requests=(
            NightRequests(
                reservations,
                reservation_repository,
                workstations.booking_pcs,
                clients.account_password_enabled,
                settings.bot_max_staff_chat_id,
                settings.bot_max_staff_user_ids,
            )
            if isinstance(reservation_repository, PostgresReservationRepository)
            else None
        ),
    )
