from __future__ import annotations

import builtins
import contextlib
import datetime
import typing
import uuid

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.infrastructure.database import (
    EngineProvider,
    application_transaction,
    begin_session,
    open_session,
)
from gameclub_backend.infrastructure.postgres_locks import lock_advisory_xact
from gameclub_backend.modules.sessions.application.ports import (
    ClientReleaseAdmission,
    CompletedVisit,
    VisitPosition,
)
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.application.v2_transfer import (
    V2TransferCheckpoint,
    V2TransferReservation,
    V2TransferStatus,
)
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    Session,
    SessionStatus,
)


class SessionBase(DeclarativeBase):
    pass


# All session creators/transfers share this lock with the deployment barrier.
_ADMISSION_LOCK = 5099317750


class SessionAdmissionBlockModel(SessionBase):
    __tablename__ = "session_admission_blocks"

    workstation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    deployment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)


class V2TransferReservationModel(SessionBase):
    __tablename__ = "v2_transfer_reservations"

    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    source_workstation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    target_workstation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))

    quote_token: Mapped[str | None] = mapped_column(String(64))
    target_ready: Mapped[bool] = mapped_column(Boolean(), default=False)
    source_sequence: Mapped[int | None] = mapped_column(Integer())
    source_payload_hash: Mapped[str | None] = mapped_column(String(64))

    def to_domain(self) -> V2TransferReservation:
        return V2TransferReservation(
            self.operation_id,
            self.session_id,
            self.source_workstation_id,
            self.target_workstation_id,
            V2TransferStatus(self.status),
            self.expires_at,
            self.target_ready,
            V2TransferCheckpoint(self.source_sequence, self.source_payload_hash)
            if self.source_sequence is not None
            else None,
            self.quote_token,
        )


async def lock_session_admission(transaction: AsyncSession) -> None:
    await lock_advisory_xact(transaction, _ADMISSION_LOCK, shared=True)


async def require_session_admission(
    transaction: AsyncSession,
    workstation_id: uuid.UUID,
    *,
    transfer_id: uuid.UUID | None = None,
) -> None:
    if await transaction.get(SessionAdmissionBlockModel, workstation_id) is not None:
        raise ApplicationError(ErrorCode.CONFLICT, "Client update blocks new sessions")
    reserved = await transaction.scalar(
        select(V2TransferReservationModel.operation_id).where(
            V2TransferReservationModel.target_workstation_id == workstation_id,
            V2TransferReservationModel.status == V2TransferStatus.PREPARING,
            V2TransferReservationModel.expires_at > func.clock_timestamp(),
        )
    )
    if reserved is not None and reserved != transfer_id:
        raise ApplicationError(ErrorCode.CONFLICT, "A pending transfer reserves this workstation")


class SessionModel(SessionBase):
    __tablename__ = "gaming_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workstation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    guest_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    guest_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True)
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    source: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
        index=True,
    )
    tariff_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    tariff_quantity: Mapped[int] = mapped_column(Integer(), default=1)
    guest_payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    login_grant_minutes: Mapped[int] = mapped_column(Integer(), default=0)
    entitlement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    expires_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    applied_payment_ids: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )

    def to_domain(self) -> Session:
        return Session(
            id=self.id,
            workstation_id=self.workstation_id,
            client_id=self.client_id,
            guest_name=self.guest_name,
            guest_id=self.guest_id,
            status=SessionStatus(self.status),
            started_at=self.started_at,
            ended_at=self.ended_at,
            source=self.source,
            created_by=self.created_by,
            created_at=self.created_at,
            reservation_id=self.reservation_id,
            idempotency_key=self.idempotency_key,
            tariff_id=self.tariff_id,
            tariff_quantity=self.tariff_quantity,
            guest_payment_id=self.guest_payment_id,
            login_grant_minutes=self.login_grant_minutes,
            entitlement_id=self.entitlement_id,
            expires_at=self.expires_at,
            applied_payment_ids=tuple(self.applied_payment_ids or []),
        )

    @classmethod
    def from_domain(cls, session: Session) -> SessionModel:
        return cls(
            id=session.id,
            workstation_id=session.workstation_id,
            client_id=session.client_id,
            guest_name=session.guest_name,
            guest_id=session.guest_id,
            status=session.status.value,
            started_at=session.started_at,
            ended_at=session.ended_at,
            source=session.source,
            created_by=session.created_by,
            created_at=session.created_at,
            reservation_id=session.reservation_id,
            idempotency_key=session.idempotency_key,
            tariff_id=session.tariff_id,
            tariff_quantity=session.tariff_quantity,
            guest_payment_id=session.guest_payment_id,
            login_grant_minutes=session.login_grant_minutes,
            entitlement_id=session.entitlement_id,
            expires_at=session.expires_at,
            applied_payment_ids=list(session.applied_payment_ids),
        )


