from __future__ import annotations

import builtins
import contextlib
import datetime
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace

from sqlalchemy import (
    JSON,
    BigInteger,
    ColumnElement,
    DateTime,
    FetchedValue,
    ForeignKey,
    String,
    delete,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.database import (
    EngineProvider,
    application_transaction,
    begin_session,
    open_session,
)
from gameclub_backend.modules.reservations.application.bot_bookings import (
    CLUB_TIME,
    Booking,
    BookingActor,
    BookingEvent,
    BookingOwner,
    BookingStatus,
    BotEventType,
    ClientBotEvent,
    GuestBookingActor,
    Position,
    StaffBotEvent,
)
from gameclub_backend.modules.reservations.application.night_requests import (
    MaxStaff,
    NightRequest,
    NightStatus,
)
from gameclub_backend.modules.reservations.application.service import UtcClock
from gameclub_backend.modules.reservations.domain import Reservation, ReservationStatus
from gameclub_backend.modules.workstations.application.ports import BookingPc


class ReservationBase(DeclarativeBase):
    pass


class ReservationModel(ReservationBase):
    __tablename__ = "reservations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workstation_ids: Mapped[list[str]] = mapped_column(JSON)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    guest_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    guest_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    start_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    tariff_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
        index=True,
    )

    def to_domain(self) -> Reservation:
        return Reservation(
            id=self.id,
            workstation_ids=tuple(uuid.UUID(value) for value in self.workstation_ids),
            client_id=self.client_id,
            guest_name=self.guest_name,
            guest_id=self.guest_id,
            start_at=self.start_at,
            end_at=self.end_at,
            status=ReservationStatus(self.status),
            notes=self.notes,
            tariff_id=self.tariff_id,
            created_by=self.created_by,
            created_at=self.created_at,
            cancelled_at=self.cancelled_at,
            idempotency_key=self.idempotency_key,
        )

    @classmethod
    def from_domain(cls, reservation: Reservation) -> ReservationModel:
        return cls(
            id=reservation.id,
            workstation_ids=[str(value) for value in reservation.workstation_ids],
            client_id=reservation.client_id,
            guest_name=reservation.guest_name,
            guest_id=reservation.guest_id,
            start_at=reservation.start_at,
            end_at=reservation.end_at,
            status=reservation.status.value,
            notes=reservation.notes,
            tariff_id=reservation.tariff_id,
            created_by=reservation.created_by,
            created_at=reservation.created_at,
            cancelled_at=reservation.cancelled_at,
            idempotency_key=reservation.idempotency_key,
        )


class BookingEventModel(ReservationBase):
    __tablename__ = "reservation_bot_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    guest_owner: Mapped[str | None] = mapped_column(String(64))
    actor_bot_id: Mapped[str] = mapped_column(String(72))
    origin_bot_id: Mapped[str | None] = mapped_column(String(72))
    event_type: Mapped[str] = mapped_column(String(32))
    key_hash: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    happened_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    workstation_ids: Mapped[list[str]] = mapped_column(JSON)
    start_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    night_request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str | None] = mapped_column(String(32))
    staff_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    staff_user_id: Mapped[int | None] = mapped_column(BigInteger)
    feed_position: Mapped[int] = mapped_column(BigInteger, server_default=FetchedValue())

    def to_domain(self) -> BookingEvent:
        assert self.reservation_id is not None
        cancelled = self.event_type == "cancelled"
        return BookingEvent(
            self.id,
            _owner(self.client_id, self.guest_owner, self.actor_bot_id),
            self.origin_bot_id,
            self.key_hash,
            self.fingerprint,
            self.request_id,
            self.happened_at,
            Booking(
                self.reservation_id,
                tuple(uuid.UUID(item) for item in self.workstation_ids),
                self.start_at.astimezone(CLUB_TIME),
                self.end_at.astimezone(CLUB_TIME),
                ReservationStatus.CANCELLED if cancelled else ReservationStatus.CONFIRMED,
                self.happened_at.astimezone(datetime.UTC) if cancelled else None,
            ),
        )


class StaffCancelReasonModel(ReservationBase):
    __tablename__ = "reservation_bot_cancel_reasons"

    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("reservation_bot_events.id", ondelete="CASCADE"),
        primary_key=True,
    )
    reason: Mapped[str] = mapped_column(String(240))


