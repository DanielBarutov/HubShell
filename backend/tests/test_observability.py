import json
import re
from pathlib import Path
from types import SimpleNamespace

import grpc
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import (
    REGISTRY,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    insert,
    literal,
    select,
    union,
    update,
)
from sqlalchemy.exc import DBAPIError

from gameclub_backend.config import Settings
from gameclub_backend.observability import (
    GrpcMetricsInterceptor,
    create_broker_middlewares,
    create_consumer_metrics,
    create_http_middleware,
    create_outbox_metrics,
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


def test_database_spans_name_compiled_statements_by_tables(monkeypatch) -> None:
    """Проверяет имена таблиц для DML/JOIN и ограничения без утечки значений."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    engine = create_engine("sqlite://")
    metadata = MetaData()
    workstations = Table("workstations", metadata, Column("id", Integer), Column("label", String))
    sessions = Table("sessions", metadata, Column("id", Integer), Column("workstation_id", Integer))
    extra_tables = [
        Table(f"extra_{index}", metadata, Column("id", Integer)) for index in range(1, 6)
    ]
    long_name = "table_" + "x" * 100
    long_table = Table(long_name, metadata, Column("id", Integer))
    metadata.create_all(engine)
    monkeypatch.setattr(trace, "get_tracer", lambda _name: tracer)
    instrument_database(engine)
    sample = "gameclub_db_query_duration_seconds_count"
    expected_labels = [
        {"operation": "INSERT", "query": "workstations"},
        {"operation": "UPDATE", "query": "workstations"},
        {"operation": "DELETE", "query": "workstations"},
        {"operation": "SELECT", "query": "workstations"},
        {"operation": "SELECT", "query": "sessions+workstations"},
        {"operation": "SELECT", "query": "extra_1+extra_2+extra_3+extra_4"},
        {"operation": "SELECT", "query": long_name[:80]},
    ]
    before = [REGISTRY.get_sample_value(sample, label) or 0 for label in expected_labels]

    try:
        with engine.connect() as connection, tracer.start_as_current_span("http.request"):
            connection.execute(insert(workstations).values(id=1, label="private-value"))
            connection.execute(
                update(workstations).where(workstations.c.id == 1).values(label="private-value")
            )
            connection.execute(delete(workstations).where(workstations.c.id == 1))
            connection.execute(select(workstations.c.id).where(workstations.c.id == 1))
            connection.execute(
                select(workstations.c.id, sessions.c.id).join(
                    sessions, workstations.c.id == sessions.c.workstation_id
                )
            )
            connection.execute(union(*(select(table.c.id) for table in extra_tables)))
            connection.execute(select(long_table.c.id))

        db_spans = [span for span in exporter.get_finished_spans() if span.name == "db.query"]
        assert [
            (span.attributes["db.operation.name"], span.attributes["db.query.summary"])
            for span in db_spans
        ] == [
            ("INSERT", "workstations"),
            ("UPDATE", "workstations"),
            ("DELETE", "workstations"),
            ("SELECT", "workstations"),
            ("SELECT", "sessions+workstations"),
            ("SELECT", "extra_1+extra_2+extra_3+extra_4"),
            ("SELECT", long_name[:80]),
        ]
        serialized = "".join(span.to_json() for span in exporter.get_finished_spans())
        assert "private" not in serialized
        assert "label" not in serialized
        assert "FROM" not in serialized
        assert "WHERE" not in serialized
        for label, before_count in zip(expected_labels, before, strict=True):
            assert REGISTRY.get_sample_value(sample, label) == before_count + 1
    finally:
        engine.dispose()
        provider.shutdown()


def test_database_manual_query_name_overrides_table_name(monkeypatch) -> None:
    """Валидное имя перекрывает таблицу, невалидное не попадает в labels."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    engine = create_engine("sqlite://")
    metadata = MetaData()
    workstations = Table("workstations", metadata, Column("id", Integer))
    metadata.create_all(engine)
    monkeypatch.setattr(trace, "get_tracer", lambda _name: tracer)
    instrument_database(engine)
    sample = "gameclub_db_query_duration_seconds_count"
    automatic_label = {"operation": "SELECT", "query": "workstations"}
    manual_label = {"operation": "SELECT", "query": "workstations.list"}
    automatic_before = REGISTRY.get_sample_value(sample, automatic_label) or 0
    manual_before = REGISTRY.get_sample_value(sample, manual_label) or 0

    try:
        with engine.connect() as connection, tracer.start_as_current_span("http.request"):
            connection.execute(
                select(workstations).execution_options(gameclub_query_name="workstations.list")
            )
            connection.execute(
                select(workstations).execution_options(gameclub_query_name="private.untrusted")
            )

        db_spans = [span for span in exporter.get_finished_spans() if span.name == "db.query"]
        assert [span.attributes["db.query.summary"] for span in db_spans] == [
            "workstations.list",
            "workstations",
        ]
        serialized = "".join(span.to_json() for span in db_spans)
        assert "private" not in serialized
        assert REGISTRY.get_sample_value(sample, automatic_label) == automatic_before + 1
        assert REGISTRY.get_sample_value(sample, manual_label) == manual_before + 1
        assert (
            REGISTRY.get_sample_value(sample, {"operation": "SELECT", "query": "private.untrusted"})
            is None
        )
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


DASHBOARD_PATH = (
    Path(__file__).resolve().parents[2] / "deploy/observability/grafana/dashboards/v2-platform.json"
)


def _dashboard_panels() -> list[dict[str, object]]:
    return json.loads(DASHBOARD_PATH.read_text(encoding="utf-8"))["panels"]


def _panel_expressions(panel_ids: set[int]) -> list[str]:
    expressions: list[str] = []
    for panel in _dashboard_panels():
        if panel.get("id") not in panel_ids:
            continue
        targets = panel.get("targets", [])
        if not isinstance(targets, list):
            continue
        for target in targets:
            expression = target.get("expr") if isinstance(target, dict) else None
            if isinstance(expression, str):
                expressions.append(expression)
    return expressions


def _metric_names(expr: str) -> set[str]:
    without_label_lists = re.sub(
        r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)",
        " ",
        expr,
    )
    without_selectors = re.sub(r"\{[^}]*\}", " ", without_label_lists)
    without_strings = re.sub(r'"(?:\\.|[^"\\])*"', " ", without_selectors)
    without_ranges = re.sub(r"\[[^\]]*\]", " ", without_strings)
    names: set[str] = set()
    for match in re.finditer(r"\b[a-z][a-z0-9_:]*\b", without_ranges):
        rest = without_ranges[match.end() :].lstrip()
        if rest.startswith("("):
            continue
        if match.group(0) in {
            "and",
            "or",
            "unless",
            "bool",
            "offset",
            "by",
            "without",
            "on",
            "ignoring",
            "group_left",
            "group_right",
        }:
            continue
        names.add(match.group(0))
    return names