class GameLaunchIntervalModel(SessionBase):
    __tablename__ = "game_launch_intervals"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    game_key: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    ended_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurred_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def to_domain(self) -> GameLaunchInterval:
        return GameLaunchInterval(
            event_id=self.event_id,
            operation_id=self.operation_id,
            session_id=self.session_id,
            client_id=self.client_id,
            device_id=self.device_id,
            game_key=self.game_key,
            started_at=self.started_at,
            ended_at=self.ended_at,
            occurred_at=self.occurred_at,
            confirmed_at=self.confirmed_at,
        )

    @classmethod
    def from_domain(cls, interval: GameLaunchInterval) -> GameLaunchIntervalModel:
        return cls(
            event_id=interval.event_id,
            operation_id=interval.operation_id,
            session_id=interval.session_id,
            client_id=interval.client_id,
            device_id=interval.device_id,
            game_key=interval.game_key,
            started_at=interval.started_at,
            ended_at=interval.ended_at,
            occurred_at=interval.occurred_at,
            confirmed_at=interval.confirmed_at,
        )


async def read_session_in_transaction(
    transaction: AsyncSession, session_id: uuid.UUID, *, for_update: bool = False
) -> Session | None:
    model = await transaction.get(SessionModel, session_id, with_for_update=for_update)
    return model.to_domain() if model is not None else None


