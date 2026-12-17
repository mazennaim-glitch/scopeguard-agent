"""Structured JSON logging with Google Cloud Logging correlation and PII scrubbing.

All runtime telemetry emits machine-parseable JSON records (never bare ``print()``)
enriched with OpenTelemetry ``trace_id``/``span_id``, ``severity``, and automatic
PII redaction before any record reaches stdout or Cloud Logging.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, TextIO

from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.observability.pii_redaction import PIIRedactor, get_pii_redactor
from scopeguard.observability.tracing import get_current_trace_context

try:
    import structlog  # type: ignore[import-untyped]

    _HAS_STRUCTLOG = True
except ImportError:
    structlog = None  # type: ignore[assignment]
    _HAS_STRUCTLOG = False


class _FallbackJSONLogger:
    """Zero-dependency structured JSON logger matching the structlog call interface.

    Ensures structured JSON logging and PII scrubbing remain 100% operational even in
    minimal Python environments where optional third-party libraries are not installed.
    """

    def __init__(
        self,
        name: str,
        redactor: PIIRedactor,
        settings: ScopeGuardSettings,
        stream: TextIO | None = None,
    ) -> None:
        self._name = name
        self._redactor = redactor
        self._settings = settings
        self._stream = stream or sys.stdout

    def _emit(self, level: str, event: str, **kwargs: Any) -> dict[str, Any]:
        trace_id, span_id = get_current_trace_context()
        record: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": level.upper(),
            "logger": self._name,
            "event": event,
            **kwargs,
        }
        if trace_id:
            record["trace_id"] = trace_id
            if self._settings.gcp_project_id:
                record["logging.googleapis.com/trace"] = (
                    f"projects/{self._settings.gcp_project_id}/traces/{trace_id}"
                )
        if span_id:
            record["span_id"] = span_id
            record["logging.googleapis.com/spanId"] = span_id

        scrubbed: dict[str, Any] = self._redactor.redact_payload(record)
        self._stream.write(json.dumps(scrubbed, default=str) + "\n")
        self._stream.flush()
        return scrubbed

    def info(self, event: str, **kwargs: Any) -> dict[str, Any]:
        return self._emit("INFO", event, **kwargs)

    def warning(self, event: str, **kwargs: Any) -> dict[str, Any]:
        return self._emit("WARNING", event, **kwargs)

    def error(self, event: str, **kwargs: Any) -> dict[str, Any]:
        return self._emit("ERROR", event, **kwargs)

    def debug(self, event: str, **kwargs: Any) -> dict[str, Any]:
        return self._emit("DEBUG", event, **kwargs)


def _add_gcp_trace_and_severity(
    settings: ScopeGuardSettings,
) -> Any:
    """Structlog processor injecting Cloud Logging severity and OTel trace fields."""

    def _processor(
        _logger: Any, method_name: str, event_dict: dict[str, Any]
    ) -> dict[str, Any]:
        event_dict["severity"] = method_name.upper()
        trace_id, span_id = get_current_trace_context()
        if trace_id:
            event_dict["trace_id"] = trace_id
            if settings.gcp_project_id:
                event_dict["logging.googleapis.com/trace"] = (
                    f"projects/{settings.gcp_project_id}/traces/{trace_id}"
                )
        if span_id:
            event_dict["span_id"] = span_id
            event_dict["logging.googleapis.com/spanId"] = span_id
        return event_dict

    return _processor


def _pii_redaction_processor(redactor: PIIRedactor) -> Any:
    """Structlog processor scrubbing PII from all structured log fields before output."""

    def _processor(
        _logger: Any, _method_name: str, event_dict: dict[str, Any]
    ) -> dict[str, Any]:
        scrubbed: dict[str, Any] = redactor.redact_payload(event_dict)
        return scrubbed

    return _processor


def configure_structured_logging(
    settings: ScopeGuardSettings | None = None,
    redactor: PIIRedactor | None = None,
    stream: TextIO | None = None,
) -> None:
    """Configures process-wide structured JSON logging with active PII scrubbing."""
    cfg = settings or get_settings()
    pii = redactor or get_pii_redactor()
    level = getattr(logging, cfg.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=stream or sys.stdout,
        level=level,
        force=True,
    )

    if _HAS_STRUCTLOG and structlog is not None:
        structlog.configure(
            processors=[
                structlog.contextvars.merge_contextvars,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
                _add_gcp_trace_and_severity(cfg),
                _pii_redaction_processor(pii),
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(level),
            logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stdout),
            cache_logger_on_first_use=False,
        )


def get_logger(
    name: str = "scopeguard",
    *,
    settings: ScopeGuardSettings | None = None,
    redactor: PIIRedactor | None = None,
    stream: TextIO | None = None,
) -> Any:
    """Returns a structured JSON logger bound to ``name`` with PII redaction active."""
    cfg = settings or get_settings()
    pii = redactor or get_pii_redactor()
    if _HAS_STRUCTLOG and structlog is not None and stream is None:
        return structlog.get_logger(name)
    return _FallbackJSONLogger(name=name, redactor=pii, settings=cfg, stream=stream)
