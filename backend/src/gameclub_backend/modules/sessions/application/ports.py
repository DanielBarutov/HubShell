from __future__ import annotations

import builtins
import datetime
import typing
import uuid
from dataclasses import dataclass

from gameclub_backend.modules.catalog.domain import Tariff
from gameclub_backend.modules.clients.domain import Client, Guest
from gameclub_backend.modules.direct_payments.domain import GuestSessionPayment
from gameclub_backend.modules.entitlements.domain import Entitlement
from gameclub_backend.modules.reservations.domain import Reservation
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    Session,
    SessionTimeNotification,
    SessionTransferOffer,
)
from gameclub_backend.modules.workstations.domain import Workstation

VisitPosition = tuple[datetime.datetime, uuid.UUID]


@dataclass(frozen=True)
class CompletedVisit:
    id: uuid.UUID
    started_at: datetime.datetime
    ended_at: datetime.datetime


class GameLaunchIntervalTransactionWriter(typing.Protocol):
    async def save(self, transaction: typing.Any, interval: GameLaunchInterval) -> None:
        """Save a confirmed launch interval in a caller-owned transaction."""


class GameLaunchIntervalRepository(typing.Protocol):
    async def list_overlapping(
        self,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        client_id: uuid.UUID | None = None,
        completed_only: bool = False,
    ) -> builtins.list[GameLaunchInterval]:
        """Return confirmed intervals overlapping [start_at, end_at)."""


