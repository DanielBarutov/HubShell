"""Единый контур технической наблюдаемости backend.

Трейсы OpenTelemetry и Prometheus-метрики включаются флагом
GAMECLUB_V2_OBSERVABILITY_ENABLED. Без флага локальный запуск и тесты не
зависят от Collector. Идентификаторы клиента, сессии и операции не попадают
в Prometheus labels: для drill-down используются трейсы и логи.
"""

from __future__ import annotations

import dataclasses
import re
import time
import typing

import grpc
from faststream.kafka.opentelemetry import KafkaTelemetryMiddleware
from faststream.kafka.prometheus import KafkaPrometheusMiddleware
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    disable_created_metrics,
    start_http_server,
)
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.sql import visitors
from sqlalchemy.sql.selectable import TableClause

from gameclub_backend.config import Settings

disable_created_metrics()

HTTP_REQUEST_DURATION = Histogram(
    "gameclub_http_request_duration_seconds",
    "Длительность HTTP-запроса.",
    labelnames=("method", "endpoint", "status"),
)
GRPC_REQUEST_DURATION = Histogram(
    "gameclub_grpc_request_duration_seconds",
    "Длительность gRPC-вызова.",
    labelnames=("method", "status"),
)
DB_QUERY_DURATION = Histogram(
    "gameclub_db_query_duration_seconds",
    "Длительность выполнения SQL-вызова.",
    labelnames=("operation", "query"),
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1, 2.5, 5, 10),
)
DB_QUERY_NAMES = {
    "analytics.rebuild_projection",
    "clients.balance_history",
    "health.postgres",
    "lock.advisory_xact",
    "lock.advisory_xact_shared",
    "sessions.active_for_client",
    "sessions.active_for_workstation",
    "workstations.list",
}
_DB_QUERY_TABLE_LIMIT = 4
_DB_QUERY_NAME_MAX_LENGTH = 80


def _query_name_from_statement(statement: object) -> str | None:
    """Собрать стабильное имя запроса из таблиц SQLAlchemy, не читая SQL-текст."""
    if statement is None:
        return None
    names = sorted(
        {
            element.name
            for element in visitors.iterate(statement)
            if isinstance(element, TableClause) and isinstance(element.name, str) and element.name
        }
    )
    if not names:
        return None
    return "+".join(names[:_DB_QUERY_TABLE_LIMIT])[:_DB_QUERY_NAME_MAX_LENGTH]


@dataclasses.dataclass(frozen=True)
class OutboxMetrics:
    """Сигналы SLO доставки server outbox."""

    published_total: Counter
    failed_total: Counter
    oldest_pending_seconds: Gauge


def create_outbox_metrics(registry: CollectorRegistry) -> OutboxMetrics:
    """Зарегистрировать метрики outbox в registry конкретного воркера."""

    return OutboxMetrics(
        published_total=Counter(
            "gameclub_v2_outbox_published_total",
            "Число подтверждённых серверных событий, отправленных в Kafka.",
            registry=registry,
        ),
        failed_total=Counter(
            "gameclub_v2_outbox_failed_total",
            "Число ошибок отправки серверных событий в Kafka.",
            registry=registry,
        ),
        oldest_pending_seconds=Gauge(
            "gameclub_v2_outbox_oldest_pending_seconds",
            "Возраст самого старого неотправленного серверного события.",
            registry=registry,
        ),
    )


def create_consumer_metrics(
    registry: CollectorRegistry,
    *,
    name: str,
    description: str,
) -> Counter:
    """Счётчик фактов по статусу; статус — замкнутый enum, не идентификатор."""

    return Counter(name, description, labelnames=("status",), registry=registry)


def create_tracer_provider(settings: Settings, service_name: str) -> TracerProvider | None:
    """Создать провайдер трейсов или вернуть None, если наблюдаемость выключена."""

    if not settings.v2_observability_enabled:
        return None
    existing = trace.get_tracer_provider()
    if isinstance(existing, TracerProvider):
        # Один процесс обслуживает один сервис; повторная установка провайдера
        # запрещена OpenTelemetry и только скрыла бы ошибку конфигурации.
        return existing
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if settings.otel_exporter_otlp_endpoint:
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint, insecure=True)
            )
        )
    trace.set_tracer_provider(provider)
    return provider


def create_broker_middlewares(
    settings: Settings,
    *,
    service_name: str,
    app_name: str,
) -> tuple[tuple[object, ...], CollectorRegistry | None]:
    """Собрать OTel/Prometheus middleware для Kafka-воркера."""

    provider = create_tracer_provider(settings, service_name)
    if provider is None:
        return (), None
    registry = CollectorRegistry()
    return (
        (
            KafkaTelemetryMiddleware(tracer_provider=provider),
            KafkaPrometheusMiddleware(registry=registry, app_name=app_name),
        ),
        registry,
    )


def start_metrics_server(
    port: int,
    registry: CollectorRegistry | None = None,
) -> object | None:
    if registry is None:
        server, _ = start_http_server(port)
    else:
        server, _ = start_http_server(port, registry=registry)
    return server


def stop_metrics_server(server: object | None) -> None:
    if server is None:
        return
    server.shutdown()  # type: ignore[union-attr]
    server.server_close()  # type: ignore[union-attr]


