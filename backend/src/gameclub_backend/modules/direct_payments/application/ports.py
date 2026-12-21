import datetime
import typing
import uuid

from gameclub_backend.modules.direct_payments.domain import GuestSessionPayment
from gameclub_backend.modules.sessions.domain import Session
from gameclub_backend.modules.workstations.domain import Workstation


class GuestSessionPaymentRepository(typing.Protocol):
    async def list_for_session(self, session_id: uuid.UUID) -> list[GuestSessionPayment]:
        """Return confirmed additional guest payments in sale order."""

    async def list_for_sessions(
        self, session_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[GuestSessionPayment]]:
        """Return confirmed guest payments grouped by session ID."""

    async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
        """Return one confirmed guest payment."""

    async def get_many(
        self, payment_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, GuestSessionPayment]:
        """Return direct payments for the given IDs keyed by ID."""

    async def get_by_idempotency_key(self, key: str) -> GuestSessionPayment | None:
        """Return the payment created by the same request."""

    async def save(
        self, payment: GuestSessionPayment, *, expected: GuestSessionPayment | None = None
    ) -> GuestSessionPayment:
        """Persist a payment state, or return the current one if it no longer matches expected."""

    async def list_recoverable(
        self,
        limit: int = 100,
        now: datetime.datetime | None = None,
    ) -> list[GuestSessionPayment]:
        """Return pending payments eligible for durable reconciliation."""


class TariffLookup(typing.Protocol):
    async def get_tariff(self, tariff_id: uuid.UUID):
        """Return the tariff snapshot used for direct payment."""


class WorkstationLookup(typing.Protocol):
    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        """Return the workstation receiving the guest session."""


class ActiveSessionLookup(typing.Protocol):
    async def get_active_for_workstation(self, workstation_id: uuid.UUID) -> Session | None:
        """Return the active server session for one workstation, if any."""


class CashDirectSettlement(typing.Protocol):
    async def settle(
        self,
        shift_id: uuid.UUID,
        amount_cents: int,
        payment_idempotency_key: str,
        actor_id: str,
    ) -> None:
        """Record confirmed cash for a guest tariff payment."""


class Clock(typing.Protocol):
    def now(self) -> datetime.datetime:
        """Return an aware UTC datetime."""
