import logging
import sys

from opentelemetry import trace

_STDOUT_HANDLER_MARKER = "_gameclub_stdout_handler"
_LOG_FORMAT = (
    "%(asctime)s level=%(levelname)s %(name)s %(message)s trace_id=%(trace_id)s span_id=%(span_id)s"
)


class _TraceContextFilter(logging.Filter):
    """Добавить идентификаторы активного span для связи лога с трейсом."""

    def filter(self, record: logging.LogRecord) -> bool:
        context = trace.get_current_span().get_span_context()
        record.trace_id = format(context.trace_id, "032x") if context.is_valid else "-"
        record.span_id = format(context.span_id, "016x") if context.is_valid else "-"
        return True


def _stdout_handler() -> logging.Handler:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    handler.addFilter(_TraceContextFilter())
    setattr(handler, _STDOUT_HANDLER_MARKER, True)
    return handler


def configure_logging() -> None:
    """Настроить root-логгер процесса один раз, не дублируя handler."""

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(getattr(handler, _STDOUT_HANDLER_MARKER, False) for handler in root.handlers):
        root.addHandler(_stdout_handler())


def configure_stdout_logger(name: str) -> logging.Logger:
    """Send one named application logger to container stdout at INFO level."""
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(getattr(handler, _STDOUT_HANDLER_MARKER, False) for handler in logger.handlers):
        logger.addHandler(_stdout_handler())
    return logger