def _without_rate_calls(expr: str) -> str:
    remaining: list[str] = []
    position = 0
    while True:
        match = re.search(r"\b(?:rate|increase)\s*\(", expr[position:])
        if match is None:
            remaining.append(expr[position:])
            return "".join(remaining)
        start = position + match.start()
        end = position + match.end()
        depth = 1
        while end < len(expr) and depth:
            if expr[end] == "(":
                depth += 1
            elif expr[end] == ")":
                depth -= 1
            end += 1
        remaining.append(expr[position:start])
        position = end


def test_process_metrics_export_omits_created_series() -> None:
    """
    Проверяет, что после инициализации наблюдаемости экспорт метрик процесса
    содержит ожидаемые серии счётчиков и гистограмм и не содержит *_created.
    """
    registry = CollectorRegistry()
    outbox = create_outbox_metrics(registry)
    outbox.published_total.inc(2)
    outbox.failed_total.inc()
    outbox.oldest_pending_seconds.set(3)
    consumer = create_consumer_metrics(
        registry,
        name="gameclub_test_consumer_total",
        description="Тестовый счётчик обработки сообщений.",
    )
    consumer.labels(status="ok").inc()
    Counter("gameclub_test_events_total", "Тестовый счётчик.", registry=registry).inc()
    histogram = Histogram(
        "gameclub_test_latency_seconds", "Тестовая гистограмма.", registry=registry
    )
    histogram.observe(0.25)

    exported = generate_latest(registry).decode()
    sample_names = {
        line.split(" ", 1)[0].split("{", 1)[0]
        for line in exported.splitlines()
        if line and not line.startswith("#")
    }

    assert {
        "gameclub_v2_outbox_published_total",
        "gameclub_v2_outbox_failed_total",
        "gameclub_v2_outbox_oldest_pending_seconds",
        "gameclub_test_consumer_total",
        "gameclub_test_events_total",
        "gameclub_test_latency_seconds_bucket",
    } <= sample_names
    assert not [name for name in sample_names if name.endswith("_created")]


