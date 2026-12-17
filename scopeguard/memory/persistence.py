"""Dual-mode ADK Session & Memory Service factories (Vertex AI prod + local SQLite dev)."""

from __future__ import annotations

from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings


def create_session_service(settings: ScopeGuardSettings | None = None) -> Any:
    """Creates the ADK SessionService matching the configured backend mode.

    - ``vertex`` mode: connects to ``VertexAiSessionService`` backed by Vertex AI
      Agent Engine managed persistent sessions.
    - ``local`` mode: connects to ``DatabaseSessionService`` backed by local SQLite
      (persisting conversational session state across restarts).
    """
    cfg = settings or get_settings()
    if cfg.is_vertex_mode and cfg.vertex_agent_engine_id:
        from google.adk.sessions import VertexAiSessionService  # type: ignore[import-untyped]

        return VertexAiSessionService(
            project=cfg.gcp_project_id,
            location=cfg.gcp_location,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    from google.adk.sessions import DatabaseSessionService  # type: ignore[import-untyped]

    cfg.sqlite_db_path.parent.mkdir(parents=True, exist_ok=True)
    return DatabaseSessionService(db_url=cfg.session_db_url)


def create_memory_service(settings: ScopeGuardSettings | None = None) -> Any:
    """Creates the ADK MemoryService matching the configured backend mode.

    - ``vertex`` mode: connects to ``VertexAiMemoryBankService`` for managed semantic
      long-term memory consolidation and retrieval.
    - ``local`` mode: returns ``InMemoryMemoryService`` paired with our durable SQLite
      :class:`scopeguard.memory.async_memory.AsyncMemoryConsolidator`.
    """
    cfg = settings or get_settings()
    if cfg.is_vertex_mode and cfg.vertex_agent_engine_id:
        from google.adk.memory import VertexAiMemoryBankService  # type: ignore[import-untyped]

        return VertexAiMemoryBankService(
            project=cfg.gcp_project_id,
            location=cfg.gcp_location,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService  # type: ignore[import-untyped]

    return InMemoryMemoryService()
