"""Logs JSON con structlog. Todos incluyen `trace_id` (el de OpenTelemetry si está activo)."""

import logging
import re
import sys
import uuid

import structlog
from opentelemetry import trace

_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


def _otel_trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


def _add_trace_id(_logger, _method, event_dict):
    event_dict.setdefault("trace_id", _otel_trace_id() or "")
    return event_dict


def bind_trace_id(traceparent: str | None = None) -> str:
    """Fija el trace_id de la petición/mensaje actual: OTel, header `traceparent` o uno nuevo."""
    match = _TRACEPARENT.match(traceparent or "")
    trace_id = _otel_trace_id() or (match.group(1) if match else uuid.uuid4().hex)
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(trace_id=trace_id)
    return trace_id


def configure_logging(level: int = logging.INFO) -> None:
    """Deja structlog y el logging estándar (uvicorn, pika, sqlalchemy) en JSON por stdout."""
    shared = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _add_trace_id,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "pika"):  # una línea INFO por petición/conexión no aporta
        logging.getLogger(noisy).setLevel(logging.WARNING)
