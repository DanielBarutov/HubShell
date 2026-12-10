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

settings = get_settings()
broker = KafkaBroker(
    settings.kafka_bootstrap_servers or "localhost:9092",
    client_id="gameclub-v2-analytics",
)
app = FastStream(broker)
_resources: InfrastructureResources | None = None
_consumer: V2ConfirmedAnalyticsConsumer | None = None


@app.on_startup
async def prepare_confirmed_analytics() -> None:
    global _consumer, _resources
    if not settings.kafka_bootstrap_servers or not settings.postgres_dsn:
        raise RuntimeError("Kafka bootstrap servers and PostgreSQL DSN are required")
    _resources = create_resources(settings)
    if _resources.engine is None:
        raise RuntimeError("Confirmed analytics consumer did not receive a PostgreSQL engine")
    _consumer = V2ConfirmedAnalyticsConsumer(
        PostgresV2ConfirmedAnalyticsRepository(lambda: _resources.engine),
        FastStreamV2RejectedEventPublisher(broker, consumer_name=CONSUMER_NAME),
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
    global _consumer, _resources
    if _resources is not None:
        await _resources.close()
    _consumer = None
    _resources = None


if typing.TYPE_CHECKING:
    assert app is not None
