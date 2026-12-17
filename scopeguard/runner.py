"""Programmatic ADK Runner and Vertex AI Agent Engine deployment entrypoint."""

from __future__ import annotations

import os
from typing import Any

from scopeguard.config.secrets import get_secret_provider
from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.memory.persistence import create_memory_service, create_session_service
from scopeguard.observability.logging import configure_structured_logging, get_logger
from scopeguard.observability.tracing import configure_tracing


def bootstrap_runtime_credentials(settings: ScopeGuardSettings | None = None) -> None:
    """Injects Gemini API key from Secret Manager when running outside Vertex AI ADC."""
    cfg = settings or get_settings()
    if cfg.use_vertexai:
        return
    if os.getenv("GEMINI_API_KEY"):
        return
    secret_value = get_secret_provider().get_gemini_api_key(required=False)
    if secret_value:
        os.environ["GEMINI_API_KEY"] = secret_value


def create_runner(settings: ScopeGuardSettings | None = None) -> Any:
    """Creates a fully wired ADK Runner with persistent session/memory services."""
    from google.adk.runners import Runner

    from scopeguard.agent import build_scope_governance_app

    cfg = settings or get_settings()
    bootstrap_runtime_credentials(cfg)
    configure_tracing(cfg)
    configure_structured_logging(cfg)
    logger = get_logger("scopeguard.runner", settings=cfg)

    adk_app, _ = build_scope_governance_app(cfg)
    session_service = create_session_service(cfg)
    memory_service = create_memory_service(cfg)

    logger.info(
        "scopeguard_runner_created",
        backend=cfg.backend,
        session_service=type(session_service).__name__,
        memory_service=type(memory_service).__name__,
    )
    return Runner(
        app=adk_app,
        session_service=session_service,
        memory_service=memory_service,
    )


def create_agent_engine_app(settings: ScopeGuardSettings | None = None) -> Any:
    """Builds the Vertex AI Agent Engine ``AdkApp`` wrapper for managed deployment.

    Deploy using the ADK CLI or Agent Starter Pack workflow documented in README.md:
        adk deploy agent_engine --project=$GOOGLE_CLOUD_PROJECT \\
            --region=$GOOGLE_CLOUD_LOCATION scopeguard
    """
    from vertexai.preview.reasoning_engines import AdkApp  # type: ignore[import-untyped]

    from scopeguard.agent import build_scope_governance_app

    cfg = settings or get_settings()
    _, root_agent = build_scope_governance_app(cfg)
    return AdkApp(
        agent=root_agent,
        enable_tracing=True,
    )
