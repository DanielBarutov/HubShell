from types import SimpleNamespace

import grpc
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY
from sqlalchemy import create_engine, literal, select
from sqlalchemy.exc import DBAPIError

from gameclub_backend.config import Settings
from gameclub_backend.observability import (
    GrpcMetricsInterceptor,
    create_broker_middlewares,
    create_http_middleware,
    instrument_database,
)


def test_database_spans_are_children_and_hide_sql(monkeypatch) -> None:
    """Проверяет связь с родительским спаном и отсутствие SQL и параметров при ошибке."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    engine = create_engine("sqlite://")
    monkeypatch.setattr(trace, "get_tracer", lambda _name: tracer)
    instrument_database(engine)
    sample = "gameclub_db_query_duration_seconds_count"
    unnamed = {"operation": "SELECT", "query": "unnamed"}
    named = {"operation": "SELECT", "query": "workstations.list"}
    unnamed_before = REGISTRY.get_sample_value(sample, unnamed) or 0
    named_before = REGISTRY.get_sample_value(sample, named) or 0

    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
            with tracer.start_as_current_span("http.request") as parent:
                connection.execute(
                    select(literal("private-value")).execution_options(
                        gameclub_query_name="workstations.list"
                    )
                )
                with pytest.raises(DBAPIError):
                    connection.exec_driver_sql(
                        "SELECT ? FROM private_table",
                        ("private-value",),
                        execution_options={"gameclub_query_name": "private.untrusted"},
                    )

        success, failure, root = exporter.get_finished_spans()
        assert root.name == "http.request"
        for span in (success, failure):
            assert span.parent == parent.get_span_context()
            assert span.name == "db.query"
            assert span.attributes["db.system.name"] == "sqlite"
            assert span.attributes["db.operation.name"] == "SELECT"
            assert not span.events
            assert span.end_time >= span.start_time
        assert failure.status.status_code == trace.StatusCode.ERROR
        assert failure.status.description is None
        assert success.attributes["db.query.summary"] == "workstations.list"
        assert "db.query.summary" not in failure.attributes
        assert "private" not in success.to_json() + failure.to_json()
        assert REGISTRY.get_sample_value(sample, unnamed) == unnamed_before + 2
        assert REGISTRY.get_sample_value(sample, named) == named_before + 1
    finally:
        engine.dispose()
        provider.shutdown()


def test_disabled_observability_keeps_processes_without_signals() -> None:
    """Проверяет, что выключенный флаг не включает внешние сигналы."""
    settings = Settings()

    assert create_broker_middlewares(settings, service_name="svc", app_name="app") == ((), None)
    assert create_http_middleware(settings, "svc") is None


async def test_grpc_metrics_interceptor_records_unary_call() -> None:
    """Проверяет, что unary-вызов учитывается метрикой без идентификаторов."""
    interceptor = GrpcMetricsInterceptor("test-grpc")

    async def continuation(_details):
        async def behavior(request, _context):
            return request

        return grpc.unary_unary_rpc_method_handler(behavior)

    handler = await interceptor.intercept_service(
        continuation,
        type("Details", (), {"method": "/gameclub.v1.SystemService/GetHealth"})(),
    )
    assert handler is not None

    class Context:
        def code(self) -> grpc.StatusCode:
            return grpc.StatusCode.OK

    assert await handler.unary_unary("payload", Context()) == "payload"
    assert (
        REGISTRY.get_sample_value(
            "gameclub_grpc_request_duration_seconds_count",
            {"method": "/gameclub.v1.SystemService/GetHealth", "status": "OK"},
        )
        == 1.0
    )


async def test_http_middleware_records_request_with_endpoint_label() -> None:
    """Проверяет, что HTTP-запрос учитывается с именем endpoint, а не путём."""
    middleware = create_http_middleware(
        Settings(v2_observability_enabled=True),
        "test-http",
    )
    assert middleware is not None

    async def call_next(_request):
        return SimpleNamespace(status_code=204)

    request = SimpleNamespace(method="GET", scope={"endpoint": lambda: None})
    response = await middleware(request, call_next)
    assert response.status_code == 204
    assert (
        REGISTRY.get_sample_value(
            "gameclub_http_request_duration_seconds_count",
            {"method": "GET", "endpoint": "<lambda>", "status": "204"},
        )
        == 1.0
    )
