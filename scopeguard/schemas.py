"""Strict Pydantic v2 JSON schemas for all ScopeGuard tools and sub-agent outputs.

Every schema enforces ``extra="forbid"`` and explicit numeric/string constraints so
LLM tool arguments and structured inter-agent handoffs are strictly validated.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ScopeClassification(StrEnum):
    """Contractual scope verdict categories for an incoming client request."""

    IN_SCOPE = "IN_SCOPE"
    ZERO_DOLLAR_CR = "ZERO_DOLLAR_CR"
    PAID_CR = "PAID_CR"
    OUT_OF_SCOPE_REJECT = "OUT_OF_SCOPE_REJECT"


class ApprovalTier(StrEnum):
    """Human-in-the-Loop governance tier derived from financial and schedule impact."""

    DELIVERY_LEAD = "DELIVERY_LEAD"
    ENGAGEMENT_MANAGER = "ENGAGEMENT_MANAGER"
    EXECUTIVE_SPONSOR = "EXECUTIVE_SPONSOR"


class RoleEffortInput(BaseModel):
    """Estimated incremental engineering hours for a specific synthetic role."""

    model_config = ConfigDict(extra="forbid")

    role: Literal[
        "solution_architect",
        "data_engineer",
        "ml_engineer",
        "delivery_manager",
        "qa_automation_engineer",
    ] = Field(description="Contracted synthetic consulting role from the rate card.")
    hours: float = Field(
        ge=0.0,
        le=2000.0,
        description="Estimated incremental effort in billable hours (0 to 2000).",
    )


class ToolErrorResponse(BaseModel):
    """Guided error payload returned to the LLM instead of raising unhandled exceptions."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    error_code: str = Field(description="Machine-readable error identifier.")
    message: str = Field(description="Human-readable explanation of what failed.")
    recovery_instructions: str = Field(
        description="Actionable step-by-step guidance telling the LLM how to recover."
    )
    suggested_next_tool: str | None = Field(
        default=None,
        description="Optional name of the tool the LLM should call next to fix the issue.",
    )


class SOWSummaryItem(BaseModel):
    """Concise metadata for a synthetic Statement of Work stored in the repository."""

    model_config = ConfigDict(extra="forbid")

    sow_id: str
    client_name: str
    project_name: str
    contract_type: str
    total_budget_usd: float
    start_date: str
    end_date: str


class ListSOWsOutput(BaseModel):
    """Validated output for ``list_active_synthetic_sows``."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    total_sows: int = Field(ge=0)
    sows: list[SOWSummaryItem]


class MatchedClause(BaseModel):
    """Single SOW clause retrieved from the persistent vector/search store."""

    model_config = ConfigDict(extra="forbid")

    clause_id: str
    section: str
    title: str
    text: str
    relevance_score: float = Field(ge=0.0, le=1.0)


class PriorChangeOrderItem(BaseModel):
    """Historical Change Order persisted for a given SOW."""

    model_config = ConfigDict(extra="forbid")

    change_order_id: str
    classification: str
    summary: str
    cost_delta_usd: float
    schedule_slip_days: int
    status: str


class SearchSOWClausesInput(BaseModel):
    """Strict input schema for ``search_sow_clauses_and_amendments``."""

    model_config = ConfigDict(extra="forbid")

    sow_id: str = Field(
        min_length=3,
        max_length=40,
        description="Target synthetic SOW identifier (e.g., 'SOW-2026-NW01').",
    )
    query: str = Field(
        min_length=3,
        max_length=500,
        description="Natural-language description of the client request or clause topic.",
    )
    top_k: int = Field(
        default=4,
        ge=1,
        le=10,
        description="Maximum number of ranked SOW clauses to return (1 to 10).",
    )


class SearchSOWClausesOutput(BaseModel):
    """Validated output for ``search_sow_clauses_and_amendments``."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    sow_id: str
    client_name: str
    project_name: str
    retrieval_backend: str
    matched_clauses: list[MatchedClause]
    prior_change_orders: list[PriorChangeOrderItem]


class FinancialImpactInput(BaseModel):
    """Strict input schema for ``calculate_change_order_financial_impact``."""

    model_config = ConfigDict(extra="forbid")

    sow_id: str = Field(min_length=3, max_length=40)
    role_efforts: list[RoleEffortInput] = Field(
        min_length=1,
        max_length=10,
        description="List of role-level incremental hours required for the request.",
    )
    schedule_slip_days: int = Field(
        default=0,
        ge=0,
        le=180,
        description="Estimated calendar-day slip to the final SOW milestone.",
    )
    is_zero_dollar_swap: bool = Field(
        default=False,
        description="True when trading an equivalent unstarted deliverable at $0 fee delta.",
    )


