"""Distributed tracing with OpenTelemetry (Cloud Trace, OTLP, Console, and In-Memory).

Links root user queries across parallel sub-agent invocations, tool calls, guardrail
evaluations, and asynchronous background memory consolidation spans.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings

try:
    from opentelemetry import trace as otel_trace  # type: ignore[import-untyped]
    from opentelemetry.sdk.resources import Resource  # type: ignore[import-untyped]
    from opentelemetry.sdk.trace import TracerProvider  # type: ignore[import-untyped]
    from opentelemetry.sdk.trace.export import (  # type: ignore[import-untyped]
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # type: ignore[import-untyped]
        InMemorySpanExporter,
    )

    _HAS_OTEL = True
except ImportError:
    otel_trace = None  # type: ignore[assignment]
    _HAS_OTEL = False

_FALLBACK_TRACE_ID: ContextVar[str | None] = ContextVar("scopeguard_trace_id", default=None)
_FALLBACK_SPAN_ID: ContextVar[str | None] = ContextVar("scopeguard_span_id", default=None)
_FALLBACK_SPANS: list[FallbackSpanRecord] = []
_IN_MEMORY_EXPORTER: Any | None = None


@dataclass
class FallbackSpanRecord:
    """Lightweight OpenTelemetry-compatible span record used when OTel SDK is absent."""

    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    attributes: dict[str, Any] = field(default_factory=dict)

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value


class _FallbackTracer:
    """Context-propagating fallback tracer that preserves parent->child span lineage."""

    def __init__(self, name: str) -> None:
        self._name = name

    @contextlib.contextmanager
    def start_as_current_span(
        self, name: str, attributes: dict[str, Any] | None = None
    ) -> Iterator[FallbackSpanRecord]:
        trace_id = _FALLBACK_TRACE_ID.get() or uuid.uuid4().hex
        parent_span_id = _FALLBACK_SPAN_ID.get()
        span_id = uuid.uuid4().hex[:16]
        t_tok = _FALLBACK_TRACE_ID.set(trace_id)
        s_tok = _FALLBACK_SPAN_ID.set(span_id)
        record = FallbackSpanRecord(
            name=name,
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            attributes=dict(attributes or {}),
        )
        _FALLBACK_SPANS.append(record)
        try:
            yield record
        finally:
            _FALLBACK_SPAN_ID.reset(s_tok)
            _FALLBACK_TRACE_ID.reset(t_tok)


def configure_tracing(settings: ScopeGuardSettings | None = None) -> Any:
    """Initializes OpenTelemetry TracerProvider for GCP Cloud Trace, OTLP, or local dev."""
    global _IN_MEMORY_EXPORTER
    cfg = settings or get_settings()

    if not _HAS_OTEL:
        _FALLBACK_SPANS.clear()
        return _FallbackTracer(cfg.app_name)

    resource = Resource.create(
        {
            "service.name": cfg.app_name,
            "service.version": "0.1.0",
            "deployment.environment": cfg.backend,
        }
    )
    provider = TracerProvider(resource=resource)

    if cfg.trace_exporter == "gcp" and cfg.gcp_project_id:
        try:
            from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
                CloudTraceSpanExporter,
            )

            provider.add_span_processor(
                BatchSpanProcessor(CloudTraceSpanExporter(project_id=cfg.gcp_project_id))
            )
        except ImportError:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif cfg.trace_exporter == "otlp" and cfg.otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-untyped]
                OTLPSpanExporter,
            )

            provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=cfg.otlp_endpoint))
            )
        except ImportError:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif cfg.trace_exporter == "memory":
        _IN_MEMORY_EXPORTER = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_IN_MEMORY_EXPORTER))
    elif cfg.trace_exporter == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    otel_trace.set_tracer_provider(provider)
    return otel_trace.get_tracer(cfg.app_name)


def get_tracer(name: str = "scopeguard") -> Any:
    """Returns the configured OpenTelemetry tracer (or lineage-preserving fallback)."""
    if _HAS_OTEL and otel_trace is not None:
        return otel_trace.get_tracer(name)
    return _FallbackTracer(name)


def get_current_trace_context() -> tuple[str | None, str | None]:
    """Returns ``(trace_id, span_id)`` hex strings for log/trace correlation."""
    if _HAS_OTEL and otel_trace is not None:
        span = otel_trace.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        if ctx is not None and getattr(ctx, "is_valid", False):
            return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    return _FALLBACK_TRACE_ID.get(), _FALLBACK_SPAN_ID.get()


def get_recorded_spans() -> list[Any]:
    """Returns recorded in-memory spans for automated tracing regression tests."""
    if _HAS_OTEL and _IN_MEMORY_EXPORTER is not None:
        return list(_IN_MEMORY_EXPORTER.get_finished_spans())
    return list(_FALLBACK_SPANS)


def clear_recorded_spans() -> None:
    """Clears recorded in-memory spans between test runs."""
    if _HAS_OTEL and _IN_MEMORY_EXPORTER is not None:
        _IN_MEMORY_EXPORTER.clear()
    _FALLBACK_SPANS.clear()