def instrument_database(engine: Engine) -> None:
    """Замерять выполнение SQL в контексте запроса, не записывая его содержимое."""
    tracer = trace.get_tracer(__name__)
    operations = {
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "WITH",
        "CALL",
        "CREATE",
        "ALTER",
        "DROP",
        "TRUNCATE",
        "SET",
        "SHOW",
        "EXPLAIN",
    }

    @event.listens_for(engine, "before_cursor_execute")
    def start(_conn, _cursor, statement, _parameters, context, _executemany):
        compiled = getattr(context.compiled, "statement", None)
        operation = getattr(compiled, "__visit_name__", "").upper()
        if operation not in operations:
            # shortcut: только первое слово, без разбора CTE и SQL-комментариев.
            match = re.match(r"\s*([a-zA-Z]+)\b", statement)
            operation = match[1].upper() if match else ""
            if operation not in operations:
                operation = "OTHER"
        name = context.execution_options.get("gameclub_query_name")
        if not isinstance(name, str) or name not in DB_QUERY_NAMES:
            name = _query_name_from_statement(compiled) or "unnamed"
        context._gameclub_db_measurement = (operation, name, time.perf_counter())
        if trace.get_current_span().is_recording():
            attributes = {"db.system.name": engine.dialect.name, "db.operation.name": operation}
            if name != "unnamed":
                attributes["db.query.summary"] = name
            # shortcut: только cursor.execute; пул и commit измерять отдельно при необходимости.
            context._gameclub_db_span = tracer.start_span(
                "db.query",
                kind=trace.SpanKind.CLIENT,
                attributes=attributes,
            )

    def finish_query(context, *, failed=False):
        measurement = getattr(context, "_gameclub_db_measurement", None)
        if measurement is None:
            return
        operation, name, started_at = measurement
        del context._gameclub_db_measurement
        span = getattr(context, "_gameclub_db_span", None)
        if span is not None:
            if failed:
                span.set_status(trace.StatusCode.ERROR)
            span.end()
        DB_QUERY_DURATION.labels(operation, name).observe(time.perf_counter() - started_at)

    @event.listens_for(engine, "after_cursor_execute")
    def finish(_conn, _cursor, _statement, _parameters, context, _executemany):
        finish_query(context)

    @event.listens_for(engine, "handle_error")
    def fail(error):
        finish_query(error.execution_context, failed=True)


def create_http_middleware(
    settings: Settings,
    service_name: str,
) -> typing.Callable[[typing.Any, typing.Callable], typing.Awaitable[typing.Any]] | None:
    """Вернуть ASGI-middleware со span и метрикой запроса или None."""

    if create_tracer_provider(settings, service_name) is None:
        return None
    tracer = trace.get_tracer(service_name)

    async def observe(request: typing.Any, call_next: typing.Callable) -> typing.Any:
        started_at = time.perf_counter()
        try:
            with tracer.start_as_current_span(
                "http.request", record_exception=False, set_status_on_exception=False
            ) as span:
                span.set_attribute("http.method", request.method)
                try:
                    response = await call_next(request)
                except Exception:
                    span.set_status(trace.StatusCode.ERROR)
                    raise
                endpoint = request.scope.get("endpoint")
                endpoint_name = getattr(endpoint, "__name__", "unmatched")
                span.set_attribute("http.endpoint", endpoint_name)
                span.set_attribute("http.status_code", response.status_code)
                HTTP_REQUEST_DURATION.labels(
                    request.method, endpoint_name, str(response.status_code)
                ).observe(time.perf_counter() - started_at)
                return response
        except Exception:
            endpoint_name = getattr(request.scope.get("endpoint"), "__name__", "unmatched")
            HTTP_REQUEST_DURATION.labels(request.method, endpoint_name, "500").observe(
                time.perf_counter() - started_at
            )
            raise

    return observe


class GrpcMetricsInterceptor(grpc.aio.ServerInterceptor):
    """Span и длительность unary-unary RPC без идентификаторов в labels."""

    def __init__(self, service_name: str) -> None:
        self._tracer = trace.get_tracer(service_name)

    async def intercept_service(
        self,
        continuation: typing.Callable[
            [grpc.HandlerCallDetails], typing.Awaitable[grpc.RpcMethodHandler | None]
        ],
        handler_call_details: grpc.HandlerCallDetails,
    ) -> grpc.RpcMethodHandler | None:
        handler = await continuation(handler_call_details)
        if handler is None or handler.unary_unary is None:
            return handler
        method = handler_call_details.method

        async def observed_unary_unary(
            request: typing.Any,
            context: grpc.aio.ServicerContext,
        ) -> typing.Any:
            started_at = time.perf_counter()
            with self._tracer.start_as_current_span(
                "grpc.request", record_exception=False, set_status_on_exception=False
            ) as span:
                span.set_attribute("rpc.method", method)
                fallback = grpc.StatusCode.OK
                try:
                    return await handler.unary_unary(request, context)
                except Exception:
                    fallback = grpc.StatusCode.UNKNOWN
                    raise
                finally:
                    status = (context.code() or fallback).name
                    if status != "OK":
                        span.set_status(trace.StatusCode.ERROR)
                    span.set_attribute("rpc.grpc_status", status)
                    GRPC_REQUEST_DURATION.labels(method, status).observe(
                        time.perf_counter() - started_at
                    )

        return grpc.unary_unary_rpc_method_handler(
            observed_unary_unary,
            request_deserializer=handler.request_deserializer,
            response_serializer=handler.response_serializer,
        )
