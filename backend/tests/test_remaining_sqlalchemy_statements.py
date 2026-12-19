"""Проверка SQLAlchemy Core-запросов, заменяющих runtime raw SQL."""

from __future__ import annotations

import contextlib
import datetime
import re
import uuid
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.schema import CreateTable

from gameclub_backend.infrastructure import resources
from gameclub_backend.modules.client_updates.infrastructure import (
    postgres as client_updates_postgres,
)
from gameclub_backend.modules.clients.application.bonus_reporting import BonusReport
from gameclub_backend.modules.clients.infrastructure.postgres import (
    BalanceOperationModel,
    PostgresClientRepository,
)
from gameclub_backend.modules.eventing_v2.domain import (
    V2Event,
    V2EventType,
    V2InboxStatus,
)
from gameclub_backend.modules.eventing_v2.infrastructure import (
    confirmed_analytics_postgres,
)
from gameclub_backend.modules.eventing_v2.infrastructure import (
    postgres as eventing_postgres,
)
from gameclub_backend.modules.sessions.domain import TransferStatus
from gameclub_backend.modules.sessions.infrastructure import transfers_postgres


@contextlib.asynccontextmanager
async def _yield(value: object):
    yield value


def _compile(statement: object) -> tuple[str, dict[str, object], dict[str, object]]:
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = " ".join(str(compiled).split())
    return sql, dict(compiled.params), dict(statement.get_execution_options())


def _patch_open_session(monkeypatch, module: object, transaction: object) -> None:
    @contextlib.asynccontextmanager
    async def open_session(_provider: object):
        yield transaction

    monkeypatch.setattr(module, "open_session", open_session)


class _FakeEngine:
    def __init__(self, connection: object) -> None:
        self._connection = connection

    def connect(self):
        return _yield(self._connection)


class _RecordingConnection:
    def __init__(self) -> None:
        self.statements: list[object] = []

    async def execute(self, statement: object, *args: object, **kwargs: object) -> None:
        self.statements.append(statement)


async def test_health_check_uses_core_select_and_static_query_name() -> None:
    """Проверяет SELECT 1 через Core и статическое имя health.postgres."""
    connection = _RecordingConnection()
    check = resources.PostgresHealthCheck(_FakeEngine(connection))

    assert await check.check() is True
    sql, params, options = _compile(connection.statements[0])
    assert sql == "SELECT %(param_1)s AS anon_1"
    assert params == {"param_1": 1}
    assert options["gameclub_query_name"] == "health.postgres"


def test_balance_operation_payment_parts_ddl_keeps_jsonb_default() -> None:
    """Проверяет DDL-значение payment_parts по умолчанию как JSONB-массив."""
    ddl = str(CreateTable(BalanceOperationModel.__table__).compile(dialect=postgresql.dialect()))
    assert "payment_parts JSONB DEFAULT '[]'::jsonb NOT NULL" in ddl


class _EmptyStream:
    def __aiter__(self) -> _EmptyStream:
        return self

    async def __anext__(self) -> object:
        raise StopAsyncIteration


class _SingleRowResult:
    def one(self) -> tuple[int, int]:
        return 0, 0