class FinancialImpactOutput(BaseModel):
    """Validated output for ``calculate_change_order_financial_impact``.

    NOTE: ``internal_cost_usd`` and ``internal_margin_pct`` are strictly internal-only
    and must NEVER be copied into client-facing communication.
    """

    status: Literal["success"] = "success"
    sow_id: str
    total_hours: float = Field(ge=0.0)
    client_price_delta_usd: float = Field(ge=0.0)
    internal_cost_usd: float = Field(ge=0.0)
    internal_margin_pct: float = Field(ge=0.0, le=100.0)
    schedule_slip_days: int = Field(ge=0)
    required_approval_tier: ApprovalTier
    approval_rationale: str


class ComplianceValidationInput(BaseModel):
    """Strict input schema for ``validate_change_order_compliance_rules``."""

    model_config = ConfigDict(extra="forbid")

    sow_id: str = Field(min_length=3, max_length=40)
    classification: ScopeClassification
    cited_clause_ids: list[str] = Field(min_length=1, max_length=10)
    client_price_delta_usd: float = Field(ge=0.0)
    schedule_slip_days: int = Field(ge=0, le=180)
    client_facing_message: str = Field(
        min_length=20,
        max_length=4000,
        description="Draft response intended for the external client.",
    )


class ComplianceValidationOutput(BaseModel):
    """Validated deterministic compliance verdict."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    approved: bool
    required_approval_tier: ApprovalTier
    violations: list[str] = Field(default_factory=list)
    verified_clause_ids: list[str] = Field(default_factory=list)


class IssueChangeOrderInput(BaseModel):
    """Strict input schema for HITL-gated ``issue_binding_change_order``."""

    model_config = ConfigDict(extra="forbid")

    sow_id: str = Field(min_length=3, max_length=40)
    title: str = Field(min_length=5, max_length=140)
    classification: ScopeClassification
    cited_clause_ids: list[str] = Field(min_length=1, max_length=10)
    client_price_delta_usd: float = Field(ge=0.0)
    schedule_slip_days: int = Field(ge=0, le=180)
    client_facing_summary: str = Field(min_length=20, max_length=2000)
    compliance_passed: bool = Field(
        description="Must be True from validate_change_order_compliance_rules before issuing."
    )


class IssueChangeOrderOutput(BaseModel):
    """Validated output when a binding Change Order is issued or paused for HITL."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["pending_human_confirmation", "issued", "rejected_by_human"]
    change_order_id: str | None = None
    sow_id: str
    required_approval_tier: ApprovalTier
    message: str


class RecordOutOfScopeInput(BaseModel):
    """Strict input schema for ``record_out_of_scope_decision``."""

    model_config = ConfigDict(extra="forbid")

    sow_id: str = Field(min_length=3, max_length=40)
    request_summary: str = Field(min_length=10, max_length=1000)
    cited_clause_ids: list[str] = Field(min_length=1, max_length=10)
    diplomatic_rationale: str = Field(min_length=20, max_length=2000)


class RecordOutOfScopeOutput(BaseModel):
    """Validated output for ``record_out_of_scope_decision``."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["recorded"] = "recorded"
    decision_id: str
    sow_id: str
    message: str


# Structured ADK sub-agent output schemas for deterministic inter-agent handoffs.


class ClauseAnalysisOutput(BaseModel):
    """Structured output contract produced by ``contract_clause_analyst``."""

    sow_id: str
    classification: ScopeClassification
    cited_clause_ids: list[str] = Field(min_length=1)
    boundary_reasoning: str
    recommended_next_step: str


class ChangeOrderDraftOutput(BaseModel):
    """Structured output contract produced by ``change_order_drafter``."""

    sow_id: str
    title: str
    classification: ScopeClassification
    cited_clause_ids: list[str] = Field(min_length=1)
    client_price_delta_usd: float = Field(ge=0.0)
    schedule_slip_days: int = Field(ge=0)
    required_approval_tier: ApprovalTier
    client_facing_response: str
    internal_governance_note: str


class ComplianceSelfEvalOutput(BaseModel):
    """Structured output contract produced by ``governance_self_eval_reviewer``."""

    approved: bool
    citation_accuracy_score: float = Field(ge=0.0, le=1.0)
    commercial_privacy_passed: bool
    pii_safety_passed: bool
    findings: list[str] = Field(default_factory=list)
    required_approval_tier: ApprovalTier
