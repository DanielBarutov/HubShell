import datetime
import hashlib
import os
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import DDL, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.sql import Select

from gameclub_backend.modules.analytics import heavy_postgres
from gameclub_backend.modules.analytics.heavy_events import AnalyticsEventType, event_from_payload
from gameclub_backend.modules.analytics.heavy_postgres import PostgresAnalyticsHeavyRepository
from gameclub_backend.modules.analytics.projection import AnalyticsProjectionService
from gameclub_backend.modules.analytics.reporting import ExportFormat, ReportJobService
from gameclub_backend.observability import DB_QUERY_NAMES

UTC = datetime.UTC


@pytest.mark.unit
@pytest.mark.parametrize("metric_key", [None, "revenue_cents"])
async def test_read_projection_binds_optional_filter_and_keeps_stable_order(
    monkeypatch: pytest.MonkeyPatch, metric_key: str | None
) -> None:
    """Проверяет порядок выдачи проекции и фильтрацию только по заданной метрике."""
    session = AsyncMock()
    session.execute.return_value = MagicMock()
    session.execute.return_value.mappings.return_value.all.return_value = []
    scope = MagicMock()
    scope.__aenter__.return_value = session
    monkeypatch.setattr(heavy_postgres, "open_session", lambda _: scope)
    repository = PostgresAnalyticsHeavyRepository(engine_provider=MagicMock())

    assert await repository.read_projection(metric_key) == ()

    statement = session.execute.await_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = " ".join(str(compiled).split()).replace("analytics_projection_daily.", "")
    assert sql.endswith("ORDER BY bucket_start, metric_key, dimensions_key")
    if metric_key is None:
        assert " WHERE " not in sql
        assert not compiled.params
    else:
        assert " WHERE metric_key = " in sql
        assert list(compiled.params.values()) == [metric_key]


@pytest.mark.unit
async def test_rebuild_projection_truncates_both_tables_in_one_named_ddl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет, что перестроение очищает обе таблицы одной DDL-командой с именем для метрик."""
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = MagicMock()
    session.execute.return_value.mappings.return_value.all.return_value = []
    scope = MagicMock()
    scope.__aenter__.return_value = session
    monkeypatch.setattr(heavy_postgres, "open_session", lambda _: scope)
    repository = PostgresAnalyticsHeavyRepository(engine_provider=MagicMock())

    await repository.rebuild_projection()

    statements = [call.args[0] for call in session.execute.await_args_list]
    (truncate,) = [statement for statement in statements if not isinstance(statement, Select)]
    assert isinstance(truncate, DDL)
    sql = " ".join(str(truncate.compile(dialect=postgresql.dialect())).split())
    assert sql == "TRUNCATE TABLE analytics_projection_events, analytics_projection_daily"
    query_name = truncate.get_execution_options().get("gameclub_query_name")
    assert query_name == "analytics.rebuild_projection"
    assert query_name in DB_QUERY_NAMES


@pytest.mark.integration
@pytest.mark.postgres
async def test_postgres_outbox_projection_rebuild_and_report_artifact() -> None:
    """Проверяет повторы и суммирование событий, перестроение и выдачу артефакта."""
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run analytics heavy PostgreSQL checks")
    engine = create_async_engine(dsn, pool_pre_ping=True)
    event_id = uuid.uuid4()
    next_event_id = uuid.uuid4()
    event_key = f"heavy-test-{event_id}"
    next_key = f"{event_key}-next"
    job_key = f"heavy-report-{event_id}"
    dimensions = {"payment_method": f"test-{event_id.hex}"}
    try:
        repository = PostgresAnalyticsHeavyRepository(lambda: engine)
        projection = AnalyticsProjectionService(repository)
        analytics_event = event_from_payload(
            event_id=event_id,
            event_type=AnalyticsEventType.FINANCIAL_FACT,
            aggregate_type="payment",
            aggregate_id=str(event_id),
            occurred_at=datetime.datetime(2026, 9, 20, 10, tzinfo=UTC),
            idempotency_key=event_key,
            payload={
                "metric_key": "revenue_cents",
                "value_cents": 1234,
                "quantity": 1,
                "status": "confirmed",
                **dimensions,
            },
        )
        next_event = replace(
            analytics_event,
            id=next_event_id,
            idempotency_key=next_key,
            occurred_at=analytics_event.occurred_at - datetime.timedelta(minutes=1),
            payload={**analytics_event.payload, "value_cents": 66, "quantity": 3},
        )
        first = await projection.publish(analytics_event)
        repeated = await projection.publish(replace(next_event, idempotency_key=event_key))
        assert first == repeated
        await projection.publish(next_event)
        assert [event.id for event in await repository.list_unapplied_events(2)] == [
            next_event.id,
            first.id,
        ]
        assert await projection.consume_once() == 2
        assert await repository.apply_event(first) is False
        assert await projection.consume_once() == 0
        async with engine.connect() as connection:
            assert (
                await connection.execute(
                    text("SELECT published_at FROM analytics_outbox_events WHERE id = :id"),
                    {"id": event_id},
                )
            ).scalar_one() is not None
        before = [
            row for row in await projection.read("revenue_cents") if row["dimensions"] == dimensions
        ]
        (row,) = before
        assert (row["value_cents"], row["quantity"], row["event_count"]) == (1300, 4, 2)
        await projection.rebuild()
        after = [
            row for row in await projection.read("revenue_cents") if row["dimensions"] == dimensions
        ]
        assert after == before

        jobs = ReportJobService(repository)
        job_request = dict(
            requested_by="integration-test",
            permissions={"analytics.read", "analytics.export"},
            report_name="projection",
            export_format=ExportFormat.CSV,
            idempotency_key=job_key,
            include_pii=False,
        )
        job = await jobs.create_job(**job_request)
        duplicate = await jobs.create_job(**job_request)
        assert duplicate.id == job.id
        assert duplicate.artifact_token is None
        assert job.artifact_token
        content = b"metric,value\nrevenue_cents,1300\n"
        await jobs.complete_job(job.id, content, "text/csv")
        persisted = await repository.get_report_job(job.id)
        sha256 = hashlib.sha256(content).hexdigest()
        assert persisted.completed_at is not None
        assert (
            persisted.artifact_content_type,
            persisted.artifact_sha256,
            persisted.artifact_size,
        ) == (
            "text/csv",
            sha256,
            len(content),
        )
        assert await repository.read_artifact(persisted, job.artifact_token) == (
            content,
            "text/csv",
            sha256,
            len(content),
        )
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM analytics_projection_events WHERE event_id IN (:first, :next)"),
                {"first": event_id, "next": next_event_id},
            )
            await connection.execute(
                text(
                    "DELETE FROM analytics_projection_daily WHERE metric_key = 'revenue_cents' "
                    "AND dimensions ->> 'payment_method' = :method"
                ),
                {"method": dimensions["payment_method"]},
            )
            await connection.execute(
                text("DELETE FROM analytics_report_jobs WHERE idempotency_key = :key"),
                {"key": job_key},
            )
            await connection.execute(
                text(
                    "DELETE FROM analytics_outbox_events WHERE idempotency_key IN (:first, :next)"
                ),
                {"first": event_key, "next": next_key},
            )
        await engine.dispose()
