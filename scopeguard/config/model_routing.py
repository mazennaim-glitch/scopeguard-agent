"""Strategic Model Routing for ScopeGuard multi-agent workloads.

Routes latency-sensitive, deterministic, or high-throughput tasks to Gemini Flash
while reserving Gemini Pro for deep contractual analysis, Change Order drafting,
and independent governance self-evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from scopeguard.config.settings import ScopeGuardSettings, get_settings


class ModelTier(StrEnum):
    """Logical capability tiers mapped to concrete Gemini models."""

    FAST_ROUTING = "fast_routing"
    STRUCTURED_CALCULATION = "structured_calculation"
    TOOL_EXECUTION = "tool_execution"
    MEMORY_SUMMARIZATION = "memory_summarization"
    COMPLEX_REASONING = "complex_reasoning"
    SELF_EVAL_REVIEW = "self_eval_review"


@dataclass(frozen=True)
class ModelRouteDecision:
    """Explicit routing record returned by :class:`ModelRouter` for auditability."""

    tier: ModelTier
    model_name: str
    rationale: str


class ModelRouter:
    """Selects the optimal Gemini model per sub-agent role and task complexity."""

    _PRO_TIERS: frozenset[ModelTier] = frozenset(
        {
            ModelTier.COMPLEX_REASONING,
            ModelTier.SELF_EVAL_REVIEW,
        }
    )

    _RATIONALES: dict[ModelTier, str] = {
        ModelTier.FAST_ROUTING: (
            "Low-latency user triage, intent routing, and session handoff."
        ),
        ModelTier.STRUCTURED_CALCULATION: (
            "Deterministic tool invocation for rate-card and timeline math."
        ),
        ModelTier.TOOL_EXECUTION: (
            "Bounded Change Order issuance after prior reasoning and HITL approval."
        ),
        ModelTier.MEMORY_SUMMARIZATION: (
            "Cost-efficient background history compaction and episodic consolidation."
        ),
        ModelTier.COMPLEX_REASONING: (
            "Multi-clause contractual boundary analysis and diplomatic CO drafting."
        ),
        ModelTier.SELF_EVAL_REVIEW: (
            "Independent policy verification, citation audit, and commercial-leakage check."
        ),
    }

    def __init__(self, settings: ScopeGuardSettings | None = None) -> None:
        self._settings = settings or get_settings()

    def route(self, tier: ModelTier) -> ModelRouteDecision:
        """Resolves a logical capability tier to a concrete Gemini model identifier."""
        model_name = (
            self._settings.reasoning_model
            if tier in self._PRO_TIERS
            else self._settings.fast_model
        )
        return ModelRouteDecision(
            tier=tier,
            model_name=model_name,
            rationale=self._RATIONALES[tier],
        )

    def model_for(self, tier: ModelTier) -> str:
        """Returns only the resolved model name string for ADK LlmAgent configuration."""
        return self.route(tier).model_name

    def routing_table(self) -> dict[str, dict[str, str]]:
        """Exports the full routing matrix for structured startup logging and diagnostics."""
        return {
            tier.value: {
                "model": self.model_for(tier),
                "rationale": self._RATIONALES[tier],
            }
            for tier in ModelTier
        }
