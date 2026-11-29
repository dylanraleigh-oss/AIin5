"""Structured JSON logging with mandatory PHI/PII scrubbing and Intent vs. Outcome logs.

Uses `structlog` (with a stdlib JSON fallback) emitting Google Cloud Logging
compatible JSON payloads (`severity`, `timestamp`, `event`, `trace_id`, etc.).
Every log event passes through `PhiRedactor` before serialization so sensitive
patient identifiers can never leak into stdout or Cloud Logging.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from trialmatch_ops.security.phi_redactor import PhiRedactor

_REDACTOR = PhiRedactor()
_CONFIGURED = False


def _scrub_phi_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Structlog processor that redacts PHI/PII from every structured log field."""
    return _REDACTOR.redact_payload(event_dict)


def _add_cloud_logging_severity(
    _logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Adds Google Cloud Logging `severity` field alongside ISO-8601 timestamp."""
    event_dict["severity"] = method_name.upper()
    event_dict.setdefault(
        "timestamp", datetime.now(tz=timezone.utc).isoformat()
    )
    return event_dict


class _JsonStdlibFormatter(logging.Formatter):
    """Fallback JSON log formatter with PHI scrubbing when structlog is absent."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        extra_fields = getattr(record, "structured_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)
        scrubbed = _REDACTOR.redact_payload(payload)
        return json.dumps(scrubbed, default=str)


class _StdlibStructuredAdapter:
    """Thin adapter offering structlog-compatible `.info(event, **kwargs)` calls."""

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger

    def _emit(self, level: int, event: str, **kwargs: Any) -> None:
        self._logger.log(level, event, extra={"structured_fields": kwargs})

    def info(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.INFO, event, **kwargs)

    def warning(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.WARNING, event, **kwargs)

    def error(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.ERROR, event, **kwargs)

    def debug(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.DEBUG, event, **kwargs)


def configure_structured_logging(
    level: str = "INFO",
    *,
    stream: Any | None = None,
    force: bool = False,
) -> None:
    """Configures process-wide structured JSON logging with PHI scrubbing."""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    numeric_level = getattr(logging, level.upper(), logging.INFO)
    target_stream = stream or sys.stdout

    try:
        import structlog  # type: ignore[import-untyped]

        structlog.configure(
            processors=[
                structlog.contextvars.merge_contextvars,
                _add_cloud_logging_severity,
                _scrub_phi_processor,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
            logger_factory=structlog.PrintLoggerFactory(file=target_stream),
            cache_logger_on_first_use=False,
        )
    except ImportError:
        root = logging.getLogger("trialmatch_ops")
        root.setLevel(numeric_level)
        root.handlers.clear()
        handler = logging.StreamHandler(target_stream)
        handler.setFormatter(_JsonStdlibFormatter())
        root.addHandler(handler)
        root.propagate = False

    _CONFIGURED = True


def get_structured_logger(name: str = "trialmatch_ops") -> Any:
    """Returns a structured JSON logger bound to `name`."""
    configure_structured_logging()
    try:
        import structlog  # type: ignore[import-untyped]

        return structlog.get_logger(name)
    except ImportError:
        return _StdlibStructuredAdapter(logging.getLogger(name))


def log_tool_intent(
    logger: Any,
    *,
    agent_name: str,
    tool_name: str,
    tool_args: dict[str, Any],
    session_id: str,
    invocation_id: str,
    trace_id: str = "",
) -> None:
    """Explicitly logs the agent's INTENDED tool action before execution."""
    logger.info(
        "agent_tool_intent",
        phase="INTENT",
        agent_name=agent_name,
        tool_name=tool_name,
        intended_args=_REDACTOR.redact_payload(tool_args),
        session_id=session_id,
        invocation_id=invocation_id,
        trace_id=trace_id,
    )


def log_tool_outcome(
    logger: Any,
    *,
    agent_name: str,
    tool_name: str,
    outcome_status: str,
    latency_ms: float,
    session_id: str,
    invocation_id: str,
    result_summary: Any = None,
    error_message: str | None = None,
    trace_id: str = "",
) -> None:
    """Explicitly logs the ACTUAL tool execution outcome after completion."""
    payload: dict[str, Any] = {
        "phase": "OUTCOME",
        "agent_name": agent_name,
        "tool_name": tool_name,
        "outcome_status": outcome_status,
        "latency_ms": round(latency_ms, 2),
        "session_id": session_id,
        "invocation_id": invocation_id,
        "trace_id": trace_id,
    }
    if result_summary is not None:
        payload["result_summary"] = _REDACTOR.redact_payload(result_summary)
    if error_message:
        payload["error_message"] = _REDACTOR.redact_text(error_message).redacted_text
        logger.error("agent_tool_outcome", **payload)
    else:
        logger.info("agent_tool_outcome", **payload)
