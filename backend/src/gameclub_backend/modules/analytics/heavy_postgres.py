from __future__ import annotations

import datetime
import hashlib
import secrets
import typing
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert as pg_insert

from gameclub_backend.infrastructure.database import EngineProvider, open_session
from gameclub_backend.modules.analytics.heavy_events import (
    AnalyticsOutboxEvent,
    bucket_start,
    projection_delta,
)
from gameclub_backend.modules.analytics.projection import AnalyticsHeavyRepository
from gameclub_backend.modules.analytics.reporting import ExportFormat, ReportJob, ReportStatus

outbox_events = sa.table(
    "analytics_outbox_events",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("event_type", sa.String(64)),
    sa.column("event_version", sa.Integer()),
    sa.column("aggregate_type", sa.String(64)),
    sa.column("aggregate_id", sa.String(128)),
    sa.column("occurred_at", sa.DateTime(timezone=True)),
    sa.column("idempotency_key", sa.String(255)),
    sa.column("payload", postgresql.JSONB()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("published_at", sa.DateTime(timezone=True)),
    sa.column("attempts", sa.Integer()),
    sa.column("last_error", sa.String(2000)),
)
projection_events = sa.table(
    "analytics_projection_events",
    sa.column("event_id", postgresql.UUID(as_uuid=True)),
    sa.column("applied_at", sa.DateTime(timezone=True)),
)
projection_daily = sa.table(
    "analytics_projection_daily",
    sa.column("metric_key", sa.String(128)),
    sa.column("bucket_start", sa.DateTime(timezone=True)),
    sa.column("dimensions_key", sa.String(1000)),
    sa.column("dimensions", postgresql.JSONB()),
    sa.column("value_cents", sa.BigInteger()),
    sa.column("quantity", sa.BigInteger()),
    sa.column("event_count", sa.BigInteger()),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)
report_jobs = sa.table(
    "analytics_report_jobs",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("requested_by", sa.String(128)),
    sa.column("report_name", sa.String(128)),
    sa.column("export_format", sa.String(16)),
    sa.column("idempotency_key", sa.String(255)),
    sa.column("include_pii", sa.Boolean()),
    sa.column("timeout_seconds", sa.Integer()),
    sa.column("max_attempts", sa.Integer()),
    sa.column("status", sa.String(32)),
    sa.column("attempts", sa.Integer()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("started_at", sa.DateTime(timezone=True)),
    sa.column("completed_at", sa.DateTime(timezone=True)),
    sa.column("error", sa.String(2000)),
    sa.column("artifact_token_hash", sa.String(64)),
    sa.column("artifact_content_type", sa.String(128)),
    sa.column("artifact_sha256", sa.String(64)),
    sa.column("artifact_size", sa.BigInteger()),
    sa.column("artifact_expires_at", sa.DateTime(timezone=True)),
    sa.column("artifact_content", sa.LargeBinary()),
)


class PostgresAnalyticsHeavyRepository(AnalyticsHeavyRepository):
    def __init__(self, engine_provider: EngineProvider, artifact_retention_days: int = 7) -> None:
        self._engine_provider = engine_provider
        self._artifact_retention_days = artifact_retention_days

    async def append_event(self, event: AnalyticsOutboxEvent) -> AnalyticsOutboxEvent:
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                await session.execute(
                    pg_insert(outbox_events)
                    .values(
                        id=event.id,
                        event_type=event.event_type.value,
                        event_version=event.event_version,
                        aggregate_type=event.aggregate_type,
                        aggregate_id=event.aggregate_id,
                        occurred_at=event.occurred_at,
                        idempotency_key=event.idempotency_key,
                        payload=event.payload,
                        created_at=event.created_at,
                    )
                    .on_conflict_do_nothing(index_elements=[outbox_events.c.idempotency_key])
                )
                row = (
                    (
                        await session.execute(
                            sa.select(outbox_events).where(
                                outbox_events.c.idempotency_key == event.idempotency_key
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
        return _event_from_row(row)

    async def list_unapplied_events(self, limit: int) -> tuple[AnalyticsOutboxEvent, ...]:
        async with open_session(self._engine_provider) as session:
            applied = sa.exists(
                sa.select(sa.literal(1))
                .select_from(projection_events)
                .where(projection_events.c.event_id == outbox_events.c.id)
            )
            rows = (
                (
                    await session.execute(
                        sa.select(outbox_events)
                        .where(~applied)
                        .order_by(outbox_events.c.occurred_at, outbox_events.c.id)
                        .limit(limit)
                    )
                )
                .mappings()
                .all()
            )
        return tuple(_event_from_row(row) for row in rows)

    async def list_events(self) -> tuple[AnalyticsOutboxEvent, ...]:
        async with open_session(self._engine_provider) as session:
            rows = (
                (
                    await session.execute(
                        sa.select(outbox_events).order_by(
                            outbox_events.c.occurred_at, outbox_events.c.id
                        )
                    )
                )
                .mappings()
                .all()
            )
        return tuple(_event_from_row(row) for row in rows)

    async def apply_event(self, event: AnalyticsOutboxEvent) -> bool:
        delta = projection_delta(event)
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                inserted = (
                    await session.execute(
                        pg_insert(projection_events)
                        .values(event_id=event.id, applied_at=datetime.datetime.now(datetime.UTC))
                        .on_conflict_do_nothing(index_elements=[projection_events.c.event_id])
                        .returning(projection_events.c.event_id)
                    )
                ).scalar_one_or_none()
                if inserted is None:
                    return False
                if delta is not None:
                    metric_key, value_cents, quantity, dimensions = delta
                    dimensions_key = ";".join(
                        f"{key}={dimensions[key]}" for key in sorted(dimensions)
                    )
                    daily_insert = pg_insert(projection_daily).values(
                        metric_key=metric_key,
                        bucket_start=bucket_start(event.occurred_at),
                        dimensions_key=dimensions_key,
                        dimensions=dimensions,
                        value_cents=value_cents,
                        quantity=quantity,
                        event_count=1,
                        updated_at=datetime.datetime.now(datetime.UTC),
                    )
                    await session.execute(
                        daily_insert.on_conflict_do_update(
                            index_elements=[
                                projection_daily.c.metric_key,
                                projection_daily.c.bucket_start,
                                projection_daily.c.dimensions_key,
                            ],
                            set_={
                                "value_cents": projection_daily.c.value_cents
                                + daily_insert.excluded.value_cents,
                                "quantity": projection_daily.c.quantity
                                + daily_insert.excluded.quantity,
                                "event_count": projection_daily.c.event_count + 1,
                                "updated_at": daily_insert.excluded.updated_at,
                            },
                        )
                    )
                await session.execute(
                    sa.update(outbox_events)
                    .where(outbox_events.c.id == event.id)
                    .values(published_at=datetime.datetime.now(datetime.UTC))
                )
        return True

    async def rebuild_projection(self) -> None:
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                truncate = sa.DDL(
                    "TRUNCATE TABLE analytics_projection_events, analytics_projection_daily"
                ).execution_options(gameclub_query_name="analytics.rebuild_projection")
                await session.execute(truncate)
                rows = (
                    (
                        await session.execute(
                            sa.select(outbox_events).order_by(
                                outbox_events.c.occurred_at, outbox_events.c.id
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
        for row in rows:
            await self.apply_event(_event_from_row(row))

    async def read_projection(self, metric_key: str | None = None) -> tuple[dict[str, object], ...]:
        query = sa.select(
            projection_daily.c.metric_key,
            projection_daily.c.bucket_start,
            projection_daily.c.dimensions,
            projection_daily.c.value_cents,
            projection_daily.c.quantity,
            projection_daily.c.event_count,
        )
        if metric_key is not None:
            query = query.where(projection_daily.c.metric_key == metric_key)
        query = query.order_by(
            projection_daily.c.bucket_start,
            projection_daily.c.metric_key,
            projection_daily.c.dimensions_key,
        )
        async with open_session(self._engine_provider) as session:
            rows = (await session.execute(query)).mappings().all()
        return tuple(
            {
                "metric_key": str(row["metric_key"]),
                "bucket_start": _aware(row["bucket_start"]).isoformat(),
                "dimensions": dict(row["dimensions"]),
                "value_cents": int(row["value_cents"]),
                "quantity": int(row["quantity"]),
                "event_count": int(row["event_count"]),
            }
            for row in rows
        )

    async def create_report_job(self, job: ReportJob) -> ReportJob:
        token_hash = hashlib.sha256(
            (job.artifact_token or secrets.token_urlsafe(32)).encode()
        ).hexdigest()
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                await session.execute(
                    pg_insert(report_jobs)
                    .values(
                        id=job.id,
                        requested_by=job.requested_by,
                        report_name=job.report_name,
                        export_format=job.export_format.value,
                        idempotency_key=job.idempotency_key,
                        include_pii=job.include_pii,
                        timeout_seconds=job.timeout_seconds,
                        max_attempts=job.max_attempts,
                        status=job.status.value,
                        attempts=job.attempts,
                        created_at=job.created_at,
                        error=job.error,
                        artifact_token_hash=token_hash,
                    )
                    .on_conflict_do_nothing(index_elements=[report_jobs.c.idempotency_key])
                )
                row = (
                    (
                        await session.execute(
                            sa.select(report_jobs).where(
                                report_jobs.c.idempotency_key == job.idempotency_key
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
        return _job_from_row(
            row, artifact_token=job.artifact_token if row["id"] == job.id else None
        )

    async def get_report_job(self, job_id: uuid.UUID) -> ReportJob:
        async with open_session(self._engine_provider) as session:
            row = (
                (await session.execute(sa.select(report_jobs).where(report_jobs.c.id == job_id)))
                .mappings()
                .one()
            )
        return _job_from_row(row)

    async def update_report_job(self, job: ReportJob) -> ReportJob:
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                await session.execute(
                    sa.update(report_jobs)
                    .where(report_jobs.c.id == job.id)
                    .values(
                        status=job.status.value,
                        attempts=job.attempts,
                        started_at=job.started_at,
                        completed_at=job.completed_at,
                        error=job.error,
                    )
                )
        return job

    async def store_artifact(self, job: ReportJob, content: bytes, content_type: str) -> ReportJob:
        now = datetime.datetime.now(datetime.UTC)
        expires_at = now + datetime.timedelta(days=self._artifact_retention_days)
        token_hash = (
            hashlib.sha256(job.artifact_token.encode()).hexdigest() if job.artifact_token else None
        )
        async with open_session(self._engine_provider) as session:
            async with session.begin():
                if token_hash is None:
                    token_hash = (
                        await session.execute(
                            sa.select(report_jobs.c.artifact_token_hash).where(
                                report_jobs.c.id == job.id
                            )
                        )
                    ).scalar_one()
                await session.execute(
                    sa.update(report_jobs)
                    .where(report_jobs.c.id == job.id)
                    .values(
                        status="succeeded",
                        completed_at=now,
                        artifact_token_hash=token_hash,
                        artifact_content_type=content_type,
                        artifact_sha256=hashlib.sha256(content).hexdigest(),
                        artifact_size=len(content),
                        artifact_expires_at=expires_at,
                        artifact_content=content,
                    )
                )
        return _job_with_artifact(
            job, content_type, hashlib.sha256(content).hexdigest(), len(content)
        )

    async def read_artifact(self, job: ReportJob, token: str) -> tuple[bytes, str, str, int]:
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        async with open_session(self._engine_provider) as session:
            row = (
                (
                    await session.execute(
                        sa.select(
                            report_jobs.c.artifact_content,
                            report_jobs.c.artifact_content_type,
                            report_jobs.c.artifact_sha256,
                            report_jobs.c.artifact_size,
                        ).where(
                            report_jobs.c.id == job.id,
                            report_jobs.c.status == "succeeded",
                            report_jobs.c.artifact_token_hash == token_hash,
                            report_jobs.c.artifact_expires_at > datetime.datetime.now(datetime.UTC),
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None or row["artifact_content"] is None:
            raise PermissionError("Invalid or expired artifact reference")
        return (
            bytes(row["artifact_content"]),
            str(row["artifact_content_type"]),
            str(row["artifact_sha256"]),
            int(row["artifact_size"]),
        )


def _aware(value: object) -> datetime.datetime:
    if not isinstance(value, datetime.datetime):
        raise TypeError("Expected datetime")
    return value if value.tzinfo is not None else value.replace(tzinfo=datetime.UTC)


def _event_from_row(row: object) -> AnalyticsOutboxEvent:
    mapping = typing.cast(typing.Mapping[str, typing.Any], row)
    from gameclub_backend.modules.analytics.heavy_events import AnalyticsEventType

    return AnalyticsOutboxEvent(
        id=mapping["id"],
        event_type=AnalyticsEventType(str(mapping["event_type"])),
        event_version=int(mapping["event_version"]),
        aggregate_type=str(mapping["aggregate_type"]),
        aggregate_id=str(mapping["aggregate_id"]),
        occurred_at=_aware(mapping["occurred_at"]),
        idempotency_key=str(mapping["idempotency_key"]),
        payload=dict(mapping["payload"]),
        created_at=_aware(mapping["created_at"]),
    )


def _job_from_row(row: object, artifact_token: str | None = None) -> ReportJob:
    import typing

    mapping = typing.cast(typing.Mapping[str, typing.Any], row)
    return ReportJob(
        id=mapping["id"],
        requested_by=str(mapping["requested_by"]),
        report_name=str(mapping["report_name"]),
        export_format=ExportFormat(str(mapping["export_format"])),
        idempotency_key=str(mapping["idempotency_key"]),
        include_pii=bool(mapping["include_pii"]),
        timeout_seconds=int(mapping["timeout_seconds"]),
        max_attempts=int(mapping["max_attempts"]),
        status=ReportStatus(str(mapping["status"])),
        attempts=int(mapping["attempts"]),
        created_at=_aware(mapping["created_at"]),
        started_at=_aware(mapping["started_at"]) if mapping["started_at"] else None,
        completed_at=_aware(mapping["completed_at"]) if mapping["completed_at"] else None,
        error=str(mapping["error"]) if mapping["error"] else None,
        artifact_token=artifact_token,
        artifact_content_type=str(mapping["artifact_content_type"])
        if mapping["artifact_content_type"]
        else None,
        artifact_sha256=str(mapping["artifact_sha256"]) if mapping["artifact_sha256"] else None,
        artifact_size=int(mapping["artifact_size"])
        if mapping["artifact_size"] is not None
        else None,
    )


def _job_with_artifact(job: ReportJob, content_type: str, sha256: str, size: int) -> ReportJob:
    from dataclasses import replace

    return replace(
        job,
        status=ReportStatus.SUCCEEDED,
        artifact_content_type=content_type,
        artifact_sha256=sha256,
        artifact_size=size,
        completed_at=datetime.datetime.now(datetime.UTC),
    )
