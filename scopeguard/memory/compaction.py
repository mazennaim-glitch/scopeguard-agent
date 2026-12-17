"""Context bloat management: ADK EventsCompactionConfig, ContextCacheConfig & sliding window.

Provides both native Google ADK history compaction / Gemini context caching builders
and a deterministic token-budget sliding-window compactor used for offline verification
and pre-storage memory summarization.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings


def estimate_token_count(text: str) -> int:
    """Fast heuristic token estimator (~4 chars per token) for compaction triggers."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


@dataclass(frozen=True)
class CompactionResult:
    """Result returned by :class:`SlidingWindowHistoryCompactor`."""

    was_compacted: bool
    original_turns: int
    retained_turns: int
    estimated_tokens_before: int
    estimated_tokens_after: int
    summary_text: str | None
    compacted_history: list[dict[str, str]]


class SlidingWindowHistoryCompactor:
    """Token-budget sliding-window history compactor with overlap preservation.

    When conversation history exceeds ``max_tokens`` or ``max_turns``, older turns are
    distilled into a concise governance summary while preserving the newest
    ``retain_recent_turns`` verbatim so active negotiation context is never lost.
    """

    def __init__(
        self,
        *,
        max_tokens: int = 2000,
        retain_recent_turns: int = 4,
    ) -> None:
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        if retain_recent_turns < 1:
            raise ValueError("retain_recent_turns must be >= 1")
        self.max_tokens = max_tokens
        self.retain_recent_turns = retain_recent_turns

    def compact(self, turns: list[dict[str, str]]) -> CompactionResult:
        """Compacts conversation turns if they breach the configured token budget."""
        tokens_before = sum(estimate_token_count(t.get("content", "")) for t in turns)
        if tokens_before <= self.max_tokens or len(turns) <= self.retain_recent_turns:
            return CompactionResult(
                was_compacted=False,
                original_turns=len(turns),
                retained_turns=len(turns),
                estimated_tokens_before=tokens_before,
                estimated_tokens_after=tokens_before,
                summary_text=None,
                compacted_history=list(turns),
            )

        older = turns[: -self.retain_recent_turns]
        recent = turns[-self.retain_recent_turns :]

        bullet_lines = []
        for turn in older:
            role = turn.get("role", "unknown").upper()
            snippet = " ".join(turn.get("content", "").split())[:140]
            bullet_lines.append(f"- [{role}] {snippet}")

        summary = (
            f"Compacted summary of {len(older)} earlier turns:\n"
            + "\n".join(bullet_lines)
        )
        compacted = [{"role": "system_summary", "content": summary}, *recent]
        tokens_after = sum(
            estimate_token_count(t.get("content", "")) for t in compacted
        )
        return CompactionResult(
            was_compacted=True,
            original_turns=len(turns),
            retained_turns=len(compacted),
            estimated_tokens_before=tokens_before,
            estimated_tokens_after=tokens_after,
            summary_text=summary,
            compacted_history=compacted,
        )


def build_adk_compaction_config(
    settings: ScopeGuardSettings | None = None,
) -> Any:
    """Builds an ADK ``EventsCompactionConfig`` combining sliding-window & token triggers."""
    from google.adk.apps.app import EventsCompactionConfig  # type: ignore[import-untyped]

    cfg = settings or get_settings()
    return EventsCompactionConfig(
        compaction_interval=cfg.compaction_interval,
        overlap_size=cfg.compaction_overlap_size,
        token_threshold=cfg.compaction_token_threshold,
        event_retention_size=cfg.compaction_event_retention_size,
    )


def build_adk_context_cache_config(
    settings: ScopeGuardSettings | None = None,
) -> Any:
    """Builds an ADK ``ContextCacheConfig`` to cache repeated SOW constitution prompts."""
    from google.adk.agents.context_cache_config import (  # type: ignore[import-untyped]
        ContextCacheConfig,
    )

    cfg = settings or get_settings()
    return ContextCacheConfig(
        min_tokens=1024,
        ttl_seconds=cfg.context_cache_ttl_seconds,
        cache_intervals=10,
    )
