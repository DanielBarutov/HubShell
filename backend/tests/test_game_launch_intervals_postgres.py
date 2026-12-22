import datetime
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.modules.clients.infrastructure.balance_transaction import (
    PostgresClientBalanceTransactionWriter,
)
from gameclub_backend.modules.clients.infrastructure.postgres import PostgresClientRepository
from gameclub_backend.modules.eventing_v2.application.reconciliation import (
    V2ClientFactReconciliationService,
    V2ClientFactStatus,
)
from gameclub_backend.modules.eventing_v2.domain import V2Event, V2EventType
from gameclub_backend.modules.eventing_v2.infrastructure.reconciliation_postgres import (
    PostgresV2ClientFactReconciliationRepository,
)
from gameclub_backend.modules.sessions.domain import Session, SessionStatus
from gameclub_backend.modules.sessions.infrastructure.postgres import (
    PostgresGameLaunchIntervalRepository,
    PostgresGameLaunchIntervalTransactionWriter,
    PostgresSessionRepository,
    PostgresSessionTransactionWriter,
    read_session_in_transaction,
)

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


@pytest.fixture
def postgres_dsn() -> str:
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run game launch interval tests")
    return dsn


def game_event(
    *,
    client_id: uuid.UUID,
    session_id: uuid.UUID,
    device_id: str,
    snapshot_id: uuid.UUID,
    sequence: int,
    occurred_at: datetime.datetime,
    previous_hash: str | None,
    payload: dict[str, object],
) -> V2Event:
    return V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.GAME_LAUNCH_INTERVAL,
        producer_id="workstation:v2-game-test",
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        sequence=sequence,
        occurred_at=occurred_at,
        payload={
            **payload,
            "snapshot_id": str(snapshot_id),
            "snapshot_version": 1,
        },
        previous_hash=previous_hash,
    )


