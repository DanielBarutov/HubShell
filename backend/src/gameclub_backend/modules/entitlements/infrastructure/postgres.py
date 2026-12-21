import dataclasses
import datetime
import typing
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Integer,
    String,
    and_,
    literal_column,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.infrastructure.database import EngineProvider, begin_session, open_session
from gameclub_backend.infrastructure.postgres_locks import lock_advisory_xact
from gameclub_backend.modules.catalog.domain import TariffAudience
from gameclub_backend.modules.entitlements.domain import (
    OPERATOR_QUEUE_REMOVAL_PREFIX,
    Entitlement,
    EntitlementSettlementStatus,
    EntitlementStatus,
)
from gameclub_backend.modules.payment_methods.domain import PaymentPart


class PostgresEntitlementTransactionWriter:
    async def contains_removed_packages(
        self, transaction: AsyncSession, client_id: uuid.UUID, package_ids: tuple[uuid.UUID, ...]
    ) -> bool:
        return (
            await transaction.scalar(
                select(EntitlementModel.id)
                .where(
                    EntitlementModel.client_id == client_id,
                    EntitlementModel.id.in_(package_ids),
                    EntitlementModel.status == EntitlementStatus.BURNED,
                    EntitlementModel.burn_reason.startswith(
                        OPERATOR_QUEUE_REMOVAL_PREFIX, autoescape=True
                    ),
                )
                .limit(1)
            )
            is not None
        )

    async def apply_local_usage(
        self,
        transaction: AsyncSession,
        client_id: uuid.UUID,
        package_id: uuid.UUID,
        tariff_id: uuid.UUID,
        remaining_minutes: int,
        occurred_at: datetime.datetime,
        *,
        burned: bool,
        purchase_idempotency_key: str | None,
        purchased_since: datetime.datetime,
    ) -> bool:
        items = list(
            await transaction.scalars(
                select(EntitlementModel)
                .where(
                    EntitlementModel.client_id == client_id,
                    or_(
                        EntitlementModel.status.in_(
                            (EntitlementStatus.ACTIVE, EntitlementStatus.QUEUED)
                        ),
                        and_(
                            EntitlementModel.status == EntitlementStatus.BURNED,
                            EntitlementModel.ended_at >= occurred_at,
                        ),
                    ),
                )
                .order_by(EntitlementModel.queue_position)
                .with_for_update()
            )
        )
        package = next((item for item in items if item.id == package_id), None)
        if package is None and purchase_idempotency_key:
            package = next(
                (item for item in items if item.idempotency_key == purchase_idempotency_key), None
            )
        if package is None:
            # shortcut: старый UUID — только единственный пакет; убрать после обновления клиентов.
            candidates = [
                item
                for item in items
                if item.tariff_id == tariff_id
                and item.purchased_at >= purchased_since
                and item.purchased_at <= occurred_at
                and item.status in (EntitlementStatus.ACTIVE, EntitlementStatus.QUEUED)
            ]
            if len(candidates) != 1:
                return False
            package = candidates[0]
        server_burned = package.status == EntitlementStatus.BURNED
        if (
            package.tariff_id != tariff_id
            or package.settlement_status != EntitlementSettlementStatus.SETTLED
            or remaining_minutes != package.remaining_minutes - (0 if burned else 1)
        ):
            return False
        if any(
            item.id != package.id
            and item.status == EntitlementStatus.ACTIVE
            and item.remaining_minutes > 0
            for item in items
        ):
            return False
        package.remaining_minutes = 0 if burned else remaining_minutes
        # Server stop can burn the package before its earlier ordered facts arrive.
        if not server_burned:
            package.status = (
                EntitlementStatus.BURNED
                if burned
                else EntitlementStatus.EXHAUSTED
                if remaining_minutes == 0
                else EntitlementStatus.ACTIVE
            )
            if package.remaining_minutes == 0:
                package.ended_at = occurred_at
            if burned:
                package.burn_reason = "client_early_exit"
        package.activated_at = package.activated_at or occurred_at
        return True


class EntitlementBase(DeclarativeBase):
    pass


