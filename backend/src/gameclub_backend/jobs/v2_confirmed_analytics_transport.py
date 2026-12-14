"""Отдельный Kafka consumer confirmed V2-фактов для аналитики."""

from __future__ import annotations

import typing

from faststream import AckPolicy, FastStream
from faststream.kafka import KafkaBroker

from gameclub_backend.config import get_settings
from gameclub_backend.infrastructure.resources import InfrastructureResources, create_resources
from gameclub_backend.modules.eventing_v2.infrastructure.confirmed_analytics_postgres import (
    CONSUMER_NAME,
    PostgresV2ConfirmedAnalyticsRepository,
)
from gameclub_backend.modules.eventing_v2.infrastructure.faststream import (
    FastStreamV2RejectedEventPublisher,
    V2ConfirmedAnalyticsConsumer,
)
from gameclub_backend.observability import (
    create_broker_middlewares,
    create_consumer_metrics,
    start_metrics_server,
    stop_metrics_server,
)

SERVICE_NAME = "gameclub-v2-confirmed-analytics"

settings = get_settings()
_broker_middlewares, _metrics_registry = create_broker_middlewares(
    settings,
    service_name=SERVICE_NAME,
    app_name="gameclub_v2_confirmed_analytics",
)
_analytics_metrics = (
    create_consumer_metrics(
        _metrics_registry,
        name="gameclub_v2_confirmed_analytics_total",
        description="Число подтверждённых фактов, принятых analytics consumer.",
    )
    if _metrics_registry is not None
    else None
)
broker = KafkaBroker(
    settings.kafka_bootstrap_servers or "localhost:9092",
    client_id="gameclub-v2-analytics",
    middlewares=_broker_middlewares,
)
app = FastStream(broker)
_resources: InfrastructureResources | None = None
_consumer: V2ConfirmedAnalyticsConsumer | None = None
_metrics_http_server: object | None = None


@app.on_startup
async def prepare_confirmed_analytics() -> None:
    global _consumer, _metrics_http_server, _resources
    if not settings.kafka_bootstrap_servers or not settings.postgres_dsn:
        raise RuntimeError("Kafka bootstrap servers and PostgreSQL DSN are required")
    _resources = create_resources(settings)
    if _resources.engine is None:
        raise RuntimeError("Confirmed analytics consumer did not receive a PostgreSQL engine")
    _consumer = V2ConfirmedAnalyticsConsumer(
        PostgresV2ConfirmedAnalyticsRepository(lambda: _resources.engine),
        FastStreamV2RejectedEventPublisher(broker, consumer_name=CONSUMER_NAME),
        metrics=_analytics_metrics,
    )
    if _metrics_registry is not None:
        _metrics_http_server = start_metrics_server(
            settings.v2_confirmed_analytics_metrics_port,
            registry=_metrics_registry,
        )


@broker.subscriber(
    "v2.confirmed-domain-events",
    group_id=CONSUMER_NAME,
    auto_offset_reset="earliest",
    ack_policy=AckPolicy.NACK_ON_ERROR,
)
async def accept_confirmed_event(message: bytes) -> None:
    if _consumer is None:
        raise RuntimeError("Confirmed analytics consumer was not initialized")
    await _consumer.accept_payload(message)


@app.on_shutdown
async def close_confirmed_analytics() -> None:
    global _consumer, _metrics_http_server, _resources
    if _resources is not None:
        await _resources.close()
    stop_metrics_server(_metrics_http_server)
    _consumer = None
    _resources = None
    _metrics_http_server = None


if typing.TYPE_CHECKING:
    assert app is not None
