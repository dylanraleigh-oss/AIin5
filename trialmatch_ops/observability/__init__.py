"""Structured JSON logging and OpenTelemetry distributed tracing."""

from .logging_config import (
    configure_structured_logging,
    get_structured_logger,
    log_tool_intent,
    log_tool_outcome,
)
from .tracing import (
    configure_distributed_tracing,
    context_with_span,
    extract_span_trace_id,
    get_tracer,
    trace_span,
)

__all__ = [
    "configure_distributed_tracing",
    "configure_structured_logging",
    "context_with_span",
    "extract_span_trace_id",
    "get_structured_logger",
    "get_tracer",
    "log_tool_intent",
    "log_tool_outcome",
    "trace_span",
]
