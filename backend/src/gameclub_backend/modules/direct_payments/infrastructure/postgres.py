import datetime
import typing
import uuid

from sqlalchemy import Boolean, DateTime, Integer, String, select, update
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.infrastructure.postgres_locks import lock_advisory_xact
from gameclub_backend.modules.direct_payments.domain import (
    DirectPaymentStatus,
    GuestSessionPayment,
)
from gameclub_backend.modules.payment_methods.domain import PaymentPart


class GuestSaleAdmission(typing.Protocol):
    async def require_guest_sale(
        self, transaction: AsyncSession, workstation_id: uuid.UUID, session_id: uuid.UUID | None
    ) -> None: ...


class DirectPaymentBase(DeclarativeBase):
    pass


class GuestSessionPaymentModel(DirectPaymentBase):
    __tablename__ = "guest_session_payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workstation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    tariff_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    tariff_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    tariff_quantity: Mapped[int] = mapped_column(Integer())
    guest_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    guest_name: Mapped[str] = mapped_column(String(128))
    total_price_cents: Mapped[int] = mapped_column(Integer())
    payment_parts: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    cash_shift_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(128), nullable=False, server_default="system")
    attempts: Mapped[int] = mapped_column(Integer(), nullable=False, server_default="0")
    next_attempt_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    settlement_error: Mapped[str | None] = mapped_column(String(1_000), nullable=True)

    transfer_hold: Mapped[bool] = mapped_column(Boolean(), default=False, server_default="false")

    equipment_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pc", server_default="pc"
    )
    zone_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    def to_domain(self) -> GuestSessionPayment:
        return GuestSessionPayment(
            id=self.id,
            workstation_id=self.workstation_id,
            session_id=self.session_id,
            reservation_id=self.reservation_id,
            duration_minutes=self.duration_minutes,
            tariff_name=self.tariff_name,
            equipment_type=self.equipment_type,
            zone_id=self.zone_id,
            tariff_id=self.tariff_id,
            tariff_quantity=self.tariff_quantity,
            guest_id=self.guest_id,
            guest_name=self.guest_name,
            total_price_cents=self.total_price_cents,
            payment_parts=tuple(PaymentPart.from_dict(item) for item in self.payment_parts),
            cash_shift_id=self.cash_shift_id,
            status=DirectPaymentStatus(self.status),
            idempotency_key=self.idempotency_key,
            created_at=self.created_at,
            created_by=self.created_by,
            attempts=self.attempts,
            next_attempt_at=self.next_attempt_at,
            settlement_error=self.settlement_error,
        )

    @classmethod
    def from_domain(cls, payment: GuestSessionPayment) -> "GuestSessionPaymentModel":
        return cls(
            id=payment.id,
            workstation_id=payment.workstation_id,
            session_id=payment.session_id,
            reservation_id=payment.reservation_id,
            duration_minutes=payment.duration_minutes,
            tariff_name=payment.tariff_name,
            equipment_type=payment.equipment_type,
            zone_id=payment.zone_id,
            tariff_id=payment.tariff_id,
            tariff_quantity=payment.tariff_quantity,
            guest_id=payment.guest_id,
            guest_name=payment.guest_name,
            total_price_cents=payment.total_price_cents,
            payment_parts=[part.as_dict() for part in payment.payment_parts],
            cash_shift_id=payment.cash_shift_id,
            status=payment.status.value,
            idempotency_key=payment.idempotency_key,
            created_at=payment.created_at,
            created_by=payment.created_by,
            attempts=payment.attempts,
            next_attempt_at=payment.next_attempt_at,
            settlement_error=payment.settlement_error,
        )