def test_faststream_dashboard_uses_expected_metric_families() -> None:
    """
    Проверяет, что все цели FastStream-панелей 12–15 используют только
    семейства faststream_*, не ссылаются на *_created, а счётчики *_total
    всегда обёрнуты в rate/increase.
    """
    panels = _dashboard_panels()
    assert {panel.get("id") for panel in panels} >= {12, 13, 14, 15}
    expressions = _panel_expressions({12, 13, 14, 15})
    assert expressions
    combined = "\n".join(expressions)
    metric_names = set().union(*(_metric_names(expression) for expression in expressions))
    assert metric_names
    assert all(name.startswith("faststream_") for name in metric_names), metric_names
    expected_families = (
        "faststream_published_messages_total",
        "faststream_received_messages_total",
        "faststream_received_processed_messages_total",
        "faststream_published_messages_exceptions_total",
        "faststream_received_processed_messages_exceptions_total",
        "faststream_published_messages_duration_seconds_bucket",
    )
    for family in expected_families:
        assert family in metric_names, family
    assert not re.search(r"\b\w+_created\b", combined)
    for expression in expressions:
        without_rates = _without_rate_calls(expression)
        assert not re.search(r"\b[A-Za-z_][A-Za-z0-9_:]*_total\b", without_rates), expression


def test_faststream_dashboard_reports_publish_latency_p95() -> None:
    """
    Проверяет, что панель задержки публикации FastStream считает p95 через
    histogram_quantile по rate от _bucket-серий с группировкой по le.
    """
    latency_expressions = [
        expression
        for expression in _panel_expressions({12, 13, 14, 15})
        if "faststream_published_messages_duration_seconds_bucket" in expression
    ]
    assert latency_expressions
    assert any(
        re.search(r"histogram_quantile\(\s*0\.95\s*,", expression)
        and re.search(
            r"\brate\s*\([^()]*faststream_published_messages_duration_seconds_bucket",
            expression,
        )
        and re.search(r"\bby\s*\([^)]*\ble\b[^)]*\)", expression)
        for expression in latency_expressions
    )


def test_dashboard_panels_do_not_overlap() -> None:
    """
    Проверяет, что все панели дашборда имеют непересекающиеся области сетки.
    """
    panels = _dashboard_panels()
    for index, first in enumerate(panels):
        first_pos = first["gridPos"]
        for second in panels[index + 1 :]:
            second_pos = second["gridPos"]
            overlaps = (
                first_pos["x"] < second_pos["x"] + second_pos["w"]
                and second_pos["x"] < first_pos["x"] + first_pos["w"]
                and first_pos["y"] < second_pos["y"] + second_pos["h"]
                and second_pos["y"] < first_pos["y"] + first_pos["h"]
            )
            assert not overlaps, f"panels {first['id']} and {second['id']} overlap"
