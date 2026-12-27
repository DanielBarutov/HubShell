"""Отдельный FastStream-процесс для приёма V2-фактов игровых ПК.

Он не рассчитывает минуты: проверку lease, snapshot, inbox, hash-chain и
создание server outbox выполняет application boundary в одной PostgreSQL
транзакции. Некорректный или конфликтный факт сначала переносится в закрытый
Kafka DLQ, и только после этого consumer подтверждает offset.
"""

from __future__ import annotations

from faststream import AckPolicy, FastStream
from faststream.kafka import KafkaBroker

from gameclub_backend.config import Settings, get_settings
from gameclub_backend.infrastructure.resources import InfrastructureResources, create_resources
from gameclub_backend.logging_setup import configure_stdout_logger
from gameclub_backend.modules.clients.infrastructure.balance_transaction import (
    PostgresClientBalanceTransactionWriter,
)
from gameclub_backend.modules.clients.infrastructure.loyalty_postgres import (
    PostgresLoyaltyGameKeyValidator,
)
from gameclub_backend.modules.entitlements.infrastructure.postgres import (
    PostgresEntitlementTransactionWriter,
)
from gameclub_backend.modules.eventing_v2.application.reconciliation import (
    V2ClientFactReconciliationService,
)
from gameclub_backend.modules.eventing_v2.infrastructure.faststream import (
    FastStreamV2RejectedEventPublisher,
    V2ClientFactsConsumer,
)
from gameclub_backend.modules.eventing_v2.infrastructure.reconciliation_postgres import (
    PostgresV2ClientFactReconciliationRepository,
)
from gameclub_backend.modules.sessions.infrastructure.postgres import (
    PostgresGameLaunchIntervalTransactionWriter,
    PostgresSessionTransactionWriter,
    read_session_in_transaction,
)
from gameclub_backend.observability import (
    create_broker_middlewares,
    create_consumer_metrics,
    start_metrics_server,
    stop_metrics_server,
)

logger = configure_stdout_logger(__name__)
SERVICE_NAME = "gameclub-v2-client-facts"


def _require_worker_configuration(settings: Settings) -> str:
    if not settings.kafka_bootstrap_servers:
        raise RuntimeError("GAMECLUB_KAFKA_BOOTSTRAP_SERVERS is required for V2 Kafka worker")
    if not settings.postgres_dsn:
        raise RuntimeError("GAMECLUB_POSTGRES_DSN is required for V2 Kafka worker")
    return settings.kafka_bootstrap_servers


settings = get_settings()
_broker_middlewares, _metrics_registry = create_broker_middlewares(
    settings,
    service_name=SERVICE_NAME,
    app_name="gameclub_v2_client_facts",
)
_fact_metrics = (
    create_consumer_metrics(
        _metrics_registry,
        name="gameclub_v2_client_facts_total",
        description="Число принятых клиентских фактов по статусу.",
    )
    if _metrics_registry is not None
    else None
)
broker = KafkaBroker(
    settings.kafka_bootstrap_servers or "localhost:9092",
    client_id="gameclub-v2-client-facts",
    middlewares=_broker_middlewares,
)
app = FastStream(broker)

_resources: InfrastructureResources | None = None
_consumer: V2ClientFactsConsumer | None = None
_metrics_http_server: object | None = None


@app.on_startup
async def prepare_client_facts_consumer() -> None:
    """Собрать reconciliation только перед открытием consumer group."""

    global _consumer, _metrics_http_server, _resources

    _require_worker_configuration(settings)
    _resources = create_resources(settings)
    if _resources.engine is None:
        raise RuntimeError("V2 Kafka worker did not receive a PostgreSQL engine")
    reconciliation = V2ClientFactReconciliationService(
        PostgresV2ClientFactReconciliationRepository(
            lambda: _resources.engine,
            session_writer=PostgresSessionTransactionWriter(),
            entitlement_writer=PostgresEntitlementTransactionWriter(),
            clients=PostgresClientBalanceTransactionWriter(),
            read_session=read_session_in_transaction,
            game_launch_intervals=PostgresGameLaunchIntervalTransactionWriter(),
            game_key_validator=PostgresLoyaltyGameKeyValidator(),
        )
    )
    _consumer = V2ClientFactsConsumer(
        reconciliation,
        FastStreamV2RejectedEventPublisher(broker),
        metrics=_fact_metrics,
    )
    if _metrics_registry is not None:
        _metrics_http_server = start_metrics_server(
            settings.v2_client_facts_metrics_port,
            registry=_metrics_registry,
        )


@broker.subscriber(
    "v2.client-events",
    group_id="client_session_facts",
    auto_offset_reset="earliest",
    ack_policy=AckPolicy.NACK_ON_ERROR,
)
async def accept_client_session_fact(message: bytes) -> None:
    """Не подтверждать offset, пока transaction или перенос в DLQ не завершён."""

    if _consumer is None:
        raise RuntimeError("V2 client facts consumer was not initialized")
    result = await _consumer.accept_payload(message)
    if result is None:
        logger.warning("v2_client_fact_rejected reason=invalid_envelope")
    elif result.status.value not in {"accepted", "duplicate"}:
        logger.warning(
            "v2_client_fact_rejected status=%s reason=%s",
            result.status.value,
            result.message,
        )
    else:
        logger.info("v2_client_fact_processed status=%s", result.status.value)


@app.on_shutdown
async def close_client_facts_consumer() -> None:
    global _consumer, _metrics_http_server, _resources

    _consumer = None
    if _resources is not None:
        await _resources.close()
    stop_metrics_server(_metrics_http_server)
    _resources = None
    _metrics_http_server = None
