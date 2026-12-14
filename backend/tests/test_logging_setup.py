import uuid

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from gameclub_backend.logging_setup import configure_stdout_logger


def test_application_info_logs_are_written_to_stdout(capsys) -> None:
    """Проверяет, что INFO-сообщения приложения доступны в docker logs."""
    logger = configure_stdout_logger(f"test.application.{uuid.uuid4()}")

    logger.info("diagnostic_event status=accepted")

    output = capsys.readouterr().out
    assert "diagnostic_event status=accepted" in output
    assert "level=INFO" in output
    assert "trace_id=- span_id=-" in output


def test_log_records_carry_active_trace_identifiers(capsys) -> None:
    """Проверяет, что лог можно связать с трейсом по trace_id."""
    logger = configure_stdout_logger(f"test.trace.{uuid.uuid4()}")
    span = TracerProvider().get_tracer("test").start_span("correlated")

    with trace.use_span(span, end_on_exit=True):
        logger.info("correlated_event")

    output = capsys.readouterr().out
    assert "trace_id=- span_id=-" not in output
    assert f"trace_id={format(span.get_span_context().trace_id, '032x')}" in output