class _BonusReportConnection:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []
        self._scalar_calls = 0

    async def execution_options(self, **options: object) -> _BonusReportConnection:
        self.events.append(("options", options))
        return self

    def begin(self):
        return self._begin()

    @contextlib.asynccontextmanager
    async def _begin(self):
        self.events.append(("begin", None))
        yield self

    async def scalar(self, statement: object, *args: object, **kwargs: object) -> object:
        self._scalar_calls += 1
        if self._scalar_calls == 1:
            return datetime.datetime(2026, 10, 17, tzinfo=datetime.UTC)
        return 0

    async def stream(self, statement: object, *args: object, **kwargs: object) -> _EmptyStream:
        return _EmptyStream()

    async def execute(self, statement: object, *args: object, **kwargs: object):
        self.events.append(("execute", statement))
        return _SingleRowResult()

    async def exec_driver_sql(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("exec_driver_sql must not be used for read-only transaction")


async def test_bonus_report_uses_readonly_execution_option_before_begin() -> None:
    """Проверяет REPEATABLE READ и read-only transaction без raw SET TRANSACTION."""
    connection = _BonusReportConnection()
    repository = PostgresClientRepository(lambda: _FakeEngine(connection))
    start = datetime.datetime(2026, 10, 17, tzinfo=datetime.UTC)

    report = await repository.read_bonus_report(start, start + datetime.timedelta(minutes=1))

    assert isinstance(report, BonusReport)
    assert connection.events[:2] == [
        (
            "options",
            {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True},
        ),
        ("begin", None),
    ]


class _TransferSession:
    def __init__(self, scalars: list[object]) -> None:
        self._scalars = iter(scalars)
        self.statements: list[object] = []

    def begin(self):
        return _yield(self)

    async def execute(self, statement: object, *args: object, **kwargs: object) -> None:
        self.statements.append(statement)

    async def scalar(self, statement: object, *args: object, **kwargs: object) -> object:
        return next(self._scalars)


async def test_transfer_commit_locks_workstation_rows_with_for_update(monkeypatch) -> None:
    """Проверяет FOR UPDATE-блокировку строк workstations при подтверждении переноса."""
    source_id = uuid.UUID(int=2)
    target_id = uuid.UUID(int=1)
    offer = SimpleNamespace(
        id=uuid.uuid4(),
        target_workstation_id=target_id,
        source_workstation_id=source_id,
        confirm_idempotency_key="confirm-key",
        status=TransferStatus.CONFIRMED,
        confirmed_at=datetime.datetime(2026, 10, 17, tzinfo=datetime.UTC),
    )
    session = SimpleNamespace(id=uuid.uuid4(), workstation_id=source_id)
    current_offer = SimpleNamespace(
        status=TransferStatus.PENDING.value,
        confirm_idempotency_key=None,
        confirmed_at=None,
        to_domain=lambda: offer,
    )
    current_session = SimpleNamespace(
        status="active",
        workstation_id=source_id,
        to_domain=lambda: session,
    )
    db = _TransferSession([current_offer, current_session, None])
    _patch_open_session(monkeypatch, transfers_postgres, db)

    async def noop(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(transfers_postgres, "lock_session_admission", noop)
    monkeypatch.setattr(transfers_postgres, "require_session_admission", noop)
    repository = transfers_postgres.PostgresSessionTransferRepository(lambda: None)

    await repository.commit_transfer(offer, session)

    compiled = [_compile(statement) for statement in db.statements]
    assert len(compiled) == 2
    assert all(
        sql == "SELECT workstations.id FROM workstations "
        "WHERE workstations.id = %(id_1)s::UUID FOR UPDATE"
        for sql, _, _ in compiled
    )
    assert [params["id_1"] for _, params, _ in compiled] == [target_id, source_id]


class _UpdateTransaction:
    def __init__(self) -> None:
        self.statements: list[object] = []

    async def execute(self, statement: object, *args: object, **kwargs: object) -> list[object]:
        self.statements.append(statement)
        return []


async def test_latest_for_devices_compiles_distinct_on_lateral_and_in_expansion(
    monkeypatch,
) -> None:
    """Проверяет DISTINCT ON, LATERAL jsonb_object_keys, IN и порядок выбора деплоя."""
    transaction = _UpdateTransaction()
    _patch_open_session(monkeypatch, client_updates_postgres, transaction)
    repository = client_updates_postgres.PostgresDeploymentRepository(lambda: None)

    result = await repository.latest_for_devices(("device-b", "device-a"))

    assert result == {}
    compiled = transaction.statements[0].compile(
        dialect=asyncpg.dialect(), compile_kwargs={"render_postcompile": True}
    )
    sql = " ".join(str(compiled).split())
    assert "DISTINCT ON (target.device_id)" in sql
    assert "JOIN LATERAL jsonb_object_keys(" in sql
    assert "ORDER BY target.device_id, CAST(" in sql
    assert "AS TIMESTAMP WITH TIME ZONE) DESC, client_update_deployments.id DESC" in sql
    device_binds = re.search(
        r"WHERE target\.device_id IN \(\$(\d+)(?:::VARCHAR)?, \$(\d+)(?:::VARCHAR)?\)", sql
    )
    assert device_binds is not None, sql
    assert [
        compiled.params[compiled.positiontup[int(position) - 1]]
        for position in device_binds.groups()
    ] == ["device-b", "device-a"]
    assert {"targets", "created_at"} <= set(compiled.params.values())


class _LeaseSession:
    def __init__(self) -> None:
        self.statements: list[object] = []

    async def scalar(self, statement: object, *args: object, **kwargs: object) -> None:
        self.statements.append(statement)
        return None


async def test_active_lease_lookup_uses_core_select_with_order_and_limit(monkeypatch) -> None:
    """Проверяет выборку активной V2-сессии по device_id с issued_at DESC и LIMIT 1."""
    session = _LeaseSession()
    _patch_open_session(monkeypatch, eventing_postgres, session)
    repository = eventing_postgres.PostgresV2ServerOutboxRepository(lambda: None)

    assert await repository.list_published_for_device("device-c", 5) == ()

    sql, params, _ = _compile(session.statements[0])
    assert sql == (
        "SELECT v2_session_leases.session_id FROM v2_session_leases "
        "WHERE v2_session_leases.device_id = %(device_id_1)s "
        "AND v2_session_leases.status = %(status_1)s "
        "ORDER BY v2_session_leases.issued_at DESC LIMIT %(param_1)s"
    )
    assert params == {"device_id_1": "device-c", "status_1": "active", "param_1": 1}


class _OutboxSession:
    def __init__(self, event_id: uuid.UUID) -> None:
        self._event_id = event_id
        self._scalar_calls = 0
        self.statements: list[object] = []

    def begin(self):
        return _yield(self)

    async def scalar(self, statement: object, *args: object, **kwargs: object) -> object:
        self._scalar_calls += 1
        if self._scalar_calls == 1:
            return None
        return self._event_id

    async def execute(self, statement: object, *args: object, **kwargs: object) -> None:
        self.statements.append(statement)


def _confirmed_deposit_event() -> V2Event:
    operation_id = uuid.uuid4()
    return V2Event.create(
        operation_id=operation_id,
        event_type=V2EventType.BALANCE_CREDIT_APPLIED,
        producer_id="server:confirmed-analytics-test",
        client_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        device_id="analytics-test-device",
        sequence=1,
        occurred_at=datetime.datetime(2026, 9, 28, 12, tzinfo=datetime.UTC),
        payload={
            "deposit_operation_id": str(operation_id),
            "amount_delta_cents": 500,
            "currency": "RUB",
            "payment_parts": [
                {"method": "cash", "amount_cents": 200},
                {"method": "transfer", "amount_cents": 300},
            ],
        },
        correlation_id=uuid.uuid4(),
    )


async def test_confirmed_analytics_outbox_insert_uses_jsonb_and_conflict_target(
    monkeypatch,
) -> None:
    """Проверяет INSERT в analytics outbox с JSONB payload и ON CONFLICT DO NOTHING."""
    event = _confirmed_deposit_event()
    session = _OutboxSession(event.event_id)
    _patch_open_session(monkeypatch, confirmed_analytics_postgres, session)
    repository = confirmed_analytics_postgres.PostgresV2ConfirmedAnalyticsRepository(lambda: None)

    result = await repository.accept(event)

    assert result.status is V2InboxStatus.ACCEPTED
    assert len(session.statements) == 2
    for statement in session.statements:
        sql, params, _ = _compile(statement)
        assert sql == (
            "INSERT INTO analytics_outbox_events (id, event_type, event_version, "
            "aggregate_type, aggregate_id, occurred_at, idempotency_key, payload, created_at) "
            "VALUES (%(id)s::UUID, %(event_type)s, %(event_version)s, %(aggregate_type)s, "
            "%(aggregate_id)s, %(occurred_at)s, %(idempotency_key)s, %(payload)s::JSONB, "
            "%(created_at)s) ON CONFLICT (idempotency_key) DO NOTHING"
        )
        assert isinstance(params["payload"], dict)
        assert params["payload"]["status"] == "confirmed"
