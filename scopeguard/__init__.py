"""ScopeGuard: Synthetic Enterprise Scope & Change Request Governance Multi-Agent System."""

from __future__ import annotations

from typing import Any

__all__ = ["app", "root_agent"]


def __getattr__(name: str) -> Any:
    """Lazy-exposes ADK ``app`` and ``root_agent`` without breaking offline imports."""
    if name in {"app", "root_agent"}:
        from scopeguard import agent as _agent

        return getattr(_agent, name)
    raise AttributeError(f"module 'scopeguard' has no attribute {name!r}")
