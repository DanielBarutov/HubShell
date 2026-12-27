"""Атомарное подтверждение факта клиентской V2-сессии в PostgreSQL."""

from __future__ import annotations

import datetime
import json
import typing
import uuid

from sqlalchemy import DateTime, Integer, String, Text, any_, bindparam, select, update
from sqlalchemy.dialects.postgresql import ARRAY, UUID, insert
from sqlalchemy.orm import Mapped, mapped_column

from gameclub.v2 import offline_session_snapshot_pb2
from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.game_catalog import is_custom_game_key, is_known_game
from gameclub_backend.infrastructure.audit_postgres import AuditEventModel
from gameclub_backend.infrastructure.database import EngineProvider, open_session
from gameclub_backend.infrastructure.postgres_locks import lock_advisory_xact
from gameclub_backend.modules.clients.application.bonus import BonusMinutePayment
from gameclub_backend.modules.clients.application.ports import ClientBalanceTransactionWriter
from gameclub_backend.modules.clients.domain import BalanceOperation, BalanceOperationType
from gameclub_backend.modules.entitlements.application.ports import EntitlementTransactionWriter
from gameclub_backend.modules.eventing_v2.application.reconciliation import (
    V2ClientFactResult,
    V2ClientFactStatus,
)
from gameclub_backend.modules.eventing_v2.domain import (
    V2Event,
    V2EventType,
    V2OutgoingEventStatus,
    V2OutgoingServerEvent,
    V2SessionChain,
    V2SessionChainStatus,
)
from gameclub_backend.modules.eventing_v2.infrastructure.bonus_budget_postgres import (
    V2BonusBudgetModel,
)
from gameclub_backend.modules.eventing_v2.infrastructure.lease_postgres import V2SessionLeaseModel
from gameclub_backend.modules.eventing_v2.infrastructure.postgres import (
    V2EventInboxModel,
    V2EventingBase,
    V2ServerOutboxModel,
    V2SessionChainModel,
    lock_v2_client_session,
)
from gameclub_backend.modules.sessions.application.ports import (
    GameLaunchIntervalTransactionWriter,
    SessionTransactionReader,
    SessionTransactionWriter,
)
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    SessionStatus,
    game_launch_bounds,
)

CONSUMER_NAME = "client_session_facts"
GAME_LAUNCH_INTERVAL_FIELDS = frozenset(
    {"game_key", "started_at", "ended_at", "snapshot_id", "snapshot_version"}
)
ALLOWED_CLIENT_FACT_TYPES = frozenset(
    {
        V2EventType.LOGIN_GRANT_CONSUMED,
        V2EventType.LOGIN_GRANT_BURNED,
        V2EventType.PACKAGE_PURCHASED,
        V2EventType.PACKAGE_CONSUMED,
        V2EventType.PER_MINUTE_DEBIT,
        V2EventType.BONUS_PAYMENT_DISABLED,
        V2EventType.PACKAGE_BURNED,
        V2EventType.SESSION_STOPPED,
        V2EventType.GAME_LAUNCH_INTERVAL,
    }
)


