"""V2-процесс доставки server outbox в Kafka.

Этот процесс не принимает финансовых или сессионных решений. Он только повторяет
отправку уже зафиксированных серверных фактов и помечает их опубликованными после
подтверждения брокера.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import typing

from faststream import FastStream
from faststream.kafka import KafkaBroker

from gameclub_backend.config import Settings, get_settings
from gameclub_backend.infrastructure.resources import InfrastructureResources, create_resources
from gameclub_backend.logging_setup import configure_stdout_logger
from gameclub_backend.modules.eventing_v2.application.outbox import V2ServerOutboxService
from gameclub_backend.modules.eventing_v2.infrastructure.faststream import (
    FastStreamV2EventPublisher,
    V2ServerOutboxPublisher,
)
from gameclub_backend.modules.eventing_v2.infrastructure.postgres import (
    PostgresV2ServerOutboxRepository,
)
from gameclub_backend.observability import (
    OutboxMetrics,
    create_broker_middlewares,
    create_outbox_metrics,
    start_metrics_server,
    stop_metrics_server,
)

logger = configure_stdout_logger(__name__)
POLL_INTERVAL_SECONDS = 0.5
SERVICE_NAME = "gameclub-v2-server-outbox"


def _require_kafka_bootstrap_servers(settings: Settings) -> str:
    if not settings.kafka_bootstrap_servers:
        raise RuntimeError("GAMECLUB_KAFKA_BOOTSTRAP_SERVERS is required for V2 Kafka worker")
    return settings.kafka_bootstrap_servers


def _engine_provider(resources: InfrastructureResources):
    if resources.engine is None:
        raise RuntimeError("GAMECLUB_POSTGRES_DSN is required for V2 Kafka worker")
    return resources.engine


def create_outbox_publisher(
    resources: InfrastructureResources,
    broker: KafkaBroker,
    metrics: OutboxMetrics | None = None,
) -> V2ServerOutboxPublisher:
    """Собрать transport-часть, не смешивая её с правилами V2-сессии."""

    engine = _engine_provider(resources)
    outbox = V2ServerOutboxService(PostgresV2ServerOutboxRepository(lambda: engine))
    return V2ServerOutboxPublisher(outbox, FastStreamV2EventPublisher(broker), metrics)


async def publish_server_outbox_until_stopped(
    publisher: V2ServerOutboxPublisher,
    stop_requested: asyncio.Event,
    *,
    poll_interval_seconds: float = POLL_INTERVAL_SECONDS,
) -> None:
    """Периодически доставлять факты; ошибка одной записи остаётся в outbox."""

    retry_delay_seconds = 1.0
    last_idle_log_at = 0.0
    while not stop_requested.is_set():
        try:
            published = await publisher.publish_pending()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("v2_server_outbox_poll_failed")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    stop_requested.wait(),
                    timeout=retry_delay_seconds,
                )
            retry_delay_seconds = min(retry_delay_seconds * 2, 30.0)
            continue

        retry_delay_seconds = 1.0
        if published:
            logger.info("v2_server_outbox_published count=%s", published)
            continue
        now = time.monotonic()
        if now - last_idle_log_at >= 30:
            logger.info("v2_server_outbox_idle published_count=0")
            last_idle_log_at = now
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop_requested.wait(), timeout=poll_interval_seconds)


settings = get_settings()
# Значение подменяется проверкой в startup. Оно нужно лишь чтобы модуль можно было
# импортировать инструментами FastStream до загрузки окружения процесса.
_broker_middlewares, _metrics_registry = create_broker_middlewares(
    settings,
    service_name=SERVICE_NAME,
    app_name="gameclub_v2_outbox",
)
_outbox_metrics = (
    create_outbox_metrics(_metrics_registry) if _metrics_registry is not None else None
)
broker = KafkaBroker(
    settings.kafka_bootstrap_servers or "localhost:9092",
    client_id="gameclub-v2-server-outbox",
    acks="all",
    enable_idempotence=True,
    middlewares=_broker_middlewares,
)
app = FastStream(broker)

_resources: InfrastructureResources | None = None
_stop_requested: asyncio.Event | None = None
_delivery_task: asyncio.Task[None] | None = None
_metrics_http_server: object | None = None


@app.on_startup
async def prepare_server_outbox_delivery() -> None:
    """Открыть PostgreSQL и проверить конфигурацию до подключения к Kafka."""

    global _metrics_http_server, _resources, _stop_requested

    _require_kafka_bootstrap_servers(settings)
    _resources = create_resources(settings)
    _stop_requested = asyncio.Event()
    if _metrics_registry is not None:
        _metrics_http_server = start_metrics_server(
            settings.v2_metrics_port,
            registry=_metrics_registry,
        )


@app.after_startup
async def start_server_outbox_delivery() -> None:
    """Запустить доставку только после успешного подключения FastStream к Kafka."""

    global _delivery_task

    if _resources is None or _stop_requested is None:
        raise RuntimeError("V2 Kafka worker was not prepared before broker startup")
    publisher = create_outbox_publisher(_resources, broker, _outbox_metrics)
    logger.info(
        "v2_server_outbox_delivery_started poll_interval_seconds=%s",
        POLL_INTERVAL_SECONDS,
    )
    _delivery_task = asyncio.create_task(
        publish_server_outbox_until_stopped(publisher, _stop_requested),
        name="v2-server-outbox-delivery",
    )


@app.on_shutdown
async def stop_server_outbox_delivery() -> None:
    """Остановить цикл и закрыть соединение с PostgreSQL без потери outbox."""

    global _delivery_task, _metrics_http_server, _resources, _stop_requested

    if _stop_requested is not None:
        _stop_requested.set()
    if _delivery_task is not None:
        _delivery_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _delivery_task
    if _resources is not None:
        await _resources.close()
    stop_metrics_server(_metrics_http_server)
    _resources = None
    _stop_requested = None
    _delivery_task = None
    _metrics_http_server = None


if typing.TYPE_CHECKING:
    # FastStream CLI находит расположенный выше объект `app` на уровне модуля.
    assert app is not None
