"""OpenTelemetry distributed tracing setup for TrialMatch Ops.

Links end-to-end spans from user screening query -> coordinator -> parallel
sub-agents -> tool executions -> final response, exporting to Google Cloud
Trace when enabled in GCP environments.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

from trialmatch_ops.security.phi_redactor import PhiRedactor

_REDACTOR = PhiRedactor()
_TRACING_INITIALIZED = False


class _NoOpSpan:
    """Fallback span used only when OpenTelemetry packages are not installed."""

    def set_attribute(self, _key: str, _value: Any) -> None:
        return None

    def record_exception(self, _exc: BaseException) -> None:
        return None

    def end(self) -> None:
        return None

    def get_span_context(self) -> Any:
        return type("_Ctx", (), {"trace_id": 0})()


class _NoOpTracer:
    """Fallback tracer preserving context-manager semantics offline."""

    def start_span(self, _name: str, **_kwargs: Any) -> _NoOpSpan:
        return _NoOpSpan()

    @contextmanager
    def start_as_current_span(self, _name: str, **_kwargs: Any) -> Iterator[_NoOpSpan]:
        yield _NoOpSpan()


def configure_distributed_tracing(
    *,
    service_name: str = "trialmatch-ops-agent",
    project_id: str = "",
    enable_cloud_trace: bool = False,
) -> None:
    """Initializes OpenTelemetry TracerProvider and optional GCP Trace export."""
    global _TRACING_INITIALIZED
    if _TRACING_INITIALIZED:
        return

    with suppress(ImportError):
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        if enable_cloud_trace and project_id:
            try:
                # Prefer native ADK GCP OpenTelemetry exporters when available.
                from google.adk.telemetry.google_cloud import get_gcp_exporters
                from google.adk.telemetry.setup import maybe_set_otel_providers

                otel_hooks = get_gcp_exporters(
                    enable_cloud_tracing=True,
                    enable_cloud_metrics=False,
                    enable_cloud_logging=True,
                )
                maybe_set_otel_providers(otel_hooks_to_setup=[otel_hooks])
                _TRACING_INITIALIZED = True
                return
            except Exception:
                # Fallback directly to opentelemetry-exporter-gcp-trace.
                from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

                resource = Resource.create({"service.name": service_name})
                provider = TracerProvider(resource=resource)
                provider.add_span_processor(
                    BatchSpanProcessor(CloudTraceSpanExporter(project_id=project_id))
                )
                trace.set_tracer_provider(provider)
                _TRACING_INITIALIZED = True
                return

        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)
        trace.set_tracer_provider(provider)

    _TRACING_INITIALIZED = True


def get_tracer(name: str = "trialmatch_ops") -> Any:
    """Returns an OpenTelemetry tracer (or no-op fallback offline)."""
    try:
        from opentelemetry import trace  # type: ignore[import-untyped]

        return trace.get_tracer(name)
    except ImportError:
        return _NoOpTracer()


def get_current_trace_id() -> str:
    """Returns the hex trace ID of the active OpenTelemetry span, if any."""
    with suppress(Exception):
        from opentelemetry import trace

        span = trace.get_current_span()
        ctx = span.get_span_context()
        if ctx and ctx.trace_id:
            return format(ctx.trace_id, "032x")
    return ""


def extract_span_trace_id(span: Any | None) -> str:
    """Extracts the 32-char hex trace ID from a span, falling back to active context."""
    if span is not None and hasattr(span, "get_span_context"):
        with suppress(Exception):
            ctx = span.get_span_context()
            trace_id = getattr(ctx, "trace_id", 0)
            if trace_id:
                return format(trace_id, "032x")
    return get_current_trace_id()


def context_with_span(span: Any | None) -> Any | None:
    """Builds an OpenTelemetry Context carrying `span` for explicit parent-child linking."""
    if span is None:
        return None
    with suppress(ImportError):
        from opentelemetry import trace

        return trace.set_span_in_context(span)
    return None


@contextmanager
def trace_span(
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Starts an OpenTelemetry span with PHI-scrubbed scalar attributes."""
    tracer = get_tracer("trialmatch_ops")
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for key, value in attributes.items():
                scrubbed = (
                    _REDACTOR.redact_text(value).redacted_text
                    if isinstance(value, str)
                    else value
                )
                if isinstance(scrubbed, str | int | float | bool):
                    span.set_attribute(key, scrubbed)
        yield span