@pytest.mark.asyncio
async def test_postgres_game_launch_reconciliation_confirms_and_deduplicates(
    postgres_dsn: str,
) -> None:
    """Проверяет подтверждение, дедупликацию, конфликты и обрезку интервалов в PostgreSQL."""
    engine = create_async_engine(postgres_dsn, pool_pre_ping=True)
    client_id = uuid.uuid4()
    session_id = uuid.uuid4()
    snapshot_id = uuid.uuid4()
    device_id = "v2-game-test-device"
    base = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=2)
    minute = datetime.timedelta(minutes=1)
    server_session = Session(
        id=session_id,
        workstation_id=uuid.uuid4(),
        client_id=client_id,
        guest_name=None,
        status=SessionStatus.ACTIVE,
        started_at=base,
        ended_at=None,
        source="local_ledger",
        created_by="v2-game-test",
        created_at=base,
    )
    first = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=1,
        occurred_at=base + 10 * minute,
        previous_hash=None,
        payload={
            "game_key": "cs2",
            "started_at": (base + 1 * minute).isoformat(),
            "ended_at": (base + 5 * minute).isoformat(),
        },
    )
    second = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=2,
        occurred_at=base + 10 * minute,
        previous_hash=first.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 4 * minute).isoformat(),
            "ended_at": (base + 8 * minute).isoformat(),
        },
    )
    extra_field = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=2,
        occurred_at=base + 10 * minute,
        previous_hash=first.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 2 * minute).isoformat(),
            "ended_at": (base + 3 * minute).isoformat(),
            "process_names": ["cs2.exe"],
        },
    )
    missing_field = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=2,
        occurred_at=base + 10 * minute,
        previous_hash=first.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 2 * minute).isoformat(),
        },
    )
    unknown_game = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=3,
        occurred_at=base + 11 * minute,
        previous_hash=second.payload_hash,
        payload={
            "game_key": "unknown-game",
            "started_at": (base + 1 * minute).isoformat(),
            "ended_at": (base + 2 * minute).isoformat(),
        },
    )
    outside_session = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=3,
        occurred_at=base + 12 * minute,
        previous_hash=second.payload_hash,
        payload={
            "game_key": "dota2",
            "started_at": (base - 10 * minute).isoformat(),
            "ended_at": (base - 5 * minute).isoformat(),
        },
    )
    reversed_interval = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=4,
        occurred_at=base + 13 * minute,
        previous_hash=outside_session.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 5 * minute).isoformat(),
            "ended_at": (base + 4 * minute).isoformat(),
        },
    )
    gap_event = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=5,
        occurred_at=base + 14 * minute,
        previous_hash=outside_session.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 1 * minute).isoformat(),
            "ended_at": (base + 2 * minute).isoformat(),
        },
    )
    invalid_timestamp = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=4,
        occurred_at=base + 13 * minute,
        previous_hash=outside_session.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": "not-a-timestamp",
            "ended_at": (base + 5 * minute).isoformat(),
        },
    )
    naive_timestamp = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=4,
        occurred_at=base + 13 * minute,
        previous_hash=outside_session.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 1 * minute).replace(tzinfo=None).isoformat(),
            "ended_at": (base + 5 * minute).isoformat(),
        },
    )
    equal_interval = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=4,
        occurred_at=base + 13 * minute,
        previous_hash=outside_session.payload_hash,
        payload={
            "game_key": "cs2",
            "started_at": (base + 5 * minute).isoformat(),
            "ended_at": (base + 5 * minute).isoformat(),
        },
    )
    after_occurred = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=4,
        occurred_at=base + 10 * minute,
        previous_hash=outside_session.payload_hash,
        payload={
            "game_key": "dota2",
            "started_at": (base + 11 * minute).isoformat(),
            "ended_at": (base + 12 * minute).isoformat(),
        },
    )
    operation_ids = [
        event.operation_id
        for event in (
            first,
            second,
            extra_field,
            missing_field,
            unknown_game,
            outside_session,
            reversed_interval,
            gap_event,
            invalid_timestamp,
            naive_timestamp,
            equal_interval,
            after_occurred,
        )
    ]
    try:
        await PostgresClientRepository(lambda: engine).save(
            Client(
                id=client_id,
                nickname=f"V2Game{client_id.hex[:10]}",
                phone=None,
                discount_category=None,
                balance_cents=0,
                balance_bonus=0,
                created_at=base,
                updated_at=base,
            )
        )
        await PostgresSessionRepository(lambda: engine).save(server_session)
        async with engine.begin() as connection:
            await connection.execute(
                text("""
                    INSERT INTO v2_session_leases (
                        session_id, client_id, device_id, snapshot_id, snapshot_version,
                        policy_version, status, issued_at, expires_at, revoked_at
                    ) VALUES (
                        :session_id, :client_id, :device_id, :snapshot_id, 1,
                        'test-policy', 'active', :issued_at, NULL, NULL
                    )
                """),
                {
                    "session_id": session_id,
                    "client_id": client_id,
                    "device_id": device_id,
                    "snapshot_id": snapshot_id,
                    "issued_at": base,
                },
            )
        service = V2ClientFactReconciliationService(
            PostgresV2ClientFactReconciliationRepository(
                lambda: engine,
                clients=PostgresClientBalanceTransactionWriter(),
                session_writer=PostgresSessionTransactionWriter(),
                read_session=read_session_in_transaction,
                game_launch_intervals=PostgresGameLaunchIntervalTransactionWriter(),
            )
        )

        accepted = await service.accept(first)
        duplicate = await service.accept(first)
        rejected_extra_field = await service.accept(extra_field)
        rejected_missing_field = await service.accept(missing_field)
        accepted_second = await service.accept(second)
        rejected_unknown = await service.accept(unknown_game)
        accepted_outside = await service.accept(outside_session)
        rejected_reversed = await service.accept(reversed_interval)
        rejected_gap = await service.accept(gap_event)
        rejected_invalid_timestamp = await service.accept(invalid_timestamp)
        rejected_naive_timestamp = await service.accept(naive_timestamp)
        rejected_equal = await service.accept(equal_interval)
        accepted_after_occurred = await service.accept(after_occurred)

        assert accepted.status is V2ClientFactStatus.ACCEPTED
        assert duplicate.status is V2ClientFactStatus.DUPLICATE
        assert rejected_extra_field.status is V2ClientFactStatus.CONFLICT
        assert rejected_missing_field.status is V2ClientFactStatus.CONFLICT
        assert accepted_second.status is V2ClientFactStatus.ACCEPTED
        assert rejected_unknown.status is V2ClientFactStatus.CONFLICT
        assert accepted_outside.status is V2ClientFactStatus.ACCEPTED
        assert rejected_reversed.status is V2ClientFactStatus.CONFLICT
        assert rejected_gap.status is V2ClientFactStatus.GAP
        assert rejected_invalid_timestamp.status is V2ClientFactStatus.CONFLICT
        assert rejected_naive_timestamp.status is V2ClientFactStatus.CONFLICT
        assert rejected_equal.status is V2ClientFactStatus.CONFLICT
        assert accepted_after_occurred.status is V2ClientFactStatus.ACCEPTED

        rows = await PostgresGameLaunchIntervalRepository(lambda: engine).list_overlapping(
            base, base + datetime.timedelta(hours=1)
        )
        assert [
            (
                row.game_key,
                row.session_id,
                row.client_id,
                row.device_id,
                row.started_at,
                row.ended_at,
                row.occurred_at,
            )
            for row in rows
        ] == [
            (
                "cs2",
                session_id,
                client_id,
                device_id,
                base + 1 * minute,
                base + 5 * minute,
                base + 10 * minute,
            ),
            (
                "cs2",
                session_id,
                client_id,
                device_id,
                base + 4 * minute,
                base + 8 * minute,
                base + 10 * minute,
            ),
        ]
        async with engine.connect() as connection:
            row_count = await connection.scalar(
                text("SELECT count(*) FROM game_launch_intervals WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            counts = (
                (
                    await connection.execute(
                        text("""
                        SELECT
                            (SELECT count(*) FROM v2_confirmed_client_facts
                             WHERE session_id = :session_id) AS confirmed,
                            (SELECT count(*) FROM v2_event_inbox
                             WHERE session_id = :session_id) AS inbox,
                            (SELECT last_sequence FROM v2_session_chains
                             WHERE session_id = :session_id) AS last_sequence
                    """),
                        {"session_id": session_id},
                    )
                )
                .mappings()
                .one()
            )
        assert row_count == 2
        assert dict(counts) == {
            "confirmed": 4,
            "inbox": 4,
            "last_sequence": 4,
        }
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM game_launch_intervals WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM audit_events WHERE request_id = ANY(:request_ids)"),
                {"request_ids": [str(value) for value in operation_ids]},
            )
            await connection.execute(
                text("DELETE FROM v2_server_outbox WHERE operation_id = ANY(:operation_ids)"),
                {"operation_ids": operation_ids},
            )
            await connection.execute(
                text("DELETE FROM v2_confirmed_client_facts WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM v2_event_inbox WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM v2_session_chains WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM v2_session_leases WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM gaming_sessions WHERE id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM clients WHERE id = :client_id"),
                {"client_id": client_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_closed_session_accepts_late_game_interval_clipped(
    postgres_dsn: str,
) -> None:
    """Проверяет поздний интервал после закрытия сессии и следующий SESSION_STOPPED."""
    engine = create_async_engine(postgres_dsn, pool_pre_ping=True)
    client_id = uuid.uuid4()
    session_id = uuid.uuid4()
    snapshot_id = uuid.uuid4()
    device_id = "v2-game-closed-device"
    base = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=2)
    minute = datetime.timedelta(minutes=1)
    ended_at = base + 5 * minute
    server_session = Session(
        id=session_id,
        workstation_id=uuid.uuid4(),
        client_id=client_id,
        guest_name=None,
        status=SessionStatus.ACTIVE,
        started_at=base,
        ended_at=None,
        source="local_ledger",
        created_by="v2-game-test",
        created_at=base,
    )
    late_interval = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=1,
        occurred_at=base + 6 * minute,
        previous_hash=None,
        payload={
            "game_key": "cs2",
            "started_at": (base + 3 * minute).isoformat(),
            "ended_at": (base + 8 * minute).isoformat(),
        },
    )
    empty_interval = game_event(
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        snapshot_id=snapshot_id,
        sequence=2,
        occurred_at=base + 7 * minute,
        previous_hash=late_interval.payload_hash,
        payload={
            "game_key": "dota2",
            "started_at": (base + 6 * minute).isoformat(),
            "ended_at": (base + 9 * minute).isoformat(),
        },
    )
    stopped = V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.SESSION_STOPPED,
        producer_id="workstation:v2-game-test",
        client_id=client_id,
        session_id=session_id,
        device_id=device_id,
        sequence=3,
        occurred_at=base + 8 * minute,
        payload={
            "reason": "client_early_exit",
            "snapshot_id": str(snapshot_id),
            "snapshot_version": 1,
        },
        previous_hash=empty_interval.payload_hash,
    )
    operation_ids = [late_interval.operation_id, empty_interval.operation_id, stopped.operation_id]
    try:
        await PostgresClientRepository(lambda: engine).save(
            Client(
                id=client_id,
                nickname=f"V2GameClosed{client_id.hex[:10]}",
                phone=None,
                discount_category=None,
                balance_cents=0,
                balance_bonus=0,
                created_at=base,
                updated_at=base,
            )
        )
        session_repository = PostgresSessionRepository(lambda: engine)
        await session_repository.save(server_session)
        await session_repository.save(server_session.stop(ended_at))
        async with engine.begin() as connection:
            await connection.execute(
                text("""
                    INSERT INTO v2_session_leases (
                        session_id, client_id, device_id, snapshot_id, snapshot_version,
                        policy_version, status, issued_at, expires_at, revoked_at
                    ) VALUES (
                        :session_id, :client_id, :device_id, :snapshot_id, 1,
                        'test-policy', 'active', :issued_at, NULL, NULL
                    )
                """),
                {
                    "session_id": session_id,
                    "client_id": client_id,
                    "device_id": device_id,
                    "snapshot_id": snapshot_id,
                    "issued_at": base,
                },
            )
        service = V2ClientFactReconciliationService(
            PostgresV2ClientFactReconciliationRepository(
                lambda: engine,
                clients=PostgresClientBalanceTransactionWriter(),
                session_writer=PostgresSessionTransactionWriter(),
                read_session=read_session_in_transaction,
                game_launch_intervals=PostgresGameLaunchIntervalTransactionWriter(),
            )
        )

        accepted_late = await service.accept(late_interval)
        accepted_empty = await service.accept(empty_interval)
        accepted_stop = await service.accept(stopped)

        assert accepted_late.status is V2ClientFactStatus.ACCEPTED
        assert accepted_empty.status is V2ClientFactStatus.ACCEPTED
        assert accepted_stop.status is V2ClientFactStatus.ACCEPTED
        rows = await PostgresGameLaunchIntervalRepository(lambda: engine).list_overlapping(
            base, base + datetime.timedelta(hours=1)
        )
        assert [(row.game_key, row.started_at, row.ended_at, row.occurred_at) for row in rows] == [
            ("cs2", base + 3 * minute, ended_at, base + 6 * minute)
        ]
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM game_launch_intervals WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM audit_events WHERE request_id = ANY(:request_ids)"),
                {"request_ids": [str(value) for value in operation_ids]},
            )
            await connection.execute(
                text("DELETE FROM v2_server_outbox WHERE operation_id = ANY(:operation_ids)"),
                {"operation_ids": operation_ids},
            )
            await connection.execute(
                text("DELETE FROM v2_confirmed_client_facts WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM v2_event_inbox WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM v2_session_chains WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM v2_session_leases WHERE session_id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM gaming_sessions WHERE id = :session_id"),
                {"session_id": session_id},
            )
            await connection.execute(
                text("DELETE FROM clients WHERE id = :client_id"),
                {"client_id": client_id},
            )
        await engine.dispose()