class V2ConfirmedClientFactModel(V2EventingBase):
    """Подтверждённый immutable source fact до финансовых проекций."""

    __tablename__ = "v2_confirmed_client_facts"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    producer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer(), nullable=False)
    occurred_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    causation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    correlation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    traceparent: Mapped[str] = mapped_column(String(55), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text(), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    schema_version: Mapped[int] = mapped_column(Integer(), nullable=False)
    confirmed_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def to_domain(self) -> V2Event:
        return V2Event(
            event_id=self.event_id,
            operation_id=self.operation_id,
            event_type=V2EventType(self.event_type),
            producer_id=self.producer_id,
            client_id=self.client_id,
            session_id=self.session_id,
            device_id=self.device_id,
            sequence=self.sequence,
            occurred_at=self.occurred_at,
            causation_id=self.causation_id,
            correlation_id=self.correlation_id,
            traceparent=self.traceparent,
            payload_json=self.payload_json,
            payload_hash=self.payload_hash,
            previous_hash=self.previous_hash,
            schema_version=self.schema_version,
        )

    @classmethod
    def values_from_event(
        cls,
        event: V2Event,
        confirmed_at: datetime.datetime,
    ) -> dict[str, object]:
        return {
            "event_id": event.event_id,
            "operation_id": event.operation_id,
            "event_type": event.event_type.value,
            "producer_id": event.producer_id,
            "client_id": event.client_id,
            "session_id": event.session_id,
            "device_id": event.device_id,
            "sequence": event.sequence,
            "occurred_at": event.occurred_at,
            "causation_id": event.causation_id,
            "correlation_id": event.correlation_id,
            "traceparent": event.traceparent,
            "payload_json": event.payload_json,
            "payload_hash": event.payload_hash,
            "previous_hash": event.previous_hash,
            "schema_version": event.schema_version,
            "confirmed_at": confirmed_at,
        }


async def read_confirmed_minute_sessions(
    engine_provider: EngineProvider, client_id: uuid.UUID, operation_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    async with open_session(engine_provider) as session:
        rows = await session.execute(
            select(
                V2ConfirmedClientFactModel.operation_id, V2ConfirmedClientFactModel.session_id
            ).where(
                V2ConfirmedClientFactModel.client_id == client_id,
                V2ConfirmedClientFactModel.event_type == V2EventType.PER_MINUTE_DEBIT.value,
                V2ConfirmedClientFactModel.operation_id
                == any_(bindparam("operation_ids", operation_ids, type_=ARRAY(UUID(as_uuid=True)))),
            )
        )
        return {operation_id: session_id for operation_id, session_id in rows}


class GameKeyValidator(typing.Protocol):
    async def state(self, transaction: object, game_key: str) -> str:
        """Return 'active', 'inactive' or 'unknown' inside the reconciliation transaction."""


class PostgresV2ClientFactReconciliationRepository:
    """Сериализует один session chain и фиксирует все side effects в одном commit."""

    def __init__(
        self,
        engine_provider: EngineProvider,
        session_writer: SessionTransactionWriter | None = None,
        entitlement_writer: EntitlementTransactionWriter | None = None,
        *,
        clients: ClientBalanceTransactionWriter,
        read_session: SessionTransactionReader,
        game_launch_intervals: GameLaunchIntervalTransactionWriter | None = None,
        game_key_validator: GameKeyValidator | None = None,
    ) -> None:
        self._engine_provider = engine_provider
        self._clients = clients
        self._session_writer = session_writer
        self._entitlement_writer = entitlement_writer
        self._read_session = read_session
        self._game_launch_intervals = game_launch_intervals
        self._game_key_validator = game_key_validator

    async def _custom_game_key_state(self, session: object, game_key: str) -> str | None:
        if not is_custom_game_key(game_key):
            return None
        if self._game_key_validator is None:
            return "unknown"
        return await self._game_key_validator.state(session, game_key)

    async def accept(self, event: V2Event) -> V2ClientFactResult:
        if event.event_type not in ALLOWED_CLIENT_FACT_TYPES:
            return V2ClientFactResult(
                V2ClientFactStatus.CONFLICT,
                event.event_id,
                event.operation_id,
                "Тип V2-события не может быть фактом клиентской сессии",
            )
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                await self._lock(
                    session,
                    f"v2-client-operation:{event.producer_id}:{event.operation_id}",
                )
                await lock_v2_client_session(session, event.session_id)
                lease, acknowledges_closed_session = await self._lease_for_fact(session, event)
                if lease is None:
                    return V2ClientFactResult(
                        V2ClientFactStatus.CONFLICT,
                        event.event_id,
                        event.operation_id,
                        "Нет активного V2 lease для client/device/session",
                    )
                if not self._matches_snapshot(lease, event):
                    return V2ClientFactResult(
                        V2ClientFactStatus.CONFLICT,
                        event.event_id,
                        event.operation_id,
                        "Snapshot клиента не совпадает с active V2 lease",
                    )
                if not self._has_valid_fact_payload(event):
                    return V2ClientFactResult(
                        V2ClientFactStatus.CONFLICT,
                        event.event_id,
                        event.operation_id,
                        "Payload клиентского V2-факта не соответствует контракту",
                    )
                existing = await session.scalar(
                    select(V2EventInboxModel).where(
                        V2EventInboxModel.consumer_name == CONSUMER_NAME,
                        V2EventInboxModel.producer_id == event.producer_id,
                        V2EventInboxModel.operation_id == event.operation_id,
                    )
                )
                if existing is not None:
                    if self._matches(existing.to_domain(), event):
                        return V2ClientFactResult(
                            V2ClientFactStatus.DUPLICATE,
                            existing.event_id,
                            event.operation_id,
                            "Клиентский V2-факт уже подтверждён",
                        )
                    return V2ClientFactResult(
                        V2ClientFactStatus.CONFLICT,
                        existing.event_id,
                        event.operation_id,
                        "operation_id уже принадлежит другому факту клиента",
                    )

                chain_status, next_chain = await self._next_chain(session, event)
                if chain_status is not V2SessionChainStatus.ACCEPTED or next_chain is None:
                    return V2ClientFactResult(
                        self._to_fact_status(chain_status),
                        event.event_id,
                        event.operation_id,
                        "Нарушен порядок или hash-chain клиентской V2-сессии",
                    )

                now = datetime.datetime.now(datetime.UTC)
                custom_game_state: str | None = None
                if event.event_type is V2EventType.GAME_LAUNCH_INTERVAL:
                    payload = json.loads(event.payload_json)
                    game_key = payload["game_key"]
                    custom_game_state = await self._custom_game_key_state(session, game_key)
                    if custom_game_state == "unknown":
                        return V2ClientFactResult(
                            V2ClientFactStatus.CONFLICT,
                            event.event_id,
                            event.operation_id,
                            "Процесс игры не найден",
                        )
                    server_session = await self._read_session(session, event.session_id)
                    if server_session is None:
                        return V2ClientFactResult(
                            V2ClientFactStatus.CONFLICT,
                            event.event_id,
                            event.operation_id,
                            "Сессия для интервала игры не найдена",
                        )
                    bounds = game_launch_bounds(
                        datetime.datetime.fromisoformat(payload["started_at"]),
                        datetime.datetime.fromisoformat(payload["ended_at"]),
                        session_started_at=server_session.started_at,
                        session_ended_at=(
                            server_session.ended_at
                            if server_session.status is SessionStatus.COMPLETED
                            else None
                        ),
                        occurred_at=event.occurred_at,
                    )
                    if bounds is not None and custom_game_state != "inactive":
                        if self._game_launch_intervals is None:
                            return V2ClientFactResult(
                                V2ClientFactStatus.CONFLICT,
                                event.event_id,
                                event.operation_id,
                                "Хранилище интервалов игры недоступно",
                            )
                        await self._game_launch_intervals.save(
                            session,
                            GameLaunchInterval(
                                event_id=event.event_id,
                                operation_id=event.operation_id,
                                session_id=event.session_id,
                                client_id=event.client_id,
                                device_id=event.device_id,
                                game_key=game_key,
                                started_at=bounds[0],
                                ended_at=bounds[1],
                                occurred_at=event.occurred_at,
                                confirmed_at=now,
                            ),
                        )
                if (
                    event.event_type in (V2EventType.PACKAGE_CONSUMED, V2EventType.PACKAGE_BURNED)
                    and self._entitlement_writer is not None
                ):
                    payload = json.loads(event.payload_json)
                    purchases = await session.scalars(
                        select(V2ConfirmedClientFactModel).where(
                            V2ConfirmedClientFactModel.session_id == event.session_id,
                            V2ConfirmedClientFactModel.event_type
                            == V2EventType.PACKAGE_PURCHASED.value,
                        )
                    )
                    purchase_key = next(
                        (
                            json.loads(item.payload_json).get("purchase_idempotency_key")
                            for item in purchases
                            if json.loads(item.payload_json).get("package_id")
                            == payload["package_id"]
                        ),
                        None,
                    )
                    if not await self._entitlement_writer.apply_local_usage(
                        session,
                        event.client_id,
                        uuid.UUID(payload["package_id"]),
                        uuid.UUID(payload["tariff_id"]),
                        payload["remaining_minutes"],
                        event.occurred_at,
                        burned=event.event_type is V2EventType.PACKAGE_BURNED,
                        purchase_idempotency_key=purchase_key,
                        purchased_since=lease.issued_at,
                    ):
                        return V2ClientFactResult(
                            V2ClientFactStatus.CONFLICT,
                            event.event_id,
                            event.operation_id,
                            "Package fact does not match its settled server entitlement",
                        )
                if event.event_type is V2EventType.PER_MINUTE_DEBIT:
                    snapshot = offline_session_snapshot_pb2.OfflineSessionSnapshotPayload()
                    if lease.snapshot_payload:
                        snapshot.ParseFromString(lease.snapshot_payload)
                    payload = json.loads(event.payload_json)
                    if "bonus_grant_id" in payload:
                        accepted = await self._apply_bonus_minute(session, event, snapshot)
                    else:
                        accepted = await self._apply_per_minute_debit(
                            session, event, now, minimum_balance_cents=-snapshot.debt_limit_cents
                        )
                    if not accepted:
                        return V2ClientFactResult(
                            V2ClientFactStatus.CONFLICT,
                            event.event_id,
                            event.operation_id,
                            "Недостаточно средств на серверном балансе для поминутного списания",
                        )
                if event.event_type is V2EventType.BONUS_PAYMENT_DISABLED:
                    grant = await self._bonus_grant(session, event)
                    if grant is None:
                        return V2ClientFactResult(
                            V2ClientFactStatus.CONFLICT,
                            event.event_id,
                            event.operation_id,
                            "Бонусное разрешение неактивно",
                        )
                    await self._clients.release_bonus_reservation(
                        session,
                        event.client_id,
                        event.session_id,
                        event.operation_id,
                        event.occurred_at,
                    )
                    await session.execute(
                        update(V2BonusBudgetModel)
                        .where(
                            V2BonusBudgetModel.session_id == event.session_id,
                        )
                        .values(active=False, cancelled=True)
                    )
                # A late stop confirms the chain after the server settled the session.
                if (
                    event.event_type is V2EventType.SESSION_STOPPED
                    and not acknowledges_closed_session
                ):
                    if self._session_writer is not None:
                        closed_session = await self._session_writer.complete(
                            session,
                            event.session_id,
                            event.occurred_at,
                        )
                        if (
                            closed_session is None
                            or closed_session.client_id != event.client_id
                            or closed_session.source != "local_ledger"
                        ):
                            return V2ClientFactResult(
                                V2ClientFactStatus.CONFLICT,
                                event.event_id,
                                event.operation_id,
                                "V2 event does not match its server session",
                            )
                    await self._clients.finish_session(
                        session, event.client_id, event.session_id, event.occurred_at
                    )
                    await session.execute(
                        update(V2BonusBudgetModel)
                        .where(
                            V2BonusBudgetModel.session_id == event.session_id,
                            V2BonusBudgetModel.active.is_(True),
                        )
                        .values(active=False, cancelled=True)
                    )
                    lease.status = "revoked"
                    lease.revoked_at = now
                await session.execute(
                    insert(V2EventInboxModel).values(
                        **V2EventInboxModel.values_from_domain(CONSUMER_NAME, event)
                    )
                )
                await self._save_chain(session, next_chain)
                await session.execute(
                    insert(V2ConfirmedClientFactModel).values(
                        **V2ConfirmedClientFactModel.values_from_event(event, now)
                    )
                )
                result_event = self._result_event(event, now)
                session.add(
                    V2ServerOutboxModel(
                        **V2ServerOutboxModel.values_from_domain(
                            V2OutgoingServerEvent(
                                event=result_event,
                                topic="v2.server-events",
                                partition_key=(
                                    f"client-session:{event.client_id}:{event.session_id}"
                                ),
                                created_at=now,
                                status=V2OutgoingEventStatus.PENDING,
                            )
                        )
                    )
                )
                confirmed_domain_event = confirmed_per_minute_debit_event(event, now)
                if confirmed_domain_event is not None:
                    session.add(
                        V2ServerOutboxModel(
                            **V2ServerOutboxModel.values_from_domain(
                                V2OutgoingServerEvent(
                                    event=confirmed_domain_event,
                                    topic="v2.confirmed-domain-events",
                                    partition_key=(
                                        f"client-session:{event.client_id}:{event.session_id}"
                                    ),
                                    created_at=now,
                                    status=V2OutgoingEventStatus.PENDING,
                                )
                            )
                        )
                    )
                session.add(
                    AuditEventModel.from_domain(
                        AuditEvent(
                            id=uuid.uuid4(),
                            actor_id=None,
                            action="v2.client_fact.accepted",
                            resource_path=(
                                f"clients/{event.client_id}/sessions/{event.session_id}/"
                                f"operations/{event.operation_id}"
                            ),
                            outcome="success",
                            status_code=202,
                            request_id=str(event.operation_id),
                            created_at=now,
                        )
                    )
                )
                return V2ClientFactResult(
                    V2ClientFactStatus.ACCEPTED,
                    event.event_id,
                    event.operation_id,
                    "Клиентский V2-факт подтверждён",
                    result_event.event_id,
                )

    @staticmethod
    async def _lock(session, lock_key: str) -> None:
        await lock_advisory_xact(session, lock_key)

    @staticmethod
    async def _next_chain(
        session,
        event: V2Event,
    ) -> tuple[V2SessionChainStatus, V2SessionChain | None]:
        stored = await session.scalar(
            select(V2SessionChainModel)
            .where(V2SessionChainModel.session_id == event.session_id)
            .with_for_update()
        )
        if stored is None:
            try:
                return V2SessionChainStatus.ACCEPTED, V2SessionChain.from_first_event(event)
            except ValueError:
                return V2SessionChainStatus.GAP, None
        return stored.to_domain().accept(event)

    async def _lease_for_fact(
        self, session, event: V2Event
    ) -> tuple[V2SessionLeaseModel | None, bool]:
        lease = await session.scalar(
            select(V2SessionLeaseModel)
            .where(V2SessionLeaseModel.session_id == event.session_id)
            .with_for_update()
        )
        server_session = await self._read_session(session, event.session_id)
        now = datetime.datetime.now(datetime.UTC)
        lease_matches = (
            lease is not None
            and lease.client_id == event.client_id
            and lease.device_id == event.device_id
        )
        session_matches = (
            server_session is not None
            and server_session.source == "local_ledger"
            and server_session.client_id == event.client_id
        )
        active_session_lease = (
            lease_matches
            and session_matches
            and lease.status == "active"
            and (lease.expires_at is None or lease.expires_at >= now)
            and server_session.status is SessionStatus.ACTIVE
        )
        fact_occurred_before_stop = (
            lease_matches
            and session_matches
            and server_session.status is SessionStatus.COMPLETED
            and server_session.ended_at is not None
            and event.occurred_at <= server_session.ended_at
        )
        late_game_interval = (
            lease_matches
            and session_matches
            and server_session.status is SessionStatus.COMPLETED
            and server_session.ended_at is not None
            and event.event_type is V2EventType.GAME_LAUNCH_INTERVAL
        )
        acknowledges_closed_session = (
            lease_matches
            and session_matches
            and server_session.status is SessionStatus.COMPLETED
            and server_session.ended_at is not None
            and event.occurred_at > server_session.ended_at
            and event.event_type is V2EventType.SESSION_STOPPED
        )
        if not (
            active_session_lease
            or fact_occurred_before_stop
            or late_game_interval
            or acknowledges_closed_session
        ):
            return None, False
        return lease, acknowledges_closed_session

    @staticmethod
    def _matches_snapshot(lease: V2SessionLeaseModel, event: V2Event) -> bool:
        """Не принимать факт от старого или чужого signed snapshot."""
        try:
            payload = json.loads(event.payload_json)
            snapshot_id = uuid.UUID(str(payload.get("snapshot_id", "")))
            snapshot_version = payload.get("snapshot_version")
        except (TypeError, ValueError, json.JSONDecodeError):
            return False
        return (
            isinstance(snapshot_version, int)
            and not isinstance(snapshot_version, bool)
            and snapshot_id == lease.snapshot_id
            and snapshot_version == lease.snapshot_version
        )

    @staticmethod
    def _has_valid_fact_payload(event: V2Event) -> bool:
        """Проверить только уже утверждённую форму факта до его подтверждения."""
        if event.event_type not in (
            V2EventType.PER_MINUTE_DEBIT,
            V2EventType.BONUS_PAYMENT_DISABLED,
            V2EventType.PACKAGE_CONSUMED,
            V2EventType.PACKAGE_BURNED,
            V2EventType.GAME_LAUNCH_INTERVAL,
        ):
            return True
        try:
            payload = json.loads(event.payload_json)
        except json.JSONDecodeError:
            return False
        if not isinstance(payload, dict):
            return False
        if event.event_type is V2EventType.GAME_LAUNCH_INTERVAL:
            if set(payload) != GAME_LAUNCH_INTERVAL_FIELDS:
                return False
            started_raw = payload.get("started_at")
            ended_raw = payload.get("ended_at")
            if not (
                (
                    is_known_game(payload.get("game_key"))
                    or is_custom_game_key(payload.get("game_key"))
                )
                and isinstance(started_raw, str)
                and isinstance(ended_raw, str)
            ):
                return False
            try:
                started_at = datetime.datetime.fromisoformat(started_raw)
                ended_at = datetime.datetime.fromisoformat(ended_raw)
            except ValueError:
                return False
            return (
                started_at.tzinfo is not None
                and ended_at.tzinfo is not None
                and started_at < ended_at
            )
        if event.event_type is V2EventType.BONUS_PAYMENT_DISABLED:
            try:
                uuid.UUID(payload.get("bonus_grant_id", ""))
                return True
            except (ValueError, TypeError, AttributeError):
                return False
        if event.event_type in (V2EventType.PACKAGE_CONSUMED, V2EventType.PACKAGE_BURNED):
            try:
                uuid.UUID(payload.get("package_id", ""))
                uuid.UUID(payload.get("tariff_id", ""))
            except (TypeError, ValueError, AttributeError):
                return False
            remaining = payload.get("remaining_minutes")
            return isinstance(remaining, int) and not isinstance(remaining, bool) and remaining >= 0
        amount_cents = payload.get("amount_cents")
        tariff_id = payload.get("tariff_id")
        if any(key in payload for key in ("bonus_grant_id", "bonus_amount_cents", "price_cents")):
            try:
                uuid.UUID(payload.get("bonus_grant_id", ""))
            except (ValueError, TypeError, AttributeError):
                return False
            price, bonus = payload.get("price_cents"), payload.get("bonus_amount_cents")
            return (
                all(
                    isinstance(value, int) and not isinstance(value, bool)
                    for value in (price, bonus, amount_cents)
                )
                and price > 0
                and bonus >= 0
                and amount_cents >= 0
                and amount_cents == price - bonus
                and isinstance(tariff_id, str)
                and bool(tariff_id.strip())
            )
        return (
            isinstance(amount_cents, int)
            and not isinstance(amount_cents, bool)
            and amount_cents > 0
            and isinstance(tariff_id, str)
            and bool(tariff_id.strip())
        )

    @staticmethod
    async def _bonus_grant(session, event: V2Event) -> V2BonusBudgetModel | None:
        payload = json.loads(event.payload_json)
        grant = await session.get(
            V2BonusBudgetModel, uuid.UUID(payload["bonus_grant_id"]), with_for_update=True
        )
        if (
            grant is None
            or grant.cancelled
            or grant.client_id != event.client_id
            or grant.session_id != event.session_id
            or grant.device_id != event.device_id
            or str(grant.snapshot_id) != payload.get("snapshot_id")
            or grant.snapshot_version != payload.get("snapshot_version")
        ):
            return None
        return grant

    async def _apply_bonus_minute(self, session, event: V2Event, snapshot) -> bool:
        payload = json.loads(event.payload_json)
        grant = await self._bonus_grant(session, event)
        if grant is None or grant.spent_cents + payload["bonus_amount_cents"] > grant.budget_cents:
            return False
        tariff = next(
            (item for item in snapshot.tariffs if item.tariff_id == payload["tariff_id"]), None
        )
        if (
            tariff is None
            or tariff.per_minute_price_cents != payload["price_cents"]
            or (tariff.HasField("zone_id") and tariff.zone_id != snapshot.workstation_zone_id)
            or not (tariff.is_per_minute or tariff.per_minute_price_cents > 0)
        ):
            return False
        try:
            payment = BonusMinutePayment(
                event.client_id,
                event.session_id,
                event.operation_id,
                event.occurred_at,
                f"v2-device:{event.device_id[:117]}",
                payload["price_cents"],
                payload["amount_cents"],
                payload["bonus_amount_cents"],
                grant.payment_limit_bps,
                -snapshot.debt_limit_cents,
            )
        except ValueError:
            return False
        if not await self._clients.apply_bonus_minute(session, payment):
            return False
        grant.spent_cents += payment.bonus_cents
        return True

    async def _apply_per_minute_debit(
        self,
        session,
        event: V2Event,
        occurred_at: datetime.datetime,
        minimum_balance_cents: int = 0,
    ) -> bool:
        """Списать минуту с серверного баланса в той же транзакции, что и подтверждение факта."""
        payload = json.loads(event.payload_json)
        amount_cents = payload["amount_cents"]
        operation = BalanceOperation(
            id=uuid.uuid5(event.operation_id, "v2-per-minute-balance-operation"),
            client_id=event.client_id,
            amount_cents=-amount_cents,
            bonus_amount=0,
            reason=f"Поминутное списание за сессию {event.session_id}",
            actor_id=f"v2-device:{event.device_id[:117]}",
            idempotency_key=f"v2-per-minute-debit:{event.operation_id}",
            created_at=event.occurred_at,
            operation_type=BalanceOperationType.DEBIT,
        )
        if (
            await self._clients.apply(
                session, operation, minimum_balance_cents, accepted_at=occurred_at
            )
            is None
        ):
            return False
        await self._clients.confirm_minute(
            session,
            event.client_id,
            event.session_id,
            operation.id,
            event.operation_id,
            operation.actor_id,
            event.occurred_at,
        )
        return True

    @staticmethod
    async def _save_chain(session, chain: V2SessionChain) -> None:
        stored = await session.get(V2SessionChainModel, chain.session_id)
        if stored is None:
            session.add(V2SessionChainModel(**V2SessionChainModel.values_from_domain(chain)))
            return
        values = V2SessionChainModel.values_from_domain(chain)
        for key, value in values.items():
            setattr(stored, key, value)

    @staticmethod
    def _result_event(source: V2Event, occurred_at: datetime.datetime) -> V2Event:
        return V2Event.create(
            operation_id=source.operation_id,
            event_type=V2EventType.RECONCILIATION_COMPLETED,
            producer_id="server:reconciliation",
            client_id=source.client_id,
            session_id=source.session_id,
            device_id=source.device_id,
            sequence=1,
            occurred_at=occurred_at,
            causation_id=source.event_id,
            correlation_id=source.correlation_id,
            payload={
                "result": V2ClientFactStatus.ACCEPTED.value,
                "source_event_id": str(source.event_id),
                "source_operation_id": str(source.operation_id),
            },
        )

    @staticmethod
    def _matches(existing: V2Event, candidate: V2Event) -> bool:
        return (
            existing.event_id == candidate.event_id
            and existing.payload_hash == candidate.payload_hash
            and existing.event_type is candidate.event_type
            and existing.client_id == candidate.client_id
            and existing.session_id == candidate.session_id
            and existing.device_id == candidate.device_id
            and existing.sequence == candidate.sequence
            and existing.previous_hash == candidate.previous_hash
        )

    @staticmethod
    def _to_fact_status(status: V2SessionChainStatus) -> V2ClientFactStatus:
        if status is V2SessionChainStatus.GAP:
            return V2ClientFactStatus.GAP
        return V2ClientFactStatus.CONFLICT


def confirmed_per_minute_debit_event(
    source: V2Event,
    confirmed_at: datetime.datetime,
) -> V2Event | None:
    """Восстановить server-owned confirmed debit только из принятого source fact."""
    if source.event_type is not V2EventType.PER_MINUTE_DEBIT:
        return None
    payload = json.loads(source.payload_json)
    amount_cents = payload["amount_cents"]
    tariff_id = payload["tariff_id"].strip()
    return V2Event.create(
        event_id=uuid.uuid5(source.event_id, "confirmed-per-minute-debit"),
        operation_id=source.operation_id,
        event_type=V2EventType.PER_MINUTE_DEBIT,
        producer_id="server:reconciliation",
        client_id=source.client_id,
        session_id=source.session_id,
        device_id=source.device_id,
        sequence=1,
        occurred_at=confirmed_at,
        causation_id=source.event_id,
        correlation_id=source.correlation_id,
        traceparent=source.traceparent,
        payload={
            "amount_cents": amount_cents,
            **(
                {
                    "bonus_amount_cents": payload["bonus_amount_cents"],
                    "price_cents": payload["price_cents"],
                    "bonus_grant_id": payload["bonus_grant_id"],
                }
                if "bonus_grant_id" in payload
                else {}
            ),
            "tariff_id": tariff_id,
            "source_event_id": str(source.event_id),
            "source_event_type": source.event_type.value,
            "source_payload_hash": source.payload_hash,
        },
    )