class NightRequestModel(ReservationBase):
    __tablename__ = "reservation_night_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    guest_owner: Mapped[str | None] = mapped_column(String(64))
    origin_bot_id: Mapped[str] = mapped_column(String(72))
    workstation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workstation_name: Mapped[str] = mapped_column(String)
    zone_id: Mapped[str] = mapped_column(String(64))
    start_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32))
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str | None] = mapped_column(String(32))

    def to_domain(self) -> NightRequest:
        return NightRequest(
            self.id,
            _owner(self.client_id, self.guest_owner, self.origin_bot_id),
            BookingPc(self.workstation_id, self.workstation_name, self.zone_id),
            self.start_at.astimezone(CLUB_TIME),
            self.end_at.astimezone(CLUB_TIME),
            self.created_at,
            NightStatus(self.status),
            self.reservation_id,
            self.reason_code,
        )


def _owner(client_id: uuid.UUID | None, guest_owner: str | None, bot_id: str) -> BookingOwner:
    if client_id is not None:
        return BookingActor(client_id, bot_id)
    assert guest_owner is not None  # The database requires exactly one owner.
    return GuestBookingActor(bot_id, guest_owner)


def _guest_key(actor: BookingOwner) -> str | None:
    return actor.owner_key if isinstance(actor, GuestBookingActor) else None


def _guest_origin(actor: GuestBookingActor) -> tuple[ColumnElement[bool], ...]:
    event = BookingEventModel
    return (
        event.guest_owner == actor.owner_key,
        event.origin_bot_id == actor.bot_id,
        event.event_type.in_(("created", "night_approved")),
    )


