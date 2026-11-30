"""ADK Observability Plugin: Structured JSON Logging, Intent vs. Outcome, OTel & PHI Scrubbing.

Implements ADK `BasePlugin` lifecycle hooks:
- `before_tool_callback`: Logs explicit agent INTENT before execution + starts OTel span.
- `after_tool_callback`: Logs actual tool OUTCOME + latency + ends OTel span.
- `on_tool_error_callback`: Captures failed OUTCOME, records OTel exception, and
  returns a guided recovery payload instead of crashing the invocation.
- `on_event_callback`: Scrubs direct PHI/PII from event text before ADK persists
  it into `DatabaseSessionService`.
"""

from __future__ import annotations

import time
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin

from trialmatch_ops.observability.logging_config import (
    get_structured_logger,
    log_tool_intent,
    log_tool_outcome,
)
from trialmatch_ops.observability.tracing import (
    context_with_span,
    extract_span_trace_id,
    get_current_trace_id,
    get_tracer,
)
from trialmatch_ops.security.phi_redactor import PhiRedactor


class AgentObservabilityPlugin(BasePlugin):
    """Application-wide ADK plugin enforcing structured observability and PHI scrubbing."""

    def __init__(
        self,
        *,
        redactor: PhiRedactor | None = None,
        logger: Any | None = None,
    ) -> None:
        super().__init__(name="trialmatch_observability_plugin")
        self._redactor = redactor or PhiRedactor()
        self._logger = logger or get_structured_logger("trialmatch_ops.observability")
        self._tracer = get_tracer("trialmatch_ops.plugin")
        self._tool_start_times: dict[str, float] = {}
        self._active_spans: dict[str, Any] = {}

    def _call_key(self, tool_name: str, tool_context: Any) -> str:
        call_id = getattr(tool_context, "function_call_id", None) or "default"
        return f"{tool_name}:{call_id}"

    async def before_run_callback(self, *, invocation_context: Any) -> Any:
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", "unknown")
        invocation_id = getattr(invocation_context, "invocation_id", "unknown")
        span = self._tracer.start_span(
            "trialmatch.invocation",
            attributes={
                "trialmatch.session_id": str(session_id),
                "trialmatch.invocation_id": str(invocation_id),
            },
        )
        self._active_spans[f"run:{invocation_id}"] = span
        self._logger.info(
            "agent_invocation_started",
            session_id=session_id,
            invocation_id=invocation_id,
            trace_id=extract_span_trace_id(span),
        )
        return None

    async def after_run_callback(self, *, invocation_context: Any) -> None:
        invocation_id = getattr(invocation_context, "invocation_id", "unknown")
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", "unknown")
        span = self._active_spans.pop(f"run:{invocation_id}", None)
        trace_id = extract_span_trace_id(span)
        if span is not None and hasattr(span, "end"):
            span.end()
        self._logger.info(
            "agent_invocation_completed",
            session_id=session_id,
            invocation_id=invocation_id,
            trace_id=trace_id,
        )

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        key = self._call_key(tool_name, tool_context)
        self._tool_start_times[key] = time.perf_counter()

        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        session_id = getattr(getattr(inv_ctx, "session", None), "id", "unknown")
        invocation_id = getattr(inv_ctx, "invocation_id", "unknown")

        parent_span = self._active_spans.get(f"run:{invocation_id}")
        parent_ctx = context_with_span(parent_span)
        span = self._tracer.start_span(
            f"trialmatch.tool.{tool_name}",
            context=parent_ctx,
            attributes={
                "trialmatch.agent_name": str(agent_name),
                "trialmatch.tool_name": str(tool_name),
                "trialmatch.phase": "INTENT",
            },
        )
        self._active_spans[key] = span
        trace_id = extract_span_trace_id(span) or extract_span_trace_id(parent_span)

        log_tool_intent(
            self._logger,
            agent_name=str(agent_name),
            tool_name=str(tool_name),
            tool_args=tool_args,
            session_id=str(session_id),
            invocation_id=str(invocation_id),
            trace_id=trace_id,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        key = self._call_key(tool_name, tool_context)
        started = self._tool_start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - started) * 1000.0

        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        session_id = getattr(getattr(inv_ctx, "session", None), "id", "unknown")
        invocation_id = getattr(inv_ctx, "invocation_id", "unknown")

        outcome_status = (
            str(result.get("status", "success"))
            if isinstance(result, dict)
            else "success"
        )
        span = self._active_spans.pop(key, None)
        trace_id = extract_span_trace_id(span)
        if span is not None:
            if hasattr(span, "set_attribute"):
                span.set_attribute("trialmatch.outcome_status", outcome_status)
                span.set_attribute("trialmatch.latency_ms", round(latency_ms, 2))
            if hasattr(span, "end"):
                span.end()

        log_tool_outcome(
            self._logger,
            agent_name=str(agent_name),
            tool_name=str(tool_name),
            outcome_status=outcome_status,
            latency_ms=latency_ms,
            session_id=str(session_id),
            invocation_id=str(invocation_id),
            result_summary=result,
            trace_id=trace_id,
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        error: Exception,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        key = self._call_key(tool_name, tool_context)
        started = self._tool_start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - started) * 1000.0

        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        inv_ctx = getattr(tool_context, "_invocation_context", None)
        session_id = getattr(getattr(inv_ctx, "session", None), "id", "unknown")
        invocation_id = getattr(inv_ctx, "invocation_id", "unknown")

        span = self._active_spans.pop(key, None)
        trace_id = extract_span_trace_id(span)
        if span is not None:
            if hasattr(span, "record_exception"):
                span.record_exception(error)
            if hasattr(span, "end"):
                span.end()

        log_tool_outcome(
            self._logger,
            agent_name=str(agent_name),
            tool_name=str(tool_name),
            outcome_status="exception",
            latency_ms=latency_ms,
            session_id=str(session_id),
            invocation_id=str(invocation_id),
            error_message=str(error),
            trace_id=trace_id,
        )
        return {
            "status": "error",
            "error_code": "UNEXPECTED_TOOL_RUNTIME_ERROR",
            "message": f"Tool '{tool_name}' encountered an unexpected error.",
            "recovery_instructions": (
                "Verify all required parameters match the tool JSON schema and "
                "retry once; if the error persists, inform the coordinator."
            ),
        }

    async def on_event_callback(
        self, *, invocation_context: Any, event: Any
    ) -> Any:
        """Actively redacts PHI from event content before persistent DB storage."""
        content = getattr(event, "content", None)
        parts = getattr(content, "parts", None)
        if not parts:
            return None

        modified = False
        for part in parts:
            text = getattr(part, "text", None)
            if isinstance(text, str) and text:
                redacted = self._redactor.redact_text(text)
                if redacted.redaction_count > 0:
                    part.text = redacted.redacted_text
                    modified = True

        if modified:
            self._logger.info(
                "event_phi_redacted_before_persistence",
                author=getattr(event, "author", "unknown"),
                trace_id=get_current_trace_id(),
            )
            return event
        return None
