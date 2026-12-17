"""Typed runtime settings for ScopeGuard supporting dual-mode local and Vertex AI execution."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

BackendMode = Literal["local", "vertex"]
TraceExporterMode = Literal["console", "gcp", "otlp", "memory", "none"]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOW_DATA_PATH = PROJECT_ROOT / "data" / "synthetic_sows.json"


@dataclass(frozen=True)
class ScopeGuardSettings:
    """Centralized, immutable configuration loaded from environment variables.

    Zero secrets are stored here directly; sensitive credentials are resolved lazily
    through :class:`scopeguard.config.secrets.SecretProvider`.
    """

    app_name: str = "scopeguard"
    backend: BackendMode = "local"
    gcp_project_id: str | None = None
    gcp_location: str = "us-central1"
    use_vertexai: bool = False

    # Strategic model routing defaults
    fast_model: str = "gemini-3.6-flash"
    reasoning_model: str = "gemini-3.1-pro-preview"

    # Persistence & retrieval
    sow_data_path: Path = DEFAULT_SOW_DATA_PATH
    sqlite_db_path: Path = PROJECT_ROOT / ".scopeguard_data" / "scopeguard.db"
    session_db_url: str = "sqlite+aiosqlite:///.scopeguard_data/adk_sessions.db"
    vertex_agent_engine_id: str | None = None
    vertex_search_datastore_id: str | None = None

    # History compaction & context caching
    compaction_interval: int = 4
    compaction_overlap_size: int = 1
    compaction_token_threshold: int = 12000
    compaction_event_retention_size: int = 6
    context_cache_ttl_seconds: int = 1800

    # Guardrails & secrets
    model_armor_template_id: str | None = None
    gemini_api_key_secret_name: str = "scopeguard-gemini-api-key"  # noqa: S105

    # Observability
    log_level: str = "INFO"
    trace_exporter: TraceExporterMode = "console"
    otlp_endpoint: str | None = None

    @property
    def is_vertex_mode(self) -> bool:
        """Returns True when configured for Google Cloud / Vertex AI managed services."""
        return self.backend == "vertex" and bool(self.gcp_project_id)


@lru_cache(maxsize=1)
def get_settings() -> ScopeGuardSettings:
    """Loads and caches ScopeGuard runtime settings from environment variables."""
    backend_raw = os.getenv("SCOPEGUARD_BACKEND", "local").strip().lower()
    backend: BackendMode = "vertex" if backend_raw == "vertex" else "local"

    exporter_raw = os.getenv("SCOPEGUARD_TRACE_EXPORTER", "console").strip().lower()
    valid_exporters: tuple[TraceExporterMode, ...] = (
        "console",
        "gcp",
        "otlp",
        "memory",
        "none",
    )
    trace_exporter: TraceExporterMode = (
        exporter_raw  # type: ignore[assignment]
        if exporter_raw in valid_exporters
        else "console"
    )

    sqlite_path_raw = os.getenv("SCOPEGUARD_SQLITE_DB_PATH")
    sqlite_path = (
        Path(sqlite_path_raw)
        if sqlite_path_raw
        else PROJECT_ROOT / ".scopeguard_data" / "scopeguard.db"
    )

    sow_path_raw = os.getenv("SCOPEGUARD_SOW_DATA_PATH")
    sow_path = Path(sow_path_raw) if sow_path_raw else DEFAULT_SOW_DATA_PATH

    return ScopeGuardSettings(
        backend=backend,
        gcp_project_id=os.getenv("GOOGLE_CLOUD_PROJECT") or None,
        gcp_location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"),
        use_vertexai=os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").strip().upper()
        == "TRUE",
        fast_model=os.getenv("SCOPEGUARD_FAST_MODEL", "gemini-2.5-flash"),
        reasoning_model=os.getenv("SCOPEGUARD_REASONING_MODEL", "gemini-2.5-pro"),
        sow_data_path=sow_path,
        sqlite_db_path=sqlite_path,
        session_db_url=os.getenv(
            "SCOPEGUARD_SESSION_DB_URL",
            f"sqlite+aiosqlite:///{sqlite_path.parent / 'adk_sessions.db'}",
        ),
        vertex_agent_engine_id=os.getenv("VERTEX_AGENT_ENGINE_ID") or None,
        vertex_search_datastore_id=os.getenv("VERTEX_SEARCH_DATASTORE_ID") or None,
        model_armor_template_id=os.getenv("MODEL_ARMOR_TEMPLATE_ID") or None,
        gemini_api_key_secret_name=os.getenv(
            "GEMINI_API_KEY_SECRET_NAME", "scopeguard-gemini-api-key"
        ),
        log_level=os.getenv("SCOPEGUARD_LOG_LEVEL", "INFO").upper(),
        trace_exporter=trace_exporter,
        otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
    )