class PostgresReservationRepository:
    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    @contextlib.asynccontextmanager
    async def lock_workstation(self, workstation_id: uuid.UUID) -> AsyncIterator[None]:
        async with application_transaction(self._engine_provider) as session:
            await self._lock_workstation(session, str(workstation_id))
            yield

    @contextlib.asynccontextmanager
    async def booking_transaction(
        self, actor: BookingOwner | MaxStaff, key_hash: str
    ) -> AsyncIterator[None]:
        async with application_transaction(self._engine_provider) as session:
            if isinstance(actor, GuestBookingActor):
                await self._lock_guest_owner(session, actor)
            else:
                scope = (
                    actor.audit_id
                    if isinstance(actor, MaxStaff)
                    else f"{actor.client_id}:{actor.bot_id}"
                )
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                    {"lock_key": f"bot-booking:{scope}:{key_hash}"},
                )
            yield

    @staticmethod
    async def _lock_guest_owner(session: AsyncSession, actor: GuestBookingActor) -> None:
        # Shared by regular creation, night submission and MAX resolution regardless of key.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"bot-guest:{actor.bot_id}:{actor.owner_key}"},
        )

    async def has_unfinished_guest_booking(
        self,
        actor: GuestBookingActor,
        now: datetime.datetime,
        *,
        excluding: uuid.UUID | None = None,
    ) -> bool:
        booking = ReservationModel
        request = NightRequestModel
        unfinished_booking = (
            select(booking.id)
            .join(BookingEventModel, BookingEventModel.reservation_id == booking.id)
            .where(
                *_guest_origin(actor),
                booking.client_id.is_(None),
                booking.end_at > now,
                booking.status.in_((ReservationStatus.CONFIRMED, ReservationStatus.ACTIVE)),
            )
        )
        if excluding is not None:
            unfinished_booking = unfinished_booking.where(booking.id != excluding)
        pending_request = select(request.id).where(
            request.guest_owner == actor.owner_key,
            request.origin_bot_id == actor.bot_id,
            request.status == NightStatus.PENDING,
            request.start_at > now,
        )
        async with open_session(self._engine_provider) as session:
            return bool(
                await session.scalar(select(unfinished_booking.exists() | pending_request.exists()))
            )

    async def booking_event(self, actor: BookingOwner, key_hash: str) -> BookingEvent | None:
        async with open_session(self._engine_provider) as session:
            row = await session.scalar(
                select(BookingEventModel).where(
                    BookingEventModel.client_id == actor.client_id,
                    BookingEventModel.guest_owner == _guest_key(actor),
                    BookingEventModel.actor_bot_id == actor.bot_id,
                    BookingEventModel.key_hash == key_hash,
                )
            )
            if row is not None and row.night_request_id is not None:
                raise ApplicationError(ErrorCode.CONFLICT, "idempotency_key_conflict")
            return row.to_domain() if row is not None else None

    async def booking_origin(self, reservation_id: uuid.UUID, client_id: uuid.UUID) -> str | None:
        async with open_session(self._engine_provider) as session:
            return await session.scalar(
                select(BookingEventModel.origin_bot_id).where(
                    BookingEventModel.reservation_id == reservation_id,
                    BookingEventModel.client_id == client_id,
                    BookingEventModel.event_type.in_(("created", "night_approved")),
                )
            )

    async def record_booking_event(self, event: BookingEvent) -> None:
        async with open_session(self._engine_provider) as session, begin_session(session):
            session.add(
                BookingEventModel(
                    id=event.id,
                    reservation_id=event.booking.id,
                    client_id=event.actor.client_id,
                    guest_owner=_guest_key(event.actor),
                    actor_bot_id=event.actor.bot_id,
                    origin_bot_id=event.origin_bot_id,
                    event_type="cancelled" if event.booking.cancelled_at is not None else "created",
                    key_hash=event.key_hash,
                    fingerprint=event.fingerprint,
                    request_id=event.request_id,
                    happened_at=event.happened_at,
                    workstation_ids=[str(item) for item in event.booking.workstation_ids],
                    start_at=event.booking.start,
                    end_at=event.booking.end,
                    staff_chat_id=event.staff_chat_id,
                    staff_user_id=event.staff_user_id,
                )
            )
            if event.staff_cancel_reason is not None:
                # Insert private text only after the audit row passed its constraints.
                await session.flush()
                session.add(
                    StaffCancelReasonModel(event_id=event.id, reason=event.staff_cancel_reason)
                )

    async def staff_cancel_repeat(
        self, staff: MaxStaff, key_hash: str, fingerprint: str
    ) -> Booking | None:
        async with open_session(self._engine_provider) as session:
            row = await session.scalar(
                select(BookingEventModel).where(
                    BookingEventModel.actor_bot_id == staff.audit_id,
                    BookingEventModel.key_hash == key_hash,
                    BookingEventModel.staff_user_id.is_not(None),
                )
            )
            if row is None:
                return None
            if row.event_type != "cancelled" or row.fingerprint != fingerprint:
                raise ApplicationError(ErrorCode.CONFLICT, "idempotency_key_conflict")
            return row.to_domain().booking

    async def lock_origin_booking(
        self, reservation_id: uuid.UUID
    ) -> tuple[Reservation, BookingOwner] | None:
        origin = BookingEventModel
        booking = ReservationModel
        stmt = (
            select(booking, origin.guest_owner, origin.origin_bot_id)
            .join(
                origin,
                (origin.reservation_id == booking.id)
                & origin.client_id.is_not_distinct_from(booking.client_id),
            )
            .where(
                booking.id == reservation_id,
                origin.event_type.in_(("created", "night_approved")),
                origin.origin_bot_id.is_not(None),
            )
            .with_for_update(of=booking)
            .execution_options(populate_existing=True)
        )
        async with open_session(self._engine_provider) as session:
            row = (await session.execute(stmt)).one_or_none()
            if row is None:
                return None
            model, guest_owner, bot_id = row
            return model.to_domain(), _owner(model.client_id, guest_owner, bot_id)

    async def owned_booking_status(
        self, actor: BookingOwner, reservation_id: uuid.UUID
    ) -> BookingStatus | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(ReservationModel, reservation_id)
            if model is not None and model.client_id != actor.client_id:
                return None
            if isinstance(actor, GuestBookingActor) and model is not None:
                origin = await session.scalar(
                    select(BookingEventModel.id).where(
                        BookingEventModel.reservation_id == reservation_id, *_guest_origin(actor)
                    )
                )
                if origin is None:
                    return None
            if model is not None and model.status != ReservationStatus.CANCELLED:
                return BookingStatus(Booking.from_reservation(model.to_domain()))
            event = (
                await session.execute(
                    select(BookingEventModel, StaffCancelReasonModel.reason)
                    .join(
                        StaffCancelReasonModel,
                        StaffCancelReasonModel.event_id == BookingEventModel.id,
                    )
                    .where(
                        BookingEventModel.reservation_id == reservation_id,
                        BookingEventModel.client_id == actor.client_id,
                        BookingEventModel.guest_owner == _guest_key(actor),
                        BookingEventModel.origin_bot_id == actor.bot_id,
                        BookingEventModel.event_type == "cancelled",
                        BookingEventModel.staff_user_id.is_not(None),
                    )
                )
            ).one_or_none()
            if event is not None:
                return BookingStatus(event[0].to_domain().booking, event[1])
            return BookingStatus(Booking.from_reservation(model.to_domain())) if model else None

    async def list_bot_events(
        self, origin_bot_id: str | None, cursor: uuid.UUID | None, limit: int
    ) -> list[StaffBotEvent | ClientBotEvent]:
        event = BookingEventModel
        scope = (
            (event.origin_bot_id.is_not(None),)
            if origin_bot_id is None
            else (event.origin_bot_id == origin_bot_id, event.event_type != "night_pending")
        )
        columns = (
            event.id,
            event.event_type,
            event.happened_at,
            event.reservation_id,
            event.night_request_id,
            event.reason_code,
            event.staff_user_id.is_not(None),
        )
        if origin_bot_id is None:
            stmt = select(*columns, event.workstation_ids, event.start_at, event.end_at)
        else:
            stmt = select(*columns, StaffCancelReasonModel.reason).outerjoin(
                StaffCancelReasonModel, StaffCancelReasonModel.event_id == event.id
            )
        async with open_session(self._engine_provider) as session:
            position = 0
            if cursor is not None:
                position = await session.scalar(
                    select(event.feed_position).where(event.id == cursor, *scope)
                )
                if position is None:
                    raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "invalid_event_cursor")
            # The counter's row lock is held until commit; a visible position cannot
            # have a smaller position still waiting to commit.
            rows = await session.execute(
                stmt.where(event.feed_position > position, *scope)
                .order_by(event.feed_position)
                .limit(limit)
            )
            result: list[StaffBotEvent | ClientBotEvent] = []
            for event_id, kind, occurred, booking_id, request_id, reason_code, staff, *data in rows:
                event_type = BotEventType(
                    "staff_cancelled" if kind == "cancelled" and staff else kind
                )
                common = (event_id, event_type, occurred, booking_id, request_id, reason_code)
                if origin_bot_id is None:
                    pcs, start, end = data
                    result.append(
                        StaffBotEvent(
                            *common,
                            tuple(uuid.UUID(pc) for pc in pcs),
                            start.astimezone(CLUB_TIME),
                            end.astimezone(CLUB_TIME),
                        )
                    )
                else:
                    result.append(ClientBotEvent(*common, data[0]))
            return result

    async def night_repeat(
        self, actor: BookingOwner | MaxStaff, key_hash: str, fingerprint: str
    ) -> NightRequest | None:
        stmt = select(BookingEventModel).where(BookingEventModel.key_hash == key_hash)
        if isinstance(actor, MaxStaff):
            stmt = stmt.where(
                BookingEventModel.actor_bot_id == actor.audit_id,
                BookingEventModel.staff_user_id.is_not(None),
            )
        else:
            stmt = stmt.where(
                BookingEventModel.client_id == actor.client_id,
                BookingEventModel.guest_owner == _guest_key(actor),
                BookingEventModel.actor_bot_id == actor.bot_id,
            )
        async with open_session(self._engine_provider) as session:
            event = await session.scalar(stmt)
            if event is None:
                return None
            if event.night_request_id is None or event.fingerprint != fingerprint:
                raise ApplicationError(ErrorCode.CONFLICT, "idempotency_key_conflict")
            model = await session.get(NightRequestModel, event.night_request_id)
            assert model is not None  # The event has a foreign key to the request.
            return replace(
                model.to_domain(),
                status=NightStatus(event.event_type.removeprefix("night_")),
                reservation_id=event.reservation_id,
                reason_code=event.reason_code,
            )

    async def night_request(
        self, request_id: uuid.UUID, actor: BookingOwner | None, *, lock: bool = False
    ) -> NightRequest | None:
        request = NightRequestModel
        stmt = select(request).where(request.id == request_id)
        if isinstance(actor, BookingActor):
            stmt = stmt.where(request.client_id == actor.client_id)
        elif isinstance(actor, GuestBookingActor):
            stmt = stmt.where(
                request.guest_owner == actor.owner_key, request.origin_bot_id == actor.bot_id
            )
        if lock:
            stmt = stmt.with_for_update()
        async with open_session(self._engine_provider) as session:
            if lock and actor is None:
                # MAX takes the same owner lock as a guest before locking the request row.
                owner = (
                    await session.execute(
                        select(request.origin_bot_id, request.guest_owner).where(
                            request.id == request_id, request.guest_owner.is_not(None)
                        )
                    )
                ).one_or_none()
                if owner is not None:
                    await self._lock_guest_owner(session, GuestBookingActor(*owner))
            model = await session.scalar(stmt)
            return model.to_domain() if model is not None else None

    async def list_night_requests(
        self,
        client_id: uuid.UUID | None,
        now: datetime.datetime,
        before: Position | None,
        limit: int,
    ) -> list[NightRequest]:
        stmt = select(NightRequestModel)
        if client_id is None:
            stmt = stmt.where(
                NightRequestModel.status == NightStatus.PENDING,
                NightRequestModel.start_at > now,
            )
        else:
            stmt = stmt.where(NightRequestModel.client_id == client_id)
        if before is not None:
            stmt = stmt.where(tuple_(NightRequestModel.created_at, NightRequestModel.id) < before)
        stmt = stmt.order_by(NightRequestModel.created_at.desc(), NightRequestModel.id.desc())
        async with open_session(self._engine_provider) as session:
            return [row.to_domain() for row in await session.scalars(stmt.limit(limit))]

    async def add_night_request(self, request: NightRequest) -> bool:
        async with open_session(self._engine_provider) as session, begin_session(session):
            inserted = await session.scalar(
                insert(NightRequestModel)
                .values(
                    id=request.id,
                    client_id=request.owner.client_id,
                    guest_owner=_guest_key(request.owner),
                    origin_bot_id=request.owner.bot_id,
                    workstation_id=request.pc.id,
                    workstation_name=request.pc.name,
                    zone_id=request.pc.zone_id,
                    start_at=request.start,
                    end_at=request.end,
                    created_at=request.created_at,
                    status=NightStatus.PENDING,
                )
                .on_conflict_do_nothing(
                    index_elements=["client_id", "workstation_id", "start_at"],
                    index_where=text("status = 'pending'"),
                )
                .returning(NightRequestModel.id)
            )
            return inserted is not None

    async def save_night_result(
        self,
        request: NightRequest,
        actor: BookingActor | MaxStaff,
        key_hash: str,
        fingerprint: str,
        request_id: uuid.UUID,
        now: datetime.datetime,
    ) -> None:
        staff = actor if isinstance(actor, MaxStaff) else None
        async with open_session(self._engine_provider) as session, begin_session(session):
            if request.status is not NightStatus.PENDING:
                changed = await session.scalar(
                    update(NightRequestModel)
                    .where(
                        NightRequestModel.id == request.id,
                        NightRequestModel.status == NightStatus.PENDING,
                    )
                    .values(
                        status=request.status,
                        reservation_id=request.reservation_id,
                        reason_code=request.reason_code,
                    )
                    .returning(NightRequestModel.id)
                )
                if changed is None:
                    raise ApplicationError(ErrorCode.INTERNAL, "night_request_not_pending")
            session.add(
                BookingEventModel(
                    id=uuid.uuid4(),
                    reservation_id=request.reservation_id,
                    client_id=request.owner.client_id,
                    guest_owner=_guest_key(request.owner),
                    actor_bot_id=actor.audit_id if isinstance(actor, MaxStaff) else actor.bot_id,
                    origin_bot_id=request.owner.bot_id,
                    event_type=f"night_{request.status}",
                    key_hash=key_hash,
                    fingerprint=fingerprint,
                    request_id=request_id,
                    happened_at=now,
                    workstation_ids=[str(request.pc.id)],
                    start_at=request.start,
                    end_at=request.end,
                    night_request_id=request.id,
                    reason_code=request.reason_code,
                    staff_chat_id=staff.chat_id if staff else None,
                    staff_user_id=staff.user_id if staff else None,
                )
            )

    async def list_owned_bookings(
        self, client_id: uuid.UUID, before: Position | None, limit: int
    ) -> list[Reservation]:
        stmt = select(ReservationModel).where(ReservationModel.client_id == client_id)
        if before is not None:
            stmt = stmt.where(tuple_(ReservationModel.created_at, ReservationModel.id) < before)
        stmt = stmt.order_by(ReservationModel.created_at.desc(), ReservationModel.id.desc())
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(stmt.limit(limit))
            return [row.to_domain() for row in rows]

    async def lock_owned_booking(
        self, actor: BookingOwner, reservation_id: uuid.UUID
    ) -> Reservation | None:
        booking = ReservationModel
        stmt = select(booking).where(
            booking.id == reservation_id, booking.client_id == actor.client_id
        )
        if isinstance(actor, GuestBookingActor):
            event = BookingEventModel
            stmt = stmt.where(
                select(event.id)
                .where(event.reservation_id == booking.id, *_guest_origin(actor))
                .exists()
            )
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                stmt.with_for_update().execution_options(populate_existing=True)
            )
            return model.to_domain() if model is not None else None

    @staticmethod
    async def _lock_workstation(session: AsyncSession, workstation_id: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"reservation-resource:{workstation_id}"},
        )

    async def get(self, reservation_id: uuid.UUID) -> Reservation | None:
        async with open_session(self._engine_provider) as session:
            model = await session.get(ReservationModel, reservation_id)
            return model.to_domain() if model else None

    async def get_by_idempotency_key(self, idempotency_key: str) -> Reservation | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(ReservationModel).where(ReservationModel.idempotency_key == idempotency_key)
            )
            return model.to_domain() if model else None

    async def list(
        self,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> builtins.list[Reservation]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(ReservationModel)
                .where(
                    ReservationModel.start_at < end_at,
                    ReservationModel.end_at > start_at,
                )
                .order_by(ReservationModel.start_at)
            )
            return [model.to_domain() for model in result]

    async def list_for_client(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        limit: int,
    ) -> builtins.list[Reservation]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(ReservationModel)
                .where(
                    ReservationModel.client_id == client_id,
                    ReservationModel.status == ReservationStatus.CONFIRMED.value,
                    ReservationModel.start_at >= start_at,
                )
                .order_by(ReservationModel.start_at, ReservationModel.id)
                .limit(limit)
            )
            return [model.to_domain() for model in result]

    async def list_pending_no_show(
        self,
        cutoff_at: datetime.datetime,
    ) -> builtins.list[Reservation]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(ReservationModel)
                .where(
                    ReservationModel.status == ReservationStatus.CONFIRMED.value,
                    ReservationModel.start_at <= cutoff_at,
                )
                .order_by(ReservationModel.start_at)
            )
            return [model.to_domain() for model in result]

    async def mark_no_show_if_eligible(
        self,
        reservation_id: uuid.UUID,
        now: datetime.datetime,
        grace_period_minutes: int,
    ) -> Reservation | None:
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                model = await session.scalar(
                    select(ReservationModel)
                    .where(ReservationModel.id == reservation_id)
                    .with_for_update()
                )
                if model is None or model.status != ReservationStatus.CONFIRMED.value:
                    return None
                try:
                    updated = model.to_domain().mark_no_show(now, grace_period_minutes)
                except ValueError:
                    return None
                self._copy_values(model, updated)
                return updated

    async def complete_expired(self, now: datetime.datetime) -> int:
        async with open_session(self._engine_provider) as session, session.begin():
            completed = await session.scalars(
                update(ReservationModel)
                .where(
                    ReservationModel.end_at <= now,
                    ReservationModel.status.in_(
                        [ReservationStatus.CONFIRMED.value, ReservationStatus.ACTIVE.value]
                    ),
                )
                .values(status=ReservationStatus.COMPLETED.value)
                .returning(ReservationModel.id)
            )
            return len(completed.all())

    async def delete(self, reservation_id: uuid.UUID) -> bool:
        async with open_session(self._engine_provider) as session, session.begin():
            deleted_id = await session.scalar(
                delete(ReservationModel)
                .where(ReservationModel.id == reservation_id)
                .returning(ReservationModel.id)
            )
            return deleted_id is not None

    async def save(
        self,
        reservation: Reservation,
        *,
        expected: Reservation | None = None,
    ) -> Reservation:
        async with open_session(self._engine_provider) as session:
            async with begin_session(session):
                if (
                    expected is not None
                    and reservation.client_id is None
                    and reservation.status is ReservationStatus.CONFIRMED
                    and (expected.end_at != reservation.end_at or expected.client_id is not None)
                ):
                    # A desk edit can extend an expired booking or make it anonymous again.
                    event = BookingEventModel
                    owner = (
                        await session.execute(
                            select(event.origin_bot_id, event.guest_owner).where(
                                event.reservation_id == reservation.id,
                                event.event_type.in_(("created", "night_approved")),
                                event.guest_owner.is_not(None),
                            )
                        )
                    ).one_or_none()
                    if owner is not None:
                        guest = GuestBookingActor(*owner)
                        await self._lock_guest_owner(session, guest)
                        now = UtcClock().now()
                        if reservation.end_at > now and await self.has_unfinished_guest_booking(
                            guest, now, excluding=reservation.id
                        ):
                            raise ValueError("У гостя уже есть действующая бронь или заявка")
                model = await session.get(
                    ReservationModel, reservation.id, with_for_update=True, populate_existing=True
                )
                if model is not None:
                    if expected is not None and model.to_domain() != expected:
                        raise ValueError("Reservation changed concurrently")
                    resource_ids = sorted(
                        set(model.workstation_ids)
                        | {str(value) for value in reservation.workstation_ids}
                    )
                    for workstation_id in resource_ids:
                        await self._lock_workstation(session, workstation_id)
                    if reservation.status in {
                        ReservationStatus.CONFIRMED,
                        ReservationStatus.ACTIVE,
                    }:
                        overlapping = await session.scalars(
                            select(ReservationModel).where(
                                ReservationModel.id != reservation.id,
                                ReservationModel.start_at < reservation.end_at,
                                ReservationModel.end_at > reservation.start_at,
                                ReservationModel.status.in_(
                                    [
                                        ReservationStatus.CONFIRMED.value,
                                        ReservationStatus.ACTIVE.value,
                                    ]
                                ),
                            )
                        )
                        requested_resources = set(
                            str(value) for value in reservation.workstation_ids
                        )
                        if any(
                            requested_resources.intersection(item.workstation_ids)
                            for item in overlapping
                        ):
                            raise ValueError("Workstation is already reserved for this period")
                    self._copy_values(model, reservation)
                    return reservation

                if expected is not None:
                    raise ValueError("Reservation no longer exists")

                if reservation.idempotency_key:
                    await session.execute(
                        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                        {"lock_key": f"reservation-key:{reservation.idempotency_key}"},
                    )
                    repeated = await session.scalar(
                        select(ReservationModel).where(
                            ReservationModel.idempotency_key == reservation.idempotency_key
                        )
                    )
                    if repeated is not None:
                        return repeated.to_domain()

                resource_ids = sorted(str(value) for value in reservation.workstation_ids)
                for workstation_id in resource_ids:
                    await self._lock_workstation(session, workstation_id)

                active_statuses = [
                    ReservationStatus.CONFIRMED.value,
                    ReservationStatus.ACTIVE.value,
                ]
                overlapping = await session.scalars(
                    select(ReservationModel).where(
                        ReservationModel.start_at < reservation.end_at,
                        ReservationModel.end_at > reservation.start_at,
                        ReservationModel.status.in_(active_statuses),
                    )
                )
                requested_resources = set(resource_ids)
                if any(
                    requested_resources.intersection(item.workstation_ids) for item in overlapping
                ):
                    raise ValueError("Workstation is already reserved for this period")

                session.add(ReservationModel.from_domain(reservation))
                return reservation

    @staticmethod
    def _copy_values(model: ReservationModel, reservation: Reservation) -> None:
        values = ReservationModel.from_domain(reservation).__dict__
        for key, value in values.items():
            if not key.startswith("_"):
                setattr(model, key, value)