class PostgresSessionRepository:
    def __init__(
        self,
        engine_provider: EngineProvider,
        release_admission: ClientReleaseAdmission | None = None,
    ) -> None:
        self._engine_provider = engine_provider
        self._release_admission = release_admission

    async def get(self, session_id: uuid.UUID) -> Session | None:
        async with open_session(self._engine_provider) as session:
            return await read_session_in_transaction(session, session_id)

    async def get_active_for_workstation(self, workstation_id: uuid.UUID) -> Session | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(SessionModel)
                .where(
                    SessionModel.workstation_id == workstation_id,
                    SessionModel.status == SessionStatus.ACTIVE.value,
                )
                .order_by(SessionModel.started_at.desc())
                .limit(1)
                .execution_options(gameclub_query_name="sessions.active_for_workstation")
            )
            return model.to_domain() if model else None

    async def get_active_for_client(self, client_id: uuid.UUID) -> Session | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(SessionModel)
                .where(
                    SessionModel.client_id == client_id,
                    SessionModel.status == SessionStatus.ACTIVE.value,
                )
                .order_by(SessionModel.started_at.desc())
                .limit(1)
                .execution_options(gameclub_query_name="sessions.active_for_client")
            )
            return model.to_domain() if model else None

    async def get_by_idempotency_key(self, idempotency_key: str) -> Session | None:
        async with open_session(self._engine_provider) as session:
            model = await session.scalar(
                select(SessionModel).where(SessionModel.idempotency_key == idempotency_key)
            )
            return model.to_domain() if model else None

    async def list(
        self,
        workstation_id: uuid.UUID | None = None,
        active_only: bool = False,
    ) -> builtins.list[Session]:
        async with open_session(self._engine_provider) as session:
            filters = []
            if workstation_id is not None:
                filters.append(SessionModel.workstation_id == workstation_id)
            if active_only:
                filters.append(SessionModel.status == SessionStatus.ACTIVE.value)
            result = await session.scalars(
                select(SessionModel).where(*filters).order_by(SessionModel.started_at.desc())
            )
            return [model.to_domain() for model in result]

    async def list_for_client(
        self,
        client_id: uuid.UUID,
        limit: int,
    ) -> builtins.list[Session]:
        async with open_session(self._engine_provider) as session:
            result = await session.scalars(
                select(SessionModel)
                .where(SessionModel.client_id == client_id)
                .order_by(SessionModel.started_at.desc())
                .limit(max(1, min(limit, 100)))
            )
            return [model.to_domain() for model in result]

    async def read_client_session_history(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> builtins.list[Session]:
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(
                select(SessionModel).where(
                    SessionModel.client_id == client_id,
                    SessionModel.status.in_(
                        [SessionStatus.ACTIVE.value, SessionStatus.COMPLETED.value]
                    ),
                    SessionModel.started_at < end_at,
                    SessionModel.ended_at.is_(None) | (SessionModel.ended_at >= start_at),
                )
            )
            return [row.to_domain() for row in rows]

    async def list_completed_visits(
        self, client_id: uuid.UUID, before: VisitPosition | None, limit: int
    ) -> builtins.list[CompletedVisit]:
        query = select(SessionModel.id, SessionModel.started_at, SessionModel.ended_at).where(
            SessionModel.client_id == client_id,
            SessionModel.status == SessionStatus.COMPLETED.value,
            SessionModel.ended_at.is_not(None),
        )
        if before is not None:
            query = query.where(tuple_(SessionModel.started_at, SessionModel.id) < before)
        async with open_session(self._engine_provider) as session:
            result = await session.execute(
                query.order_by(SessionModel.started_at.desc(), SessionModel.id.desc()).limit(limit)
            )
            return [CompletedVisit(visit_id, start, end) for visit_id, start, end in result]

    async def save(self, session: Session) -> Session:
        async with open_session(self._engine_provider) as db_session:
            async with begin_session(db_session):
                return await PostgresSessionTransactionWriter(self._release_admission).save(
                    db_session, session
                )


class PostgresGameLaunchIntervalTransactionWriter:
    """Пишет подтверждённый интервал игры в транзакции вызывающего кода."""

    async def save(self, transaction: AsyncSession, interval: GameLaunchInterval) -> None:
        transaction.add(GameLaunchIntervalModel.from_domain(interval))


class PostgresGameLaunchIntervalRepository:
    """Читает подтверждённые интервалы игр для отчётов без доступа к чужим моделям."""

    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    async def list_overlapping(
        self,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        client_id: uuid.UUID | None = None,
        completed_only: bool = False,
    ) -> builtins.list[GameLaunchInterval]:
        query = select(GameLaunchIntervalModel).where(
            GameLaunchIntervalModel.started_at < end_at,
            GameLaunchIntervalModel.ended_at > start_at,
        )
        if completed_only:
            query = query.join(
                SessionModel, SessionModel.id == GameLaunchIntervalModel.session_id
            ).where(SessionModel.status == SessionStatus.COMPLETED.value)
        if client_id is not None:
            query = query.where(GameLaunchIntervalModel.client_id == client_id)
        async with open_session(self._engine_provider) as session:
            rows = await session.scalars(query.order_by(GameLaunchIntervalModel.started_at))
            return [row.to_domain() for row in rows]


class PostgresSessionTransactionWriter:
    """Public transaction writer; it hides gaming_sessions storage from V2."""

    def __init__(self, release_admission: ClientReleaseAdmission | None = None) -> None:
        self._release_admission = release_admission

    async def require_guest_sale(
        self, transaction: AsyncSession, workstation_id: uuid.UUID, session_id: uuid.UUID | None
    ) -> None:
        await lock_session_admission(transaction)
        await require_session_admission(transaction, workstation_id)
        await lock_advisory_xact(transaction, f"gaming-session-workstation:{workstation_id}")
        active = await transaction.scalar(
            select(SessionModel).where(
                SessionModel.workstation_id == workstation_id,
                SessionModel.status == SessionStatus.ACTIVE.value,
            )
        )
        if session_id is None:
            if active is not None:
                raise ApplicationError(ErrorCode.CONFLICT, "Guest sale requires a free workstation")
            return
        if (
            active is None
            or active.id != session_id
            or active.source != SessionService.GUEST_LOCAL_LEDGER_SOURCE
        ):
            raise ApplicationError(
                ErrorCode.CONFLICT, "Active guest session does not match payment"
            )
        if (
            await transaction.scalar(
                select(V2TransferReservationModel.operation_id).where(
                    V2TransferReservationModel.session_id == session_id,
                    V2TransferReservationModel.status == V2TransferStatus.PREPARING,
                    V2TransferReservationModel.expires_at > func.clock_timestamp(),
                )
            )
            is not None
        ):
            raise ApplicationError(ErrorCode.CONFLICT, "Guest session is preparing a transfer")

    async def require_access(
        self,
        transaction: AsyncSession,
        session_id: uuid.UUID,
        workstation_id: uuid.UUID | None = None,
    ) -> None:
        await lock_session_admission(transaction)
        model = await transaction.get(SessionModel, session_id)
        if (
            model is not None
            and workstation_id is not None
            and model.workstation_id != workstation_id
        ):
            raise ApplicationError(ErrorCode.CONFLICT, "Session access target changed")
        target = model.workstation_id if model is not None else workstation_id
        if target is not None:
            await require_session_admission(transaction, target)
            if self._release_admission is not None and (
                model is None or model.status != SessionStatus.ACTIVE.value
            ):
                await self._release_admission.require_release(target)
        elif (
            await transaction.scalar(select(SessionAdmissionBlockModel.workstation_id).limit(1))
            is not None
        ):
            raise ApplicationError(ErrorCode.CONFLICT, "Client update blocks new access grants")

    async def save(self, transaction: AsyncSession, session: Session) -> Session:
        await lock_session_admission(transaction)
        await lock_advisory_xact(
            transaction, f"gaming-session-workstation:{session.workstation_id}"
        )
        model = await transaction.get(SessionModel, session.id)
        if session.status is SessionStatus.ACTIVE and (
            model is None
            or model.status != SessionStatus.ACTIVE.value
            or model.workstation_id != session.workstation_id
        ):
            await require_session_admission(transaction, session.workstation_id)
            if self._release_admission is not None:
                await self._release_admission.require_release(session.workstation_id)
        if model is None and session.idempotency_key:
            await lock_advisory_xact(transaction, f"gaming-session-key:{session.idempotency_key}")
            repeated = await transaction.scalar(
                select(SessionModel).where(SessionModel.idempotency_key == session.idempotency_key)
            )
            if repeated is not None:
                if repeated.workstation_id != session.workstation_id:
                    raise ValueError("Idempotency key belongs to another workstation")
                return repeated.to_domain()
        if model is None:
            if session.status is SessionStatus.ACTIVE:
                if session.client_id is not None:
                    await lock_advisory_xact(
                        transaction, f"gaming-session-client:{session.client_id}"
                    )
                active = await transaction.scalar(
                    select(SessionModel)
                    .where(
                        SessionModel.workstation_id == session.workstation_id,
                        SessionModel.status == SessionStatus.ACTIVE.value,
                    )
                    .with_for_update()
                )
                if active is not None:
                    raise ValueError("Workstation already has an active session")
                if session.client_id is not None:
                    active_client = await transaction.scalar(
                        select(SessionModel)
                        .where(
                            SessionModel.client_id == session.client_id,
                            SessionModel.status == SessionStatus.ACTIVE.value,
                        )
                        .with_for_update()
                    )
                    if active_client is not None:
                        raise ValueError("Client already has an active session")
            transaction.add(SessionModel.from_domain(session))
            return session

        if (
            model.source in SessionService.LOCAL_SOURCES
            and model.workstation_id != session.workstation_id
        ):
            raise ApplicationError(ErrorCode.CONFLICT, "Session workstation changed")
        self._copy_values(model, session)
        return session

    async def complete(
        self,
        transaction: AsyncSession,
        session_id: uuid.UUID,
        ended_at: datetime.datetime,
    ) -> Session | None:
        model = await transaction.get(SessionModel, session_id, with_for_update=True)
        if model is None:
            return None
        for lock_key in (
            f"gaming-session-workstation:{model.workstation_id}",
            *([f"gaming-session-client:{model.client_id}"] if model.client_id else []),
        ):
            await lock_advisory_xact(transaction, lock_key)
        if model.status == SessionStatus.ACTIVE.value:
            if ended_at.tzinfo is None:
                raise ValueError("Session end time must include timezone")
            model.status = SessionStatus.COMPLETED.value
            model.ended_at = ended_at
        return model.to_domain()

    @staticmethod
    def _copy_values(model: SessionModel, session: Session) -> None:
        values = SessionModel.from_domain(session).__dict__
        for key, value in values.items():
            if not key.startswith("_"):
                setattr(model, key, value)


class PostgresSessionAdmission:
    """Public Sessions port for atomic deployment admission barriers."""

    def __init__(self, engine_provider: EngineProvider) -> None:
        self._engine_provider = engine_provider

    @contextlib.asynccontextmanager
    async def policy_change(self) -> typing.AsyncIterator[None]:
        async with application_transaction(self._engine_provider) as transaction:
            await lock_advisory_xact(transaction, _ADMISSION_LOCK)
            yield

    async def block(self, deployment_id: uuid.UUID, workstation_ids: tuple[uuid.UUID, ...]) -> None:
        if not workstation_ids or len(set(workstation_ids)) != len(workstation_ids):
            raise ValueError("Deployment must contain unique workstations")
        async with open_session(self._engine_provider) as transaction:
            async with begin_session(transaction):
                await lock_advisory_xact(transaction, _ADMISSION_LOCK)
                existing = list(await transaction.scalars(select(SessionAdmissionBlockModel)))
                own = {row.workstation_id for row in existing if row.deployment_id == deployment_id}
                if own and own != set(workstation_ids):
                    raise ApplicationError(
                        ErrorCode.CONFLICT, "Deployment workstation list changed"
                    )
                if any(
                    row.deployment_id != deployment_id and row.workstation_id in workstation_ids
                    for row in existing
                ):
                    raise ApplicationError(ErrorCode.CONFLICT, "Another deployment blocks sessions")
                active = await transaction.scalar(
                    select(SessionModel.id)
                    .where(
                        SessionModel.workstation_id.in_(workstation_ids),
                        SessionModel.status == SessionStatus.ACTIVE.value,
                    )
                    .limit(1)
                )
                if active is not None:
                    raise ApplicationError(
                        ErrorCode.CONFLICT, "An active session blocks deployment"
                    )
                for workstation_id in workstation_ids:
                    if workstation_id not in own:
                        transaction.add(
                            SessionAdmissionBlockModel(
                                workstation_id=workstation_id, deployment_id=deployment_id
                            )
                        )

    async def unblock(self, deployment_id: uuid.UUID) -> None:
        async with open_session(self._engine_provider) as transaction:
            async with begin_session(transaction):
                await lock_advisory_xact(transaction, _ADMISSION_LOCK)
                await transaction.execute(
                    delete(SessionAdmissionBlockModel).where(
                        SessionAdmissionBlockModel.deployment_id == deployment_id
                    )
                )