class PostgresGuestSessionPaymentRepository:
    def __init__(
        self, engine_provider: EngineProvider, admission: GuestSaleAdmission | None = None
    ) -> None:
        self._engine_provider = engine_provider
        self._admission = admission

    async def has_transfer_hold(
        self, workstation_id: uuid.UUID, session_id: uuid.UUID | None
    ) -> bool:
        async with open_session(self._engine_provider) as db:
            return (
                await db.scalar(
                    select(GuestSessionPaymentModel.id)
                    .where(
                        GuestSessionPaymentModel.workstation_id == workstation_id,
                        GuestSessionPaymentModel.session_id == session_id,
                        GuestSessionPaymentModel.transfer_hold,
                    )
                    .limit(1)
                )
                is not None
            )

    async def release_transfer_hold(self, payment_id: uuid.UUID) -> None:
        async with open_session(self._engine_provider) as db:
            async with begin_session(db):
                await db.execute(
                    update(GuestSessionPaymentModel)
                    .where(GuestSessionPaymentModel.id == payment_id)
                    .values(transfer_hold=False)
                )

    async def list_for_session(self, session_id: uuid.UUID) -> list[GuestSessionPayment]:
        async with open_session(self._engine_provider) as session:
            models = await session.scalars(
                select(GuestSessionPaymentModel)
                .where(
                    GuestSessionPaymentModel.session_id == session_id,
                    GuestSessionPaymentModel.status == DirectPaymentStatus.CONFIRMED.value,
                )
                .order_by(GuestSessionPaymentModel.created_at)
            )
            return [model.to_domain() for model in models]

    async def list_for_sessions(
        self, session_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[GuestSessionPayment]]:
        ids = tuple(session_ids)
        if not ids:
            return {}
        async with open_session(self._engine_provider) as session:
            models = await session.scalars(
                select(GuestSessionPaymentModel)
                .where(
                    GuestSessionPaymentModel.session_id.in_(ids),
                    GuestSessionPaymentModel.status == DirectPaymentStatus.CONFIRMED.value,
                )
                .order_by(GuestSessionPaymentModel.session_id, GuestSessionPaymentModel.created_at)
            )
            grouped: dict[uuid.UUID, list[GuestSessionPayment]] = {}
            for model in models:
                assert model.session_id is not None
                grouped.setdefault(model.session_id, []).append(model.to_domain())
            return grouped

    async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(GuestSessionPaymentModel, payment_id)
            return model.to_domain() if model else None

    async def get_many(
        self, payment_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, GuestSessionPayment]:
        ids = tuple(payment_ids)
        if not ids:
            return {}
        async with open_session(self._engine_provider) as session:
            models = await session.scalars(
                select(GuestSessionPaymentModel).where(GuestSessionPaymentModel.id.in_(ids))
            )
            return {model.id: model.to_domain() for model in models}

    async def get_by_idempotency_key(self, key: str) -> GuestSessionPayment | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(GuestSessionPaymentModel).where(
                    GuestSessionPaymentModel.idempotency_key == key
                )
            )
            return model.to_domain() if model else None

    async def save(
        self, payment: GuestSessionPayment, *, expected: GuestSessionPayment | None = None
    ) -> GuestSessionPayment:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                await lock_advisory_xact(session, f"guest-payment:{payment.idempotency_key}")
                model = await session.scalar(
                    select(GuestSessionPaymentModel).where(
                        GuestSessionPaymentModel.idempotency_key == payment.idempotency_key
                    )
                )
                if model is not None:
                    existing = model.to_domain()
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
                        model.id != payment.id
                        or existing.status is DirectPaymentStatus.CONFIRMED
                        or (expected is not None and existing != expected)
                    ):
                        return existing
                    model.status = payment.status.value
                    model.created_by = payment.created_by
                    model.attempts = payment.attempts
                    model.next_attempt_at = payment.next_attempt_at
                    model.settlement_error = payment.settlement_error
                    return payment
                model = GuestSessionPaymentModel.from_domain(payment)
                if self._admission is not None and payment.equipment_type == "pc":
                    await self._admission.require_guest_sale(
                        session, payment.workstation_id, payment.session_id
                    )
                    model.transfer_hold = True
                session.add(model)
                return payment

    async def list_recoverable(
        self,
        limit: int = 100,
        now: datetime.datetime | None = None,
    ) -> list[GuestSessionPayment]:
        moment = now or datetime.datetime.now(datetime.UTC)
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(GuestSessionPaymentModel)
                .where(
                    GuestSessionPaymentModel.status == DirectPaymentStatus.PENDING.value,
                    GuestSessionPaymentModel.next_attempt_at <= moment,
                )
                .order_by(GuestSessionPaymentModel.created_at)
                .limit(max(1, min(limit, 500)))
            )
            return [model.to_domain() for model in result]
