from __future__ import annotations

import builtins
import dataclasses
import datetime
import math
import uuid
from collections.abc import Mapping

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.billing.domain import SessionMeter
from gameclub_backend.modules.catalog.domain import Tariff, TariffAudience
from gameclub_backend.modules.clients.application.bonus import BonusEarningsPort
from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.modules.direct_payments.domain import DirectPaymentStatus, GuestSessionPayment
from gameclub_backend.modules.entitlements.domain import Entitlement, EntitlementStatus
from gameclub_backend.modules.reservations.domain import ReservationStatus
from gameclub_backend.modules.sessions.application.ports import (
    ClientLookup,
    Clock,
    CompletedVisit,
    EntitlementLookup,
    GuestLookup,
    GuestPaymentLookup,
    MeterLookup,
    ReservationLookup,
    SessionRepository,
    TariffLookup,
    TimeNotificationLookup,
    V2SessionLeaseRevoker,
    VisitPosition,
    WorkstationLookup,
)
from gameclub_backend.modules.sessions.domain import (
    GuestPackageSnapshot,
    Session,
    SessionSnapshot,
    SessionStatus,
    SessionTariffSnapshot,
    SessionTimeNotification,
)
from gameclub_backend.modules.workstations.domain import (
    Workstation,
    WorkstationSessionMode,
    WorkstationStatus,
    effective_workstation_group_id,
)


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class _SnapshotSource:
    """Lazy per-snapshot reads with optional preloaded batch maps."""

    def __init__(
        self,
        service: SessionService,
        *,
        workstations: dict[uuid.UUID, Workstation | None] | None = None,
        clients: dict[uuid.UUID, Client | None] | None = None,
        entitlements: dict[uuid.UUID, tuple[Entitlement | None, list[Entitlement]]] | None = None,
        meters: dict[uuid.UUID, SessionMeter | None] | None = None,
        guest_payments: dict[uuid.UUID, GuestSessionPayment | None] | None = None,
        session_guest_payments: dict[uuid.UUID, list[GuestSessionPayment]] | None = None,
    ) -> None:
        self._service = service
        self._workstations: dict[uuid.UUID, Workstation | None] = dict(workstations or {})
        self._clients: dict[uuid.UUID, Client | None] = dict(clients or {})
        self._entitlements = dict(entitlements or {})
        self._meters = dict(meters or {})
        self._guest_payments = dict(guest_payments or {})
        self._session_guest_payments: dict[uuid.UUID, list[GuestSessionPayment]] = {
            key: list(value) for key, value in (session_guest_payments or {}).items()
        }
        self._tariffs: dict[uuid.UUID, Tariff | None] = {}
        self._per_minute_tariffs: dict[str | None, Tariff | None] = {}

    async def workstation(self, workstation_id: uuid.UUID) -> Workstation | None:
        if workstation_id not in self._workstations:
            self._workstations[workstation_id] = await self._service._workstations.get(
                workstation_id
            )
        return self._workstations[workstation_id]

    async def client(self, client_id: uuid.UUID) -> Client | None:
        if client_id not in self._clients:
            self._clients[client_id] = await self._service._clients.get(client_id)
        return self._clients[client_id]

    async def entitlements(
        self, client_id: uuid.UUID
    ) -> tuple[Entitlement | None, tuple[Entitlement, ...]]:
        if client_id not in self._entitlements:
            lookup = self._service._entitlements
            assert lookup is not None
            active = await lookup.get_active_for_client(client_id)
            items = await lookup.list_for_client(client_id)
            self._entitlements[client_id] = (active, items)
        active, items = self._entitlements[client_id]
        return active, tuple(items)

    async def meter(self, session_id: uuid.UUID) -> SessionMeter | None:
        if session_id not in self._meters:
            lookup = self._service._meters
            assert lookup is not None
            self._meters[session_id] = await lookup.get(session_id)
        return self._meters[session_id]

    async def tariff(self, tariff_id: uuid.UUID) -> Tariff | None:
        if tariff_id not in self._tariffs:
            lookup = self._service._tariffs
            assert lookup is not None
            self._tariffs[tariff_id] = await lookup.get_tariff(tariff_id)
        return self._tariffs[tariff_id]

    async def per_minute_tariff(
        self, group_id: str | None, moment: datetime.datetime
    ) -> Tariff | None:
        if group_id not in self._per_minute_tariffs:
            lookup = self._service._tariffs
            assert lookup is not None
            self._per_minute_tariffs[group_id] = await lookup.find_per_minute_tariff(
                group_id, moment
            )
        return self._per_minute_tariffs[group_id]

    async def guest_payment(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
        if payment_id not in self._guest_payments:
            lookup = self._service._guest_payments
            assert lookup is not None
            self._guest_payments[payment_id] = await lookup.get(payment_id)
        return self._guest_payments[payment_id]

    async def session_guest_payments(self, session_id: uuid.UUID) -> list[GuestSessionPayment]:
        if session_id not in self._session_guest_payments:
            lookup = self._service._guest_payments
            assert lookup is not None
            self._session_guest_payments[session_id] = await lookup.list_for_session(session_id)
        return self._session_guest_payments[session_id]

    async def due_events(
        self,
        session_id: uuid.UUID,
        remaining_minutes: int,
        source: str,
        now: datetime.datetime,
    ) -> tuple[SessionTimeNotification, ...]:
        lookup = self._service._notifications
        assert lookup is not None
        return tuple(await lookup.due_events(session_id, remaining_minutes, source, now))


class SessionService:
    LOCAL_LEDGER_SOURCE = "local_ledger"
    GUEST_LOCAL_LEDGER_SOURCE = "guest_local_ledger"
    LOCAL_SOURCES = frozenset({LOCAL_LEDGER_SOURCE, GUEST_LOCAL_LEDGER_SOURCE})

    def __init__(
        self,
        repository: SessionRepository,
        workstations: WorkstationLookup,
        clients: ClientLookup,
        reservations: ReservationLookup | None = None,
        clock: Clock | None = None,
        guests: GuestLookup | None = None,
        guest_payments: GuestPaymentLookup | None = None,
        entitlements: EntitlementLookup | None = None,
        meters: MeterLookup | None = None,
        tariffs: TariffLookup | None = None,
        notifications: TimeNotificationLookup | None = None,
        v2_session_leases: V2SessionLeaseRevoker | None = None,
        login_grant_minutes: int = 1,
        bonuses: BonusEarningsPort | None = None,
    ) -> None:
        if not 0 <= login_grant_minutes <= 4_294_967_295:
            raise ValueError("Login grant minutes must fit an unsigned 32-bit integer")
        self._login_grant_minutes = login_grant_minutes
        self._repository = repository
        self._workstations = workstations
        self._clients = clients
        self._guests = guests
        self._guest_payments = guest_payments
        self._reservations = reservations
        self._entitlements = entitlements
        self._meters = meters
        self._tariffs = tariffs
        self._notifications = notifications
        self._v2_session_leases = v2_session_leases
        self._bonuses = bonuses
        self._clock = clock or UtcClock()

    async def start(
        self,
        workstation_id: uuid.UUID,
        created_by: str,
        client_id: uuid.UUID | None = None,
        guest_name: str | None = None,
        source: str = "operator",
        reservation_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
        device_id: str | None = None,
        guest_id: uuid.UUID | None = None,
        tariff_id: uuid.UUID | None = None,
        tariff_quantity: int = 1,
        guest_payment_id: uuid.UUID | None = None,
        entitlement_id: uuid.UUID | None = None,
        persist: bool = True,
    ) -> Session:
        normalized_idempotency_key = idempotency_key.strip() if idempotency_key else None
        if idempotency_key is not None and (
            not normalized_idempotency_key or len(normalized_idempotency_key) > 128
        ):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Idempotency key is required")
        normalized_created_by = created_by.strip()
        if not normalized_created_by:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Session author is required")
        normalized_guest_name = guest_name.strip() if guest_name else None
        normalized_source = source.strip() or "operator"
        login_grant_minutes = (
            self._login_grant_minutes if normalized_source in {"device"} | self.LOCAL_SOURCES else 0
        )
        if tariff_quantity <= 0:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Tariff quantity must be positive")
        workstation = await self._workstations.get(workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        if workstation.equipment_type is EquipmentType.XBOX:
            raise ApplicationError(ErrorCode.CONFLICT, "Xbox sessions require a paid Xbox sale")
        if workstation.status is WorkstationStatus.DISABLED:
            raise ApplicationError(ErrorCode.CONFLICT, "Workstation is disabled")
        if (
            workstation.session_mode is WorkstationSessionMode.LOCAL_LEDGER
            and normalized_source not in self.LOCAL_SOURCES
        ):
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Local-ledger workstation requires a local ledger source",
            )
        if (
            workstation.session_mode is WorkstationSessionMode.SERVER_OWNED
            and normalized_source == self.LOCAL_LEDGER_SOURCE
        ):
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Server-owned workstation does not accept local ledger sessions",
            )
        effective_group_id = effective_workstation_group_id(workstation.group_id)
        if device_id is not None and workstation.device_id != device_id:
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED,
                "Device identity does not match workstation",
            )
        if client_id is not None and guest_id is not None:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Client and guest cannot be used together",
            )
        if guest_id is not None:
            if self._guests is None:
                raise ApplicationError(
                    ErrorCode.DEPENDENCY_UNAVAILABLE,
                    "Guest lookup is not configured",
                )
            guest = await self._guests.get(guest_id)
            if guest is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "Guest not found")
            if guest_name and guest_name.strip() != guest.nickname:
                raise ApplicationError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Guest name does not match guest profile",
                )
            normalized_guest_name = guest.nickname
        if client_id is None and guest_id is None:
            normalized_guest_name = normalized_guest_name or "Гость"
        if client_id is not None and await self._clients.get(client_id) is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Client not found")
        active_entitlement = None
        if client_id is not None and self._entitlements is not None:
            active_entitlement = await self._entitlements.get_active_for_client(client_id)
            if entitlement_id is not None:
                selected_entitlement = await self._entitlements.get(entitlement_id)
                if selected_entitlement is None:
                    raise ApplicationError(ErrorCode.NOT_FOUND, "Entitlement not found")
                if selected_entitlement.client_id != client_id:
                    raise ApplicationError(
                        ErrorCode.PERMISSION_DENIED,
                        "Entitlement belongs to another client",
                    )
                if active_entitlement is None or active_entitlement.id != entitlement_id:
                    raise ApplicationError(ErrorCode.CONFLICT, "Session package is not active")
            elif active_entitlement is not None:
                entitlement_id = active_entitlement.id
            if active_entitlement is not None:
                if tariff_id is None:
                    tariff_id = active_entitlement.tariff_id
                elif tariff_id != active_entitlement.tariff_id:
                    raise ApplicationError(
                        ErrorCode.CONFLICT,
                        "Selected tariff conflicts with the active package",
                    )
        if (
            client_id is not None
            and tariff_id is None
            and active_entitlement is None
            and self._tariffs is not None
        ):
            fallback_tariff = await self._tariffs.find_per_minute_tariff(
                effective_group_id,
                self._clock.now(),
            )
            if fallback_tariff is not None:
                tariff_id = fallback_tariff.id
        if tariff_id is not None and self._tariffs is not None and entitlement_id is None:
            selected_tariff = await self._tariffs.get_tariff(tariff_id)
            if selected_tariff is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "Tariff not found")
            buyer_audience = (
                TariffAudience.REGISTERED if client_id is not None else TariffAudience.GUEST
            )
            if not selected_tariff.applies_at(
                self._clock.now(), effective_group_id, buyer_audience
            ):
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    "Tariff is incompatible with this workstation zone or is not active",
                )
        if client_id is not None and guest_payment_id is not None:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Guest payment cannot be used for a client session",
            )
        paid_reservation_id = None
        if client_id is None and tariff_id is not None:
            if guest_payment_id is None:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    "Confirmed guest payment is required before starting a tariff session",
                )
            if self._guest_payments is None:
                raise ApplicationError(
                    ErrorCode.DEPENDENCY_UNAVAILABLE,
                    "Guest payment lookup is not configured",
                )
            payment = await self._guest_payments.get(guest_payment_id)
            if payment is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "Guest payment not found")
            if (
                payment.workstation_id != workstation_id
                or payment.tariff_id != tariff_id
                or payment.tariff_quantity != tariff_quantity
                or payment.guest_id != guest_id
            ):
                raise ApplicationError(ErrorCode.CONFLICT, "Guest payment does not match session")
            paid_reservation_id = payment.reservation_id
            if paid_reservation_id != reservation_id:
                raise ApplicationError(
                    ErrorCode.CONFLICT, "Guest payment does not match reservation"
                )
            if payment.status is not DirectPaymentStatus.CONFIRMED:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    "Guest payment has not been confirmed",
                )
        if reservation_id is not None:
            if self._reservations is None:
                raise ApplicationError(
                    ErrorCode.DEPENDENCY_UNAVAILABLE,
                    "Reservation lookup is not configured",
                )
            reservation = await self._reservations.get(reservation_id)
            if reservation is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "Reservation not found")
            if workstation_id not in reservation.workstation_ids or reservation.status not in {
                ReservationStatus.CONFIRMED,
                ReservationStatus.ACTIVE,
            }:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    "Reservation cannot be used for this session",
                )
        if normalized_idempotency_key:
            existing = await self._repository.get_by_idempotency_key(normalized_idempotency_key)
            if existing is not None:
                self._validate_idempotent_session(
                    existing,
                    workstation_id=workstation_id,
                    client_id=client_id,
                    guest_id=guest_id,
                    guest_name=normalized_guest_name,
                    source=normalized_source,
                    reservation_id=reservation_id,
                    created_by=normalized_created_by,
                    tariff_id=tariff_id,
                    tariff_quantity=tariff_quantity,
                    guest_payment_id=guest_payment_id,
                    login_grant_minutes=login_grant_minutes,
                    entitlement_id=entitlement_id,
                )
                return existing
        if self._reservations is not None and hasattr(self._reservations, "check_entry"):
            decision = await self._reservations.check_entry(
                workstation_id=workstation_id,
                client_id=client_id,
                guest_id=guest_id,
                now=self._clock.now(),
                **({"guest_reservation_id": paid_reservation_id} if paid_reservation_id else {}),
            )
            if not decision.allowed:
                raise ApplicationError(
                    ErrorCode.CONFLICT,
                    f"Entry denied: {decision.reason}",
                )
        if await self._repository.get_active_for_workstation(workstation_id) is not None:
            if normalized_idempotency_key:
                repeated = await self._repository.get_by_idempotency_key(normalized_idempotency_key)
                if repeated is not None:
                    self._validate_idempotent_session(
                        repeated,
                        workstation_id=workstation_id,
                        client_id=client_id,
                        guest_id=guest_id,
                        guest_name=normalized_guest_name,
                        source=normalized_source,
                        reservation_id=reservation_id,
                        created_by=normalized_created_by,
                        tariff_id=tariff_id,
                        tariff_quantity=tariff_quantity,
                        guest_payment_id=guest_payment_id,
                        login_grant_minutes=login_grant_minutes,
                        entitlement_id=entitlement_id,
                    )
                    return repeated
            raise ApplicationError(ErrorCode.CONFLICT, "Workstation already has an active session")
        if client_id is not None and await self._repository.get_active_for_client(client_id):
            raise ApplicationError(ErrorCode.CONFLICT, "Client already has an active session")

        now = self._clock.now()
        session = Session(
            id=uuid.uuid4(),
            workstation_id=workstation_id,
            client_id=client_id,
            guest_name=normalized_guest_name,
            status=SessionStatus.ACTIVE,
            started_at=now,
            ended_at=None,
            source=normalized_source,
            created_by=normalized_created_by,
            created_at=now,
            reservation_id=reservation_id,
            idempotency_key=normalized_idempotency_key,
            guest_id=guest_id,
            tariff_id=tariff_id,
            tariff_quantity=tariff_quantity,
            guest_payment_id=guest_payment_id,
            login_grant_minutes=login_grant_minutes,
            entitlement_id=entitlement_id,
        )
        if client_id is not None and self._bonuses is not None:
            await self._bonuses.begin_bonus_session(client_id, session.id)
        if not persist:
            return session
        try:
            saved = await self._repository.save(session)
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        if saved.id != session.id and normalized_idempotency_key:
            self._validate_idempotent_session(
                saved,
                workstation_id=workstation_id,
                client_id=client_id,
                guest_id=guest_id,
                guest_name=normalized_guest_name,
                source=normalized_source,
                reservation_id=reservation_id,
                created_by=normalized_created_by,
                tariff_id=tariff_id,
                tariff_quantity=tariff_quantity,
                guest_payment_id=guest_payment_id,
                login_grant_minutes=login_grant_minutes,
                entitlement_id=entitlement_id,
            )
        return saved

    async def apply_xbox_payment(self, payment: GuestSessionPayment) -> Session:
        """Apply a confirmed sale while the caller holds the place transaction lock."""
        workstation = await self._workstations.get(payment.workstation_id)
        if workstation is None or workstation.equipment_type is not EquipmentType.XBOX:
            raise ApplicationError(ErrorCode.CONFLICT, "Xbox place is required")
        if payment.status is not DirectPaymentStatus.CONFIRMED or not payment.duration_minutes:
            raise ApplicationError(ErrorCode.CONFLICT, "Confirmed time payment is required")
        if payment.guest_id is not None:
            raise ApplicationError(ErrorCode.CONFLICT, "Xbox only accepts anonymous guests")
        key = f"xbox:{payment.id}"
        session = (
            await self._repository.get(payment.session_id)
            if payment.session_id
            else await self._repository.get_by_idempotency_key(key)
        )
        if session is not None and str(payment.id) in session.applied_payment_ids:
            return session
        now = self._clock.now()
        tariff = (
            await self._tariffs.get_tariff(payment.tariff_id) if self._tariffs is not None else None
        )
        window_end = (
            tariff.usage_window_ends_at(now)
            if tariff is not None and tariff.time_restricted
            else None
        )
        if tariff is not None and tariff.time_restricted and window_end is None:
            raise ApplicationError(ErrorCode.CONFLICT, "Xbox tariff is not usable at this time")
        duration = datetime.timedelta(minutes=payment.duration_minutes * payment.tariff_quantity)

        def capped(expires_at: datetime.datetime) -> datetime.datetime:
            return min(expires_at, window_end) if window_end is not None else expires_at

        if payment.session_id:
            if (
                session is None
                or session.source != "xbox"
                or session.workstation_id != payment.workstation_id
                or session.status is not SessionStatus.ACTIVE
                or session.expires_at is None
                or session.expires_at <= now
            ):
                raise ApplicationError(ErrorCode.CONFLICT, "Xbox session has already ended")
            session = dataclasses.replace(
                session,
                expires_at=capped(session.expires_at + duration),
                applied_payment_ids=(*session.applied_payment_ids, str(payment.id)),
            )
        else:
            if await self._repository.get_active_for_workstation(payment.workstation_id):
                raise ApplicationError(ErrorCode.CONFLICT, "Xbox already has an active session")
            session = Session(
                id=uuid.uuid4(),
                workstation_id=payment.workstation_id,
                client_id=None,
                guest_name="Гость",
                status=SessionStatus.ACTIVE,
                started_at=now,
                ended_at=None,
                source="xbox",
                created_by=payment.created_by,
                created_at=now,
                idempotency_key=key,
                tariff_id=payment.tariff_id,
                tariff_quantity=payment.tariff_quantity,
                guest_payment_id=payment.id,
                expires_at=capped(now + duration),
                applied_payment_ids=(str(payment.id),),
            )
        return await self._repository.save(session)

    async def stop_xbox(self, session_id: uuid.UUID, expired_only: bool = False) -> Session:
        session = await self.get(session_id)
        if session.source != "xbox" or session.expires_at is None:
            raise ApplicationError(ErrorCode.CONFLICT, "Xbox session is required")
        now = self._clock.now()
        if session.status is SessionStatus.COMPLETED or (expired_only and session.expires_at > now):
            return session
        return await self._repository.save(session.stop(min(now, session.expires_at)))

    async def get(self, session_id: uuid.UUID) -> Session:
        session = await self._repository.get(session_id)
        if session is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Session not found")
        return session

    async def list(
        self,
        workstation_id: uuid.UUID | None = None,
        active_only: bool = False,
    ) -> list[Session]:
        return await self._repository.list(workstation_id, active_only)

    async def list_occupied_workstations(
        self, now: datetime.datetime
    ) -> dict[uuid.UUID, datetime.datetime | None]:
        """Map active places to server-recorded future ends, not projected spending time."""
        return {
            session.workstation_id: (
                session.expires_at if session.expires_at and session.expires_at > now else None
            )
            for session in await self._repository.list(active_only=True)
        }

    async def list_for_client(
        self,
        client_id: uuid.UUID,
        limit: int = 50,
    ) -> builtins.list[Session]:
        return await self._repository.list_for_client(client_id, max(1, min(limit, 100)))

    async def read_client_session_history(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> builtins.list[Session]:
        return await self._repository.read_client_session_history(client_id, start_at, end_at)

    async def list_completed_visits(
        self, client_id: uuid.UUID, before: VisitPosition | None, limit: int
    ) -> list[CompletedVisit]:
        """Return a bounded page, including at most one lookahead row."""
        return await self._repository.list_completed_visits(
            client_id, before, max(1, min(limit, 101))
        )

    async def paid_session_ends_at(self, workstation_id: uuid.UUID) -> datetime.datetime | None:
        session = await self._repository.get_active_for_workstation(workstation_id)
        if session is None:
            return None
        if session.client_id is not None and self._entitlements is not None:
            entitlement = await self._entitlements.get_active_for_client(session.client_id)
            if entitlement is not None and entitlement.remaining_minutes > 0:
                return self._clock.now() + datetime.timedelta(minutes=entitlement.remaining_minutes)
        if session.tariff_id is not None and self._tariffs is not None:
            tariff = await self._tariffs.get_tariff(session.tariff_id)
            if tariff is not None and tariff.billing_mode.value == "block":
                return session.started_at + datetime.timedelta(
                    minutes=tariff.duration_minutes * session.tariff_quantity
                )
        return None

    async def snapshot(
        self,
        session_id: uuid.UUID,
        now: datetime.datetime | None = None,
    ) -> SessionSnapshot:
        session = await self.get(session_id)
        source = _SnapshotSource(self)
        workstation = await source.workstation(session.workstation_id)
        if workstation is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
        return await self._build_snapshot(session, workstation, now, source)

    async def snapshots_for_workstations(
        self,
        workstations_by_id: Mapping[uuid.UUID, Workstation],
        now: datetime.datetime | None = None,
    ) -> dict[uuid.UUID, SessionSnapshot]:
        sessions = await self._repository.list(active_only=True)
        if not sessions:
            return {}
        server_time = now or self._clock.now()
        if server_time.tzinfo is None:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Session snapshot time must include timezone",
            )
        session_ids = [session.id for session in sessions]
        client_ids = {session.client_id for session in sessions if session.client_id is not None}
        payment_ids = {
            session.guest_payment_id for session in sessions if session.guest_payment_id is not None
        }
        guest_package_sessions = [
            session
            for session in sessions
            if session.client_id is None
            and session.guest_payment_id is not None
            and session.status is SessionStatus.ACTIVE
        ]
        clients: dict[uuid.UUID, Client | None] = {client_id: None for client_id in client_ids}
        if client_ids:
            clients.update(await self._clients.get_many(client_ids))
        entitlements: dict[uuid.UUID, tuple[Entitlement | None, list[Entitlement]]] = {
            client_id: (None, []) for client_id in client_ids
        }
        if client_ids and self._entitlements is not None:
            grouped_entitlements = await self._entitlements.list_for_clients(client_ids)
            for client_id in client_ids:
                items = grouped_entitlements.get(client_id, [])
                active = next(
                    (item for item in items if item.status is EntitlementStatus.ACTIVE),
                    None,
                )
                entitlements[client_id] = (active, items)
        meters: dict[uuid.UUID, SessionMeter | None] = {
            session_id: None for session_id in session_ids
        }
        if self._meters is not None:
            meters.update(await self._meters.get_many(session_ids))
        guest_payments: dict[uuid.UUID, GuestSessionPayment | None] = {
            payment_id: None for payment_id in payment_ids
        }
        session_guest_payments: dict[uuid.UUID, list[GuestSessionPayment]] = {
            session.id: [] for session in guest_package_sessions
        }
        if self._guest_payments is not None:
            if payment_ids:
                guest_payments.update(await self._guest_payments.get_many(payment_ids))
            if guest_package_sessions:
                session_guest_payments.update(
                    await self._guest_payments.list_for_sessions(
                        {session.id for session in guest_package_sessions}
                    )
                )
        source = _SnapshotSource(
            self,
            workstations=dict(workstations_by_id),
            clients=clients,
            entitlements=entitlements,
            meters=meters,
            guest_payments=guest_payments,
            session_guest_payments=session_guest_payments,
        )
        snapshots: dict[uuid.UUID, SessionSnapshot] = {}
        for session in sessions:
            workstation = await source.workstation(session.workstation_id)
            if workstation is None:
                raise ApplicationError(ErrorCode.NOT_FOUND, "Workstation not found")
            snapshots[session.workstation_id] = await self._build_snapshot(
                session, workstation, server_time, source
            )
        return snapshots

    async def _build_snapshot(
        self,
        session: Session,
        workstation: Workstation,
        now: datetime.datetime | None,
        source: _SnapshotSource,
    ) -> SessionSnapshot:
        client = await source.client(session.client_id) if session.client_id else None
        active_entitlement = None
        entitlements: tuple[Entitlement, ...] = ()
        if session.client_id is not None and self._entitlements is not None:
            active_entitlement, entitlements = await source.entitlements(session.client_id)
        tariff_names: dict[uuid.UUID, str] = {}
        if self._tariffs is not None:
            for tariff_id in {item.tariff_id for item in entitlements}:
                tariff = await source.tariff(tariff_id)
                if tariff is not None:
                    tariff_names[tariff.id] = tariff.name
        meter = await source.meter(session.id) if self._meters is not None else None
        server_time = now or self._clock.now()
        if server_time.tzinfo is None:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Session snapshot time must include timezone",
            )
        active_tariff = None
        snapshot_tariff_id = session.tariff_id or (meter.tariff_id if meter is not None else None)
        if snapshot_tariff_id is not None and self._tariffs is not None:
            tariff = await source.tariff(snapshot_tariff_id)
            if tariff is not None:
                elapsed_minutes = self._elapsed_minutes(
                    session.started_at,
                    session.ended_at or server_time,
                )
                total_minutes = tariff.duration_minutes * session.tariff_quantity
                remaining_minutes = (
                    max(0, total_minutes - elapsed_minutes)
                    if tariff.billing_mode.value == "block"
                    else 0
                )
                active_tariff = SessionTariffSnapshot(
                    id=tariff.id,
                    name=tariff.name,
                    billing_mode=tariff.billing_mode.value,
                    duration_minutes=tariff.duration_minutes,
                    quantity=session.tariff_quantity,
                    elapsed_minutes=elapsed_minutes,
                    remaining_minutes=remaining_minutes,
                    price_per_minute_cents=tariff.price_per_minute_cents,
                    free_minutes=tariff.free_minutes,
                )
        elapsed_minutes = self._elapsed_minutes(
            session.started_at,
            session.ended_at or server_time,
        )
        guest_packages: list[GuestPackageSnapshot] = []
        if (
            session.client_id is None
            and session.guest_payment_id is not None
            and session.status is SessionStatus.ACTIVE
            and self._guest_payments is not None
        ):
            first = await source.guest_payment(session.guest_payment_id)
            payments = ([first] if first is not None else []) + await source.session_guest_payments(
                session.id
            )
            # V2 consumes at UTC minute boundaries, not by rounding a partial minute up.
            end = (
                (session.ended_at or server_time)
                .astimezone(datetime.UTC)
                .replace(second=0, microsecond=0)
            )
            start = session.started_at.astimezone(datetime.UTC).replace(second=0, microsecond=0)
            consumed_minutes = max(0, int((end - start).total_seconds() // 60))
            for payment in payments:
                if payment.status is not DirectPaymentStatus.CONFIRMED:
                    continue
                duration = payment.duration_minutes
                name = payment.tariff_name
                if duration is None and self._tariffs is not None:
                    tariff = await source.tariff(payment.tariff_id)
                    if tariff is not None:
                        duration, name = tariff.duration_minutes, tariff.name
                total = (duration or 0) * payment.tariff_quantity
                remaining = max(0, total - consumed_minutes)
                consumed_minutes = max(0, consumed_minutes - total)
                if remaining > 0:
                    guest_packages.append(
                        GuestPackageSnapshot(
                            id=payment.id,
                            tariff_id=payment.tariff_id,
                            tariff_name=name or "Гостевой тариф",
                            duration_minutes=total,
                            remaining_minutes=remaining,
                            status="active" if not guest_packages else "queued",
                        )
                    )
        if session.source == "xbox" and session.expires_at is not None:
            remaining = (
                max(0, math.ceil((session.expires_at - server_time).total_seconds() / 60))
                if session.status is SessionStatus.ACTIVE
                else 0
            )
            total = max(1, int((session.expires_at - session.started_at).total_seconds() // 60))
            first = (
                await source.guest_payment(session.guest_payment_id)
                if self._guest_payments and session.guest_payment_id
                else None
            )
            active_tariff = SessionTariffSnapshot(
                id=session.tariff_id,
                name=first.tariff_name if first and first.tariff_name else "Xbox",
                billing_mode="block",
                duration_minutes=total,
                quantity=1,
                elapsed_minutes=max(0, total - remaining),
                remaining_minutes=remaining,
            )
            guest_packages = []
        balance_remaining_minutes = None
        if client is not None and self._tariffs is not None:
            per_minute_tariff = (
                await source.tariff(snapshot_tariff_id)
                if snapshot_tariff_id is not None
                and active_tariff is not None
                and active_tariff.billing_mode == "per_minute"
                else await source.per_minute_tariff(
                    effective_workstation_group_id(workstation.group_id),
                    server_time,
                )
            )
            if per_minute_tariff is not None and per_minute_tariff.price_per_minute_cents > 0:
                balance_remaining_minutes = max(
                    0,
                    client.balance_cents // per_minute_tariff.price_per_minute_cents,
                )
        time_notifications: tuple[SessionTimeNotification, ...] = ()
        if self._notifications is not None and session.status is SessionStatus.ACTIVE:
            if active_entitlement is not None:
                notification_remaining_minutes = active_entitlement.remaining_minutes
                notification_source = f"package:{active_entitlement.id}"
            elif active_tariff is not None and active_tariff.billing_mode == "block":
                notification_remaining_minutes = active_tariff.remaining_minutes
                notification_source = f"tariff:{active_tariff.id}"
            elif balance_remaining_minutes is not None:
                notification_remaining_minutes = balance_remaining_minutes
                notification_source = "balance"
            elif session.login_grant_minutes:
                notification_remaining_minutes = max(
                    0,
                    session.login_grant_minutes - elapsed_minutes,
                )
                notification_source = "login_grant"
            else:
                notification_remaining_minutes = None
                notification_source = ""
            if notification_remaining_minutes is not None:
                time_notifications = await source.due_events(
                    session.id,
                    notification_remaining_minutes,
                    notification_source,
                    server_time,
                )
        return SessionSnapshot(
            schema_version=1,
            server_time=server_time,
            session=session,
            workstation_id=workstation.id,
            device_id=workstation.device_id,
            zone_id=workstation.group_id,
            client_id=session.client_id,
            balance_cents=client.balance_cents if client else None,
            balance_bonus=client.balance_bonus if client else None,
            active_entitlement=active_entitlement,
            entitlements=entitlements,
            meter=meter,
            active_tariff=active_tariff,
            login_grant_remaining_minutes=max(
                0,
                session.login_grant_minutes - elapsed_minutes,
            ),
            allowed_actions=("stop",) if session.status is SessionStatus.ACTIVE else (),
            tariff_names=tariff_names,
            balance_remaining_minutes=balance_remaining_minutes,
            time_notifications=time_notifications,
            guest_packages=tuple(guest_packages),
        )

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
    def _validate_idempotent_session(
        existing: Session,
        *,
        workstation_id: uuid.UUID,
        client_id: uuid.UUID | None,
        guest_id: uuid.UUID | None,
        guest_name: str | None,
        source: str,
        reservation_id: uuid.UUID | None,
        created_by: str,
        tariff_id: uuid.UUID | None,
        tariff_quantity: int,
        guest_payment_id: uuid.UUID | None,
        login_grant_minutes: int,
        entitlement_id: uuid.UUID | None,
    ) -> None:
        if (
            existing.workstation_id != workstation_id
            or existing.client_id != client_id
            or existing.guest_id != guest_id
            or existing.guest_name != guest_name
            or existing.source != source
            or existing.reservation_id != reservation_id
            or existing.created_by != created_by
            or existing.tariff_id != tariff_id
            or existing.tariff_quantity != tariff_quantity
            or existing.guest_payment_id != guest_payment_id
            or existing.login_grant_minutes != login_grant_minutes
            or existing.entitlement_id != entitlement_id
        ):
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Idempotency key belongs to another session",
            )

    async def stop(self, session_id: uuid.UUID, device_id: str | None = None) -> Session:
        session = await self.get(session_id)
        if session.source == "xbox":
            raise ApplicationError(ErrorCode.CONFLICT, "Use the Xbox completion endpoint")
        if device_id is not None:
            workstation = await self._workstations.get(session.workstation_id)
            if workstation is None or workstation.device_id != device_id:
                raise ApplicationError(
                    ErrorCode.PERMISSION_DENIED,
                    "Device identity does not match workstation",
                )
        if session.status is SessionStatus.COMPLETED and session.source in self.LOCAL_SOURCES:
            if (
                session.client_id is not None
                and self._bonuses is not None
                and session.source != self.LOCAL_LEDGER_SOURCE
            ):
                await self._bonuses.finish_bonus_session(session.client_id, session.id)
            if self._v2_session_leases is not None:
                await self._v2_session_leases.revoke(
                    session.id,
                    session.ended_at or self._clock.now(),
                )
            return session
        now = self._clock.now()
        try:
            saved = await self._repository.save(session.stop(now))
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        if saved.source in self.LOCAL_SOURCES and self._v2_session_leases is not None:
            await self._v2_session_leases.revoke(saved.id, saved.ended_at or now)
        if saved.client_id is not None and self._entitlements is not None:
            await self._entitlements.burn_active_for_client(saved.client_id, "session_stop")
        # V2 releases only after its ordered stop fact, after all pending debits.
        if (
            saved.client_id is not None
            and self._bonuses is not None
            and saved.source != self.LOCAL_LEDGER_SOURCE
        ):
            await self._bonuses.finish_bonus_session(saved.client_id, saved.id)
        return saved

    async def interrupt(
        self,
        session_id: uuid.UUID,
        interrupted_by: str,
        reason: str,
        idempotency_key: str,
    ) -> Session:
        """Operator action for an early finish; repeated completion is harmless."""
        if not interrupted_by.strip():
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Session interrupter is required")
        normalized_reason = reason.strip()
        if not normalized_reason or len(normalized_reason) > 256:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Interruption reason is required")
        normalized_idempotency_key = idempotency_key.strip()
        if not normalized_idempotency_key or len(normalized_idempotency_key) > 128:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Idempotency key is required")

        session = await self.get(session_id)
        now = self._clock.now()
        try:
            saved = await self._repository.save(session.interrupt(now))
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        if saved.source == self.LOCAL_LEDGER_SOURCE and self._v2_session_leases is not None:
            await self._v2_session_leases.revoke(saved.id, saved.ended_at or now)
        if saved.client_id is not None and self._entitlements is not None:
            await self._entitlements.burn_active_for_client(saved.client_id, normalized_reason)
        if (
            saved.client_id is not None
            and self._bonuses is not None
            and saved.source != self.LOCAL_LEDGER_SOURCE
        ):
            await self._bonuses.finish_bonus_session(saved.client_id, saved.id)
        return saved
