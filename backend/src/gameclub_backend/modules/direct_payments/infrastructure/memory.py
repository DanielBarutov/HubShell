import asyncio
import datetime
import typing
import uuid

from gameclub_backend.modules.direct_payments.domain import DirectPaymentStatus, GuestSessionPayment


class InMemoryGuestSessionPaymentRepository:
    def __init__(self) -> None:
        self._items: dict[uuid.UUID, GuestSessionPayment] = {}
        self._by_key: dict[str, uuid.UUID] = {}
        self._lock = asyncio.Lock()

    async def list_for_session(self, session_id: uuid.UUID) -> list[GuestSessionPayment]:
        return sorted(
            (
                item
                for item in self._items.values()
                if item.session_id == session_id and item.status is DirectPaymentStatus.CONFIRMED
            ),
            key=lambda item: item.created_at,
        )

    async def list_for_sessions(
        self, session_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[GuestSessionPayment]]:
        ids = set(session_ids)
        grouped: dict[uuid.UUID, list[GuestSessionPayment]] = {}
        for item in self._items.values():
            if (
                item.session_id in ids
                and item.status is DirectPaymentStatus.CONFIRMED
                and item.session_id is not None
            ):
                grouped.setdefault(item.session_id, []).append(item)
        return {
            session_id: sorted(items, key=lambda item: item.created_at)
            for session_id, items in grouped.items()
        }

    async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
        return self._items.get(payment_id)

    async def get_many(
        self, payment_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, GuestSessionPayment]:
        ids = set(payment_ids)
        return {payment_id: item for payment_id, item in self._items.items() if payment_id in ids}

    async def get_by_idempotency_key(self, key: str) -> GuestSessionPayment | None:
        payment_id = self._by_key.get(key)
        return self._items.get(payment_id) if payment_id else None

    async def save(
        self, payment: GuestSessionPayment, *, expected: GuestSessionPayment | None = None
    ) -> GuestSessionPayment:
        async with self._lock:
            existing = await self.get_by_idempotency_key(payment.idempotency_key)
            if existing is not None:
                if (
                    existing.workstation_id != payment.workstation_id
                    or existing.session_id != payment.session_id
                    or existing.reservation_id != payment.reservation_id
                    or existing.tariff_id != payment.tariff_id
                    or existing.tariff_quantity != payment.tariff_quantity
                    or existing.guest_id != payment.guest_id
                    or existing.total_price_cents != payment.total_price_cents
                    or existing.payment_parts != payment.payment_parts
                ):
                    raise ValueError("Idempotency key belongs to another payment")
                if (
                    existing.id != payment.id
                    or existing.status is DirectPaymentStatus.CONFIRMED
                    or (expected is not None and existing != expected)
                ):
                    return existing
                self._items[payment.id] = payment
                return payment
            self._items[payment.id] = payment
            self._by_key[payment.idempotency_key] = payment.id
            return payment

    async def list_recoverable(
        self,
        limit: int = 100,
        now: datetime.datetime | None = None,
    ) -> list[GuestSessionPayment]:
        moment = now or datetime.datetime.now(datetime.UTC)
        return [item for item in self._items.values() if item.is_due(moment)][
            : max(1, min(limit, 500))
        ]