class SessionRepository(typing.Protocol):
    async def get(self, session_id: uuid.UUID) -> Session | None:
        """Return a session by ID."""

    async def get_active_for_workstation(self, workstation_id: uuid.UUID) -> Session | None:
        """Return the active session for one workstation, if any."""

    async def get_active_for_client(self, client_id: uuid.UUID) -> Session | None:
        """Return the active session for one registered client, if any."""

    async def get_by_idempotency_key(self, idempotency_key: str) -> Session | None:
        """Return a session created by the same idempotency key."""

    async def list(
        self,
        workstation_id: uuid.UUID | None = None,
        active_only: bool = False,
    ) -> builtins.list[Session]:
        """Return sessions for operator display."""

    async def list_for_client(self, client_id: uuid.UUID, limit: int) -> builtins.list[Session]:
        """Return recent sessions belonging to one client."""

    async def read_client_session_history(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> builtins.list[Session]:
        """Return non-cancelled sessions that overlap the requested period."""

    async def list_completed_visits(
        self, client_id: uuid.UUID, before: VisitPosition | None, limit: int
    ) -> builtins.list[CompletedVisit]:
        """Return completed sessions with recorded ends, ordered by start and ID descending."""

    async def save(self, session: Session) -> Session:
        """Persist a session or its lifecycle transition."""


class V2SessionLeaseRevoker(typing.Protocol):
    async def revoke(self, session_id: uuid.UUID, revoked_at: datetime.datetime) -> None:
        """Revoke the V2 lease when its server session completes."""


class SessionTransactionReader(typing.Protocol):
    async def __call__(
        self, transaction: typing.Any, session_id: uuid.UUID, *, for_update: bool = False
    ) -> Session | None:
        """Return a session without exposing its storage model."""


class SessionTransactionWriter(typing.Protocol):
    async def require_access(
        self,
        transaction: typing.Any,
        session_id: uuid.UUID,
        workstation_id: uuid.UUID | None = None,
    ) -> None:
        """Check durable admission before issuing or recovering a signed access grant."""

    async def save(self, transaction: typing.Any, session: Session) -> Session:
        """Save a session in a transaction owned by a cross-module use case."""

    async def complete(
        self,
        transaction: typing.Any,
        session_id: uuid.UUID,
        ended_at: datetime.datetime,
    ) -> Session | None:
        """Complete one session in a transaction owned by a cross-module use case."""


class SessionTransferRepository(typing.Protocol):
    async def get(self, offer_id: uuid.UUID) -> SessionTransferOffer | None:
        """Return a transfer offer by ID."""

    async def get_by_idempotency_key(self, key: str) -> SessionTransferOffer | None:
        """Return an offer created by the same request key."""

    async def get_pending_for_client(self, client_id: uuid.UUID) -> SessionTransferOffer | None:
        """Return the newest pending transfer request for one client."""

    async def save(self, offer: SessionTransferOffer) -> SessionTransferOffer:
        """Persist an offer transition idempotently."""


class WorkstationLookup(typing.Protocol):
    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        """Return a workstation by ID."""


class ClientLookup(typing.Protocol):
    async def get(self, client_id: uuid.UUID) -> Client | None:
        """Return a client by ID."""

    async def get_many(self, client_ids: typing.Collection[uuid.UUID]) -> dict[uuid.UUID, Client]:
        """Return clients for the given IDs keyed by ID."""


class GuestLookup(typing.Protocol):
    async def get(self, guest_id: uuid.UUID) -> Guest | None:
        """Return a guest by ID."""


class GuestPaymentLookup(typing.Protocol):
    async def list_for_session(self, session_id: uuid.UUID) -> list[GuestSessionPayment]:
        """Return confirmed additional guest payments in sale order."""

    async def list_for_sessions(
        self, session_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[GuestSessionPayment]]:
        """Return confirmed guest payments grouped by session ID."""

    async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
        """Return a confirmed direct payment for a guest session."""

    async def get_many(
        self, payment_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, GuestSessionPayment]:
        """Return direct payments for the given IDs keyed by ID."""


class EntitlementLookup(typing.Protocol):
    async def get(self, entitlement_id: uuid.UUID) -> Entitlement | None:
        """Return one package entitlement."""

    async def get_active_for_client(self, client_id: uuid.UUID) -> Entitlement | None:
        """Return the active package for a client."""

    async def list_for_client(self, client_id: uuid.UUID) -> list[Entitlement]:
        """Return the ordered package queue for a client."""

    async def list_for_clients(
        self, client_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[Entitlement]]:
        """Return ordered package queues grouped by client ID."""

    async def burn_active_for_client(self, client_id: uuid.UUID, reason: str) -> Entitlement | None:
        """Burn the currently active package after an explicit session stop."""


class MeterLookup(typing.Protocol):
    async def get(self, session_id: uuid.UUID):
        """Return the current session meter, if one has started."""

    async def get_many(
        self, session_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, typing.Any]:
        """Return session meters for the given session IDs keyed by session ID."""


class TariffLookup(typing.Protocol):
    async def get_tariff(self, tariff_id: uuid.UUID) -> Tariff | None:
        """Return the tariff used to build a server-owned session snapshot."""

    async def find_per_minute_tariff(
        self,
        group_id: str | None,
        moment: datetime.datetime,
    ) -> Tariff | None:
        """Return the applicable zone fallback tariff for a client session."""


class ReservationLookup(typing.Protocol):
    async def get(self, reservation_id: uuid.UUID) -> Reservation:
        """Return a reservation by ID."""


class Clock(typing.Protocol):
    def now(self) -> datetime.datetime:
        """Return an aware UTC datetime."""


class TimeNotificationLookup(typing.Protocol):
    async def due_events(
        self,
        session_id: uuid.UUID,
        remaining_minutes: int,
        source: str,
        now: datetime.datetime,
    ) -> list[SessionTimeNotification]:
        """Return server-backed time notifications for a current snapshot."""


class SessionAdmission(typing.Protocol):
    def policy_change(self) -> typing.AsyncContextManager[None]:
        """Serialize release-policy writes with all session admission paths."""

    async def block(self, deployment_id: uuid.UUID, workstation_ids: tuple[uuid.UUID, ...]) -> None:
        """Block idle targets atomically; disjoint deployments may proceed independently."""

    async def unblock(self, deployment_id: uuid.UUID) -> None:
        """Release only this deployment's barrier after verified completion."""


class ClientReleaseAdmission(typing.Protocol):
    async def require_release(self, workstation_id: uuid.UUID) -> None:
        """Require a compatible running GUI for new PC access, preserving active play."""