class EntitlementModel(EntitlementBase):
    __tablename__ = "client_entitlements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    tariff_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    zone_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    duration_minutes: Mapped[int] = mapped_column(Integer())
    remaining_minutes: Mapped[int] = mapped_column(Integer())
    price_cents: Mapped[int] = mapped_column(Integer())
    queue_position: Mapped[int] = mapped_column(Integer())
    status: Mapped[str] = mapped_column(String(16), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    purchased_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ended_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    burn_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    time_restricted: Mapped[bool] = mapped_column(default=False)
    sale_window_start_minute: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    sale_window_end_minute: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    usage_window_start_minute: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    usage_window_end_minute: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    window_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    audience: Mapped[str] = mapped_column(String(16), default=TariffAudience.ALL.value)
    payment_parts: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=literal_column("'[]'::jsonb")
    )
    cash_shift_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    settlement_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=EntitlementSettlementStatus.SETTLED.value
    )
    settlement_error: Mapped[str | None] = mapped_column(String(1_000), nullable=True)
    settlement_attempts: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    next_settlement_attempt_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    purchase_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    purchase_actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    bonus_rate_bps: Mapped[int] = mapped_column(default=0)
    bonus_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    bonus_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    bonus_amount_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    bonus_limit_bps: Mapped[int] = mapped_column(default=0)

    def to_domain(self) -> Entitlement:
        return Entitlement(
            purchase_reason=self.purchase_reason,
            purchase_actor_id=self.purchase_actor_id,
            bonus_rate_bps=self.bonus_rate_bps,
            bonus_session_id=self.bonus_session_id,
            bonus_requested=self.bonus_requested,
            bonus_amount_cents=self.bonus_amount_cents,
            bonus_limit_bps=self.bonus_limit_bps,
            id=self.id,
            client_id=self.client_id,
            tariff_id=self.tariff_id,
            zone_id=self.zone_id,
            duration_minutes=self.duration_minutes,
            remaining_minutes=self.remaining_minutes,
            price_cents=self.price_cents,
            queue_position=self.queue_position,
            status=EntitlementStatus(self.status),
            idempotency_key=self.idempotency_key,
            purchased_at=self.purchased_at,
            activated_at=self.activated_at,
            ended_at=self.ended_at,
            burn_reason=self.burn_reason,
            time_restricted=self.time_restricted,
            sale_window_start_minute=self.sale_window_start_minute,
            sale_window_end_minute=self.sale_window_end_minute,
            usage_window_start_minute=self.usage_window_start_minute,
            usage_window_end_minute=self.usage_window_end_minute,
            window_timezone=self.window_timezone,
            audience=TariffAudience(self.audience),
            payment_parts=tuple(PaymentPart.from_dict(part) for part in (self.payment_parts or [])),
            cash_shift_id=self.cash_shift_id,
            settlement_status=EntitlementSettlementStatus(self.settlement_status),
            settlement_error=self.settlement_error,
            settlement_attempts=self.settlement_attempts,
            next_settlement_attempt_at=self.next_settlement_attempt_at,
        )

    @classmethod
    def from_domain(cls, item: Entitlement) -> "EntitlementModel":
        return cls(
            purchase_reason=item.purchase_reason,
            purchase_actor_id=item.purchase_actor_id,
            bonus_rate_bps=item.bonus_rate_bps,
            bonus_session_id=item.bonus_session_id,
            bonus_requested=item.bonus_requested,
            bonus_amount_cents=item.bonus_amount_cents,
            bonus_limit_bps=item.bonus_limit_bps,
            id=item.id,
            client_id=item.client_id,
            tariff_id=item.tariff_id,
            zone_id=item.zone_id,
            duration_minutes=item.duration_minutes,
            remaining_minutes=item.remaining_minutes,
            price_cents=item.price_cents,
            queue_position=item.queue_position,
            status=item.status.value,
            idempotency_key=item.idempotency_key,
            purchased_at=item.purchased_at,
            activated_at=item.activated_at,
            ended_at=item.ended_at,
            burn_reason=item.burn_reason,
            time_restricted=item.time_restricted,
            sale_window_start_minute=item.sale_window_start_minute,
            sale_window_end_minute=item.sale_window_end_minute,
            usage_window_start_minute=item.usage_window_start_minute,
            usage_window_end_minute=item.usage_window_end_minute,
            window_timezone=item.window_timezone,
            audience=item.audience.value,
            payment_parts=[part.as_dict() for part in item.payment_parts],
            cash_shift_id=item.cash_shift_id,
            settlement_status=item.settlement_status.value,
            settlement_error=item.settlement_error,
            settlement_attempts=item.settlement_attempts,
            next_settlement_attempt_at=item.next_settlement_attempt_at,
        )


class PostgresEntitlementRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def get(self, entitlement_id: uuid.UUID) -> Entitlement | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(EntitlementModel, entitlement_id)
            return model.to_domain() if model else None

    async def get_by_idempotency_key(self, key: str) -> Entitlement | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(EntitlementModel).where(EntitlementModel.idempotency_key == key)
            )
            return model.to_domain() if model else None

    async def list_for_client(self, client_id: uuid.UUID) -> list[Entitlement]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(EntitlementModel)
                .where(EntitlementModel.client_id == client_id)
                .order_by(EntitlementModel.queue_position)
            )
            return [model.to_domain() for model in result]

    async def list_for_clients(
        self, client_ids: typing.Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[Entitlement]]:
        ids = tuple(client_ids)
        if not ids:
            return {}
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(EntitlementModel)
                .where(EntitlementModel.client_id.in_(ids))
                .order_by(EntitlementModel.client_id, EntitlementModel.queue_position)
            )
            grouped: dict[uuid.UUID, list[Entitlement]] = {}
            for model in result:
                grouped.setdefault(model.client_id, []).append(model.to_domain())
            return grouped

    async def read_settled_client_purchases(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[Entitlement]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(EntitlementModel).where(
                    EntitlementModel.client_id == client_id,
                    EntitlementModel.settlement_status == EntitlementSettlementStatus.SETTLED.value,
                    EntitlementModel.purchased_at >= start_at,
                    EntitlementModel.purchased_at < end_at,
                )
            )
            return [row.to_domain() for row in rows]

    async def get_active_for_client(self, client_id: uuid.UUID) -> Entitlement | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(EntitlementModel).where(
                    EntitlementModel.client_id == client_id,
                    EntitlementModel.status == EntitlementStatus.ACTIVE.value,
                )
            )
            return model.to_domain() if model else None

    async def create(self, item: Entitlement) -> Entitlement:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                await lock_advisory_xact(session, f"entitlement-client:{item.client_id}")
                existing = await session.scalar(
                    select(EntitlementModel).where(
                        EntitlementModel.idempotency_key == item.idempotency_key
                    )
                )
                if existing is not None:
                    return existing.to_domain()
                latest = await session.scalar(
                    select(EntitlementModel.queue_position)
                    .where(EntitlementModel.client_id == item.client_id)
                    .order_by(EntitlementModel.queue_position.desc())
                    .limit(1)
                )
                if latest is not None:
                    item = dataclasses.replace(item, queue_position=latest + 1)
                session.add(EntitlementModel.from_domain(item))
                return item

    async def save(self, item: Entitlement) -> Entitlement:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                model = await session.scalar(
                    select(EntitlementModel).where(EntitlementModel.id == item.id).with_for_update()
                )
                if model is None:
                    raise ValueError("Entitlement not found")
                if item.status is EntitlementStatus.ACTIVE:
                    active = await session.scalar(
                        select(EntitlementModel).where(
                            EntitlementModel.client_id == item.client_id,
                            EntitlementModel.status == EntitlementStatus.ACTIVE.value,
                            EntitlementModel.id != item.id,
                        )
                    )
                    if active is not None:
                        raise ValueError("Client already has an active package")
                for key, value in EntitlementModel.from_domain(item).__dict__.items():
                    if not key.startswith("_"):
                        setattr(model, key, value)
                return model.to_domain()

    async def next_compatible(
        self,
        client_id: uuid.UUID,
        zone_id: str | None,
        statuses: tuple[EntitlementStatus, ...] = (EntitlementStatus.QUEUED,),
        now: datetime.datetime | None = None,
    ) -> Entitlement | None:
        items = await self.list_for_client(client_id)
        moment = now or datetime.datetime.now(datetime.UTC)
        return next(
            (
                item
                for item in items
                if item.status in statuses
                and item.settlement_status is EntitlementSettlementStatus.SETTLED
                and item.is_compatible(zone_id)
                and item.is_available_at(moment)
            ),
            None,
        )

    async def activate_for_client(
        self,
        entitlement_id: uuid.UUID,
        client_id: uuid.UUID,
        now: datetime.datetime,
        zone_id: str | None = None,
    ) -> Entitlement:
        try:
            async with open_session(self._engine_provider) as session:
                async with begin_session(session):
                    model = await session.scalar(
                        select(EntitlementModel)
                        .where(
                            EntitlementModel.id == entitlement_id,
                            EntitlementModel.client_id == client_id,
                        )
                        .with_for_update()
                    )
                    if model is None:
                        raise ValueError("Entitlement not found")
                    item = model.to_domain()
                    if item.settlement_status is not EntitlementSettlementStatus.SETTLED:
                        raise ValueError("Entitlement settlement is not complete")
                    if zone_id is not None and not item.is_compatible(zone_id):
                        raise ValueError("Package is incompatible with this workstation zone")
                    if not item.is_available_at(now):
                        raise ValueError("Package is outside its time window")
                    active = await session.scalar(
                        select(EntitlementModel).where(
                            EntitlementModel.client_id == client_id,
                            EntitlementModel.status == EntitlementStatus.ACTIVE.value,
                            EntitlementModel.id != entitlement_id,
                        )
                    )
                    if active is not None:
                        raise ValueError("Client already has an active package")
                    updated = item.activate(now)
                    model.status = updated.status.value
                    model.activated_at = updated.activated_at
                    return updated
        except IntegrityError as error:
            raise ValueError("Client already has an active package") from error

    async def consume_for_client(
        self,
        entitlement_id: uuid.UUID,
        client_id: uuid.UUID,
        minutes: int,
        now: datetime.datetime,
    ) -> tuple[Entitlement, int]:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                model = await session.scalar(
                    select(EntitlementModel)
                    .where(
                        EntitlementModel.id == entitlement_id,
                        EntitlementModel.client_id == client_id,
                    )
                    .with_for_update()
                )
                if model is None:
                    raise ValueError("Entitlement not found")
                item = model.to_domain()
                if item.settlement_status is not EntitlementSettlementStatus.SETTLED:
                    raise ValueError("Entitlement settlement is not complete")
                if not item.is_available_at(now):
                    raise ValueError("Package is outside its time window")
                updated = item.consume(minutes, now)
                model.remaining_minutes = updated.remaining_minutes
                model.status = updated.status.value
                model.ended_at = updated.ended_at
                return updated, item.remaining_minutes - updated.remaining_minutes

    async def list_recoverable_settlements(
        self,
        limit: int = 100,
        now: datetime.datetime | None = None,
    ) -> list[Entitlement]:
        moment = now or datetime.datetime.now(datetime.UTC)
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(EntitlementModel)
                .where(
                    EntitlementModel.settlement_status == EntitlementSettlementStatus.PENDING.value,
                    EntitlementModel.next_settlement_attempt_at <= moment,
                )
                .order_by(EntitlementModel.next_settlement_attempt_at)
                .limit(max(1, min(limit, 500)))
            )
            return [model.to_domain() for model in result]

    async def burn_for_client(
        self,
        entitlement_id: uuid.UUID,
        client_id: uuid.UUID,
        reason: str,
        now: datetime.datetime,
        *,
        queued_only: bool = False,
    ) -> Entitlement:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                model = await session.scalar(
                    select(EntitlementModel)
                    .where(
                        EntitlementModel.id == entitlement_id,
                        EntitlementModel.client_id == client_id,
                    )
                    .with_for_update()
                )
                if model is None:
                    raise ValueError("Entitlement not found")
                item = model.to_domain()
                updated = (
                    item.remove_from_queue(reason, now) if queued_only else item.burn(reason, now)
                )
                model.status = updated.status.value
                model.ended_at = updated.ended_at
                model.burn_reason = updated.burn_reason
                return updated
