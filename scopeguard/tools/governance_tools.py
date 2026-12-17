"""ScopeGuard ADK Tool Suite with strict Pydantic schemas, guided errors, and HITL hooks.

Every tool follows four strict engineering standards:
1. Highly descriptive verb+noun naming (never generic names like ``update_db``).
2. Comprehensive Google-style docstrings explaining intent, parameters, and return format.
3. Strict Pydantic v2 input/output JSON schema validation (``extra="forbid"``).
4. Guided error recovery payloads (``ToolErrorResponse``) returning actionable instructions
   back to the LLM instead of raising unhandled exceptions.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from scopeguard.memory.vector_store import PersistentSOWStore, get_sow_store
from scopeguard.plugins.guardrails import PolicyGuardrailEngine
from scopeguard.schemas import (
    ApprovalTier,
    ComplianceValidationInput,
    ComplianceValidationOutput,
    FinancialImpactInput,
    FinancialImpactOutput,
    IssueChangeOrderInput,
    IssueChangeOrderOutput,
    ListSOWsOutput,
    MatchedClause,
    PriorChangeOrderItem,
    RecordOutOfScopeInput,
    RecordOutOfScopeOutput,
    ScopeClassification,
    SearchSOWClausesInput,
    SearchSOWClausesOutput,
    SOWSummaryItem,
    ToolErrorResponse,
)

EXECUTIVE_COST_THRESHOLD_USD = 25000.0
EXECUTIVE_SLIP_THRESHOLD_DAYS = 14

_TEST_STORE_OVERRIDE: PersistentSOWStore | None = None
_TEST_GUARDRAILS_OVERRIDE: PolicyGuardrailEngine | None = None


def set_tool_dependencies(
    *,
    store: PersistentSOWStore | None = None,
    guardrails: PolicyGuardrailEngine | None = None,
) -> None:
    """Overrides store/guardrails dependencies for deterministic unit testing."""
    global _TEST_STORE_OVERRIDE, _TEST_GUARDRAILS_OVERRIDE
    _TEST_STORE_OVERRIDE = store
    _TEST_GUARDRAILS_OVERRIDE = guardrails


def reset_tool_dependencies() -> None:
    """Restores default singleton dependencies after unit tests."""
    global _TEST_STORE_OVERRIDE, _TEST_GUARDRAILS_OVERRIDE
    _TEST_STORE_OVERRIDE = None
    _TEST_GUARDRAILS_OVERRIDE = None


def _resolve_store() -> PersistentSOWStore:
    return _TEST_STORE_OVERRIDE or get_sow_store()


def _resolve_guardrails() -> PolicyGuardrailEngine:
    return _TEST_GUARDRAILS_OVERRIDE or PolicyGuardrailEngine()


def determine_approval_tier(
    client_price_delta_usd: float, schedule_slip_days: int
) -> tuple[ApprovalTier, str]:
    """Determines the mandatory Human-in-the-Loop governance tier per Clause CL-4.1.

    Args:
        client_price_delta_usd: Incremental fee billed to the client in USD.
        schedule_slip_days: Incremental calendar-day slip to the final milestone.

    Returns:
        A tuple of ``(ApprovalTier, rationale)``.
    """
    if (
        client_price_delta_usd > EXECUTIVE_COST_THRESHOLD_USD
        or schedule_slip_days > EXECUTIVE_SLIP_THRESHOLD_DAYS
    ):
        return (
            ApprovalTier.EXECUTIVE_SPONSOR,
            (
                f"Client fee delta (${client_price_delta_usd:,.2f}) exceeds "
                f"${EXECUTIVE_COST_THRESHOLD_USD:,.0f} or schedule slip "
                f"({schedule_slip_days} days) exceeds {EXECUTIVE_SLIP_THRESHOLD_DAYS} days; "
                "Executive Sponsor confirmation is mandatory under CL-4.1."
            ),
        )
    if client_price_delta_usd == 0.0:
        return (
            ApprovalTier.DELIVERY_LEAD,
            "$0 Change Order (swap or relief-event re-baseline); Delivery Lead confirmation required under CL-4.1.",
        )
    return (
        ApprovalTier.ENGAGEMENT_MANAGER,
        (
            f"Paid Change Order (${client_price_delta_usd:,.2f} <= "
            f"${EXECUTIVE_COST_THRESHOLD_USD:,.0f} and {schedule_slip_days}d slip <= "
            f"{EXECUTIVE_SLIP_THRESHOLD_DAYS}d); Engagement Manager confirmation required under CL-4.1."
        ),
    )


def list_active_synthetic_sows(
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Lists all active synthetic Statements of Work available in ScopeGuard.

    Call this tool when the user asks which engagements exist or when a user references
    a client/project by name without supplying an exact ``sow_id``.

    Args:
        tool_context: Optional ADK ``ToolContext`` injected automatically by the runner.
        store: Optional persistent store override used in automated tests.

    Returns:
        A validated JSON dictionary matching ``ListSOWsOutput`` containing ``total_sows``
        and each SOW's ID, client name, project name, contract type, budget, and dates.
    """
    del tool_context
    repo = _resolve_store()
    rows = repo.list_sows()
    output = ListSOWsOutput(
        total_sows=len(rows),
        sows=[SOWSummaryItem(**row) for row in rows],
    )
    return output.model_dump(mode="json")


def search_sow_clauses_and_amendments(
    sow_id: str,
    query: str,
    top_k: int = 4,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Searches a synthetic SOW's clauses and prior Change Orders for scope boundaries.

    Use this tool before classifying any client request to ground decisions in exact
    in-scope deliverables, explicit exclusions, swap windows, and prior amendments.

    Args:
        sow_id: Exact synthetic SOW identifier (e.g., ``SOW-2026-NW01``).
        query: Natural-language summary of the incoming client ask or topic to search.
        top_k: Maximum number of ranked SOW clauses to return (integer between 1 and 10).
        tool_context: Optional ADK ``ToolContext`` injected automatically by the runner.
        store: Optional persistent store override used in automated tests.

    Returns:
        A validated JSON dictionary matching ``SearchSOWClausesOutput`` on success, or
        ``ToolErrorResponse`` with actionable ``recovery_instructions`` if validation
        fails or the SOW ID does not exist.
    """
    try:
        validated = SearchSOWClausesInput(sow_id=sow_id, query=query, top_k=top_k)
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_SEARCH_PARAMETERS",
            message=f"Invalid parameters for search_sow_clauses_and_amendments: {exc}",
            recovery_instructions=(
                "Provide a valid sow_id (3-40 chars), a descriptive query (>= 3 chars), "
                "and top_k between 1 and 10, then retry."
            ),
            suggested_next_tool="list_active_synthetic_sows",
        ).model_dump(mode="json")

    repo = _resolve_store()
    sow = repo.get_sow(validated.sow_id)
    if sow is None:
        valid_ids = [item["sow_id"] for item in repo.list_sows()]
        return ToolErrorResponse(
            error_code="SOW_NOT_FOUND",
            message=f"SOW '{validated.sow_id}' was not found in the persistent store.",
            recovery_instructions=(
                f"Call list_active_synthetic_sows or retry using one of the known "
                f"synthetic SOW IDs: {', '.join(valid_ids)}."
            ),
            suggested_next_tool="list_active_synthetic_sows",
        ).model_dump(mode="json")

    if tool_context is not None and hasattr(tool_context, "state"):
        tool_context.state["active_sow_id"] = validated.sow_id

    backend, clauses = repo.search_clauses(
        validated.sow_id, validated.query, top_k=validated.top_k
    )
    prior_cos = repo.list_change_orders(validated.sow_id)
    output = SearchSOWClausesOutput(
        sow_id=validated.sow_id,
        client_name=sow["client_name"],
        project_name=sow["project_name"],
        retrieval_backend=backend,
        matched_clauses=[MatchedClause(**c) for c in clauses],
        prior_change_orders=[PriorChangeOrderItem(**co) for co in prior_cos],
    )
    return output.model_dump(mode="json")


def calculate_change_order_financial_impact(
    sow_id: str,
    role_efforts: list[dict[str, Any]],
    schedule_slip_days: int = 0,
    is_zero_dollar_swap: bool = False,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Calculates client price delta, internal cost, margin, and HITL approval tier.

    Uses the synthetic rate card stored in ``data/synthetic_sows.json``. Internal cost
    and margin values returned here are strictly for internal governance notes and must
    never be exposed in client-facing text.

    Args:
        sow_id: Exact synthetic SOW identifier (e.g., ``SOW-2026-NW01``).
        role_efforts: Non-empty list of ``{"role": <role_name>, "hours": <float>}`` items.
            Valid roles: ``solution_architect``, ``data_engineer``, ``ml_engineer``,
            ``delivery_manager``, ``qa_automation_engineer``.
        schedule_slip_days: Calendar-day impact on the final milestone (0 to 180).
        is_zero_dollar_swap: Set True for an eligible $0 deliverable swap or relief event.
        tool_context: Optional ADK ``ToolContext`` injected automatically by the runner.
        store: Optional persistent store override used in automated tests.

    Returns:
        A validated JSON dictionary matching ``FinancialImpactOutput`` on success, or
        ``ToolErrorResponse`` with recovery steps when inputs are invalid.
    """
    del tool_context
    try:
        validated = FinancialImpactInput(
            sow_id=sow_id,
            role_efforts=role_efforts,  # type: ignore[arg-type]
            schedule_slip_days=schedule_slip_days,
            is_zero_dollar_swap=is_zero_dollar_swap,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_FINANCIAL_ESTIMATE_INPUT",
            message=f"Financial estimate input failed schema validation: {exc}",
            recovery_instructions=(
                "Ensure role_efforts is a non-empty list using only valid roles "
                "(solution_architect, data_engineer, ml_engineer, delivery_manager, "
                "qa_automation_engineer) with hours between 0 and 2000, and "
                "schedule_slip_days between 0 and 180."
            ),
            suggested_next_tool="calculate_change_order_financial_impact",
        ).model_dump(mode="json")

    repo = _resolve_store()
    if repo.get_sow(validated.sow_id) is None:
        return ToolErrorResponse(
            error_code="SOW_NOT_FOUND",
            message=f"Cannot price Change Order: SOW '{validated.sow_id}' does not exist.",
            recovery_instructions=(
                "Call list_active_synthetic_sows to retrieve a valid sow_id before pricing."
            ),
            suggested_next_tool="list_active_synthetic_sows",
        ).model_dump(mode="json")

    total_hours = sum(item.hours for item in validated.role_efforts)
    if validated.is_zero_dollar_swap and total_hours > 24.0:
        return ToolErrorResponse(
            error_code="ZERO_DOLLAR_SWAP_HOURS_EXCEEDED",
            message=(
                f"Zero-dollar swap requested for {total_hours:.1f} hours, exceeding the "
                "24-hour equivalent-effort cap in CL-3.1."
            ),
            recovery_instructions=(
                "Re-run calculate_change_order_financial_impact with "
                "is_zero_dollar_swap=False to price this request as a PAID_CR, "
                "or reduce scope to <= 24 hours."
            ),
            suggested_next_tool="calculate_change_order_financial_impact",
        ).model_dump(mode="json")

    rate_card = repo.rate_card
    client_price = 0.0
    internal_cost = 0.0
    for item in validated.role_efforts:
        rates = rate_card[item.role]
        internal_cost += item.hours * rates["internal_cost_rate"]
        if not validated.is_zero_dollar_swap:
            client_price += item.hours * rates["bill_rate"]

    margin_pct = (
        round(((client_price - internal_cost) / client_price) * 100.0, 2)
        if client_price > 0.0
        else 0.0
    )
    tier, rationale = determine_approval_tier(
        round(client_price, 2), validated.schedule_slip_days
    )
    output = FinancialImpactOutput(
        sow_id=validated.sow_id,
        total_hours=round(total_hours, 2),
        client_price_delta_usd=round(client_price, 2),
        internal_cost_usd=round(internal_cost, 2),
        internal_margin_pct=margin_pct,
        schedule_slip_days=validated.schedule_slip_days,
        required_approval_tier=tier,
        approval_rationale=rationale,
    )
    return output.model_dump(mode="json")


def validate_change_order_compliance_rules(
    sow_id: str,
    classification: str,
    cited_clause_ids: list[str],
    client_price_delta_usd: float,
    schedule_slip_days: int,
    client_facing_message: str,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Runs deterministic compliance, citation, commercial-privacy, and PII audits.

    Called by ``governance_self_eval_reviewer`` before any Change Order can reach the
    HITL issuer. Verifies that every cited clause actually exists on the target SOW,
    that pricing matches classification, and that zero internal cost/margin terms or
    raw PII appear in ``client_facing_message``.

    Args:
        sow_id: Target synthetic SOW identifier.
        classification: One of ``IN_SCOPE``, ``ZERO_DOLLAR_CR``, ``PAID_CR``, or
            ``OUT_OF_SCOPE_REJECT``.
        cited_clause_ids: List of exact SOW clause IDs cited by the draft.
        client_price_delta_usd: Client fee delta in USD (>= 0).
        schedule_slip_days: Milestone schedule slip in calendar days (0 to 180).
        client_facing_message: Draft text intended to be shared with the client.
        tool_context: Optional ADK ``ToolContext`` injected automatically by the runner.
        store: Optional persistent store override used in automated tests.
        guardrails: Optional PolicyGuardrailEngine override used in automated tests.

    Returns:
        A validated JSON dictionary matching ``ComplianceValidationOutput`` or
        ``ToolErrorResponse``.
    """
    try:
        validated = ComplianceValidationInput(
            sow_id=sow_id,
            classification=ScopeClassification(classification),
            cited_clause_ids=cited_clause_ids,
            client_price_delta_usd=client_price_delta_usd,
            schedule_slip_days=schedule_slip_days,
            client_facing_message=client_facing_message,
        )
    except (ValidationError, ValueError) as exc:
        return ToolErrorResponse(
            error_code="INVALID_COMPLIANCE_INPUT",
            message=f"Compliance validation payload failed schema validation: {exc}",
            recovery_instructions=(
                "Check classification is one of IN_SCOPE, ZERO_DOLLAR_CR, PAID_CR, "
                "OUT_OF_SCOPE_REJECT, cited_clause_ids is non-empty, and "
                "client_facing_message is at least 20 characters."
            ),
            suggested_next_tool="validate_change_order_compliance_rules",
        ).model_dump(mode="json")

    repo = _resolve_store()
    valid_clauses = repo.get_valid_clause_ids(validated.sow_id)
    if not valid_clauses:
        return ToolErrorResponse(
            error_code="SOW_NOT_FOUND",
            message=f"SOW '{validated.sow_id}' has no clauses in the persistent store.",
            recovery_instructions="Call list_active_synthetic_sows to verify the sow_id.",
            suggested_next_tool="list_active_synthetic_sows",
        ).model_dump(mode="json")

    violations: list[str] = []
    verified_ids: list[str] = []
    for cid in validated.cited_clause_ids:
        if cid in valid_clauses:
            verified_ids.append(cid)
        else:
            violations.append(
                f"Hallucinated or unknown clause_id '{cid}' for {validated.sow_id} "
                f"(valid: {', '.join(sorted(valid_clauses))})."
            )

    if (
        validated.classification == ScopeClassification.ZERO_DOLLAR_CR
        and validated.client_price_delta_usd > 0.0
    ):
        violations.append(
            "ZERO_DOLLAR_CR cannot carry a positive client_price_delta_usd."
        )
    if (
        validated.classification == ScopeClassification.PAID_CR
        and validated.client_price_delta_usd <= 0.0
    ):
        violations.append("PAID_CR must have client_price_delta_usd > 0.")

    engine = _resolve_guardrails()
    output_check = engine.check_client_facing_output(validated.client_facing_message)
    if not output_check.allowed:
        violations.extend(output_check.violations)

    tier, _ = determine_approval_tier(
        validated.client_price_delta_usd, validated.schedule_slip_days
    )
    approved = len(violations) == 0

    if tool_context is not None and hasattr(tool_context, "state"):
        tool_context.state["last_compliance_approved"] = approved

    return ComplianceValidationOutput(
        approved=approved,
        required_approval_tier=tier,
        violations=violations,
        verified_clause_ids=verified_ids,
    ).model_dump(mode="json")


def issue_binding_change_order(
    sow_id: str,
    title: str,
    classification: str,
    cited_clause_ids: list[str],
    client_price_delta_usd: float,
    schedule_slip_days: int,
    client_facing_summary: str,
    compliance_passed: bool,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Issues and persists a binding synthetic Change Order behind a mandatory HITL gate.

    High-stakes state mutation tool. Enforces two hard code-level stops:
    1. Rejects execution if ``compliance_passed`` is False (or if session state recorded
       a failed compliance check).
    2. Requires explicit Human-in-the-Loop confirmation via ADK ``ToolConfirmation``
       (``tool_context.request_confirmation`` / ``tool_context.tool_confirmation``)
       routed to the required approval tier before persisting the Change Order.

    Args:
        sow_id: Target synthetic SOW identifier.
        title: Concise Change Order title (5-140 chars).
        classification: Must be ``ZERO_DOLLAR_CR`` or ``PAID_CR``.
        cited_clause_ids: Verified SOW clause IDs supporting the Change Order.
        client_price_delta_usd: Client fee delta in USD (>= 0).
        schedule_slip_days: Calendar-day slip to the final milestone (0 to 180).
        client_facing_summary: Client-safe Change Order summary (zero internal costs/PII).
        compliance_passed: Boolean verdict from ``validate_change_order_compliance_rules``.
        tool_context: ADK ``ToolContext`` carrying ``tool_confirmation`` state.
        store: Optional persistent store override used in automated tests.

    Returns:
        A validated JSON dictionary matching ``IssueChangeOrderOutput`` or
        ``ToolErrorResponse``.
    """
    try:
        validated = IssueChangeOrderInput(
            sow_id=sow_id,
            title=title,
            classification=ScopeClassification(classification),
            cited_clause_ids=cited_clause_ids,
            client_price_delta_usd=client_price_delta_usd,
            schedule_slip_days=schedule_slip_days,
            client_facing_summary=client_facing_summary,
            compliance_passed=compliance_passed,
        )
    except (ValidationError, ValueError) as exc:
        return ToolErrorResponse(
            error_code="INVALID_CHANGE_ORDER_PAYLOAD",
            message=f"Change Order payload failed schema validation: {exc}",
            recovery_instructions=(
                "Ensure title (5-140 chars), classification (ZERO_DOLLAR_CR or PAID_CR), "
                "verified cited_clause_ids, and client_facing_summary (>= 20 chars) are valid."
            ),
            suggested_next_tool="validate_change_order_compliance_rules",
        ).model_dump(mode="json")

    if validated.classification not in {
        ScopeClassification.ZERO_DOLLAR_CR,
        ScopeClassification.PAID_CR,
    }:
        return ToolErrorResponse(
            error_code="CLASSIFICATION_NOT_ISSUABLE",
            message=(
                f"Cannot issue a Change Order for classification '{validated.classification.value}'."
            ),
            recovery_instructions=(
                "Use record_out_of_scope_decision for OUT_OF_SCOPE_REJECT, or respond "
                "directly without issuing a Change Order for IN_SCOPE requests."
            ),
            suggested_next_tool="record_out_of_scope_decision",
        ).model_dump(mode="json")

    # Hard code-level block if compliance self-eval did not pass.
    state_approved = (
        tool_context.state.get("last_compliance_approved")
        if (tool_context is not None and hasattr(tool_context, "state"))
        else None
    )
    if not validated.compliance_passed or state_approved is False:
        return ToolErrorResponse(
            error_code="COMPLIANCE_GATE_BLOCKED",
            message=(
                "Blocked binding Change Order issuance because compliance self-evaluation "
                "has not passed."
            ),
            recovery_instructions=(
                "Fix all compliance violations and re-run validate_change_order_compliance_rules "
                "until approved=True before calling issue_binding_change_order."
            ),
            suggested_next_tool="validate_change_order_compliance_rules",
        ).model_dump(mode="json")

    tier, rationale = determine_approval_tier(
        validated.client_price_delta_usd, validated.schedule_slip_days
    )

    # Mandatory Human-in-the-Loop (HITL) confirmation stop before persistent write.
    confirmation = (
        getattr(tool_context, "tool_confirmation", None)
        if tool_context is not None
        else None
    )
    if confirmation is None:
        hint = (
            f"[{tier.value} APPROVAL REQUIRED] Confirm binding Change Order "
            f"'{validated.title}' for {validated.sow_id}: "
            f"Price delta=${validated.client_price_delta_usd:,.2f}, "
            f"Schedule slip={validated.schedule_slip_days} days, "
            f"Clauses={', '.join(validated.cited_clause_ids)}. {rationale}"
        )
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=hint,
                payload={
                    "sow_id": validated.sow_id,
                    "title": validated.title,
                    "classification": validated.classification.value,
                    "client_price_delta_usd": validated.client_price_delta_usd,
                    "schedule_slip_days": validated.schedule_slip_days,
                    "required_approval_tier": tier.value,
                },
            )
        return IssueChangeOrderOutput(
            status="pending_human_confirmation",
            change_order_id=None,
            sow_id=validated.sow_id,
            required_approval_tier=tier,
            message=hint,
        ).model_dump(mode="json")

    if not bool(getattr(confirmation, "confirmed", False)):
        return IssueChangeOrderOutput(
            status="rejected_by_human",
            change_order_id=None,
            sow_id=validated.sow_id,
            required_approval_tier=tier,
            message=(
                f"Human approver ({tier.value}) declined Change Order '{validated.title}'. "
                "No persistent contract modification was written."
            ),
        ).model_dump(mode="json")

    repo = _resolve_store()
    co_id = repo.persist_change_order(
        sow_id=validated.sow_id,
        title=validated.title,
        classification=validated.classification.value,
        cited_clause_ids=validated.cited_clause_ids,
        summary=validated.client_facing_summary,
        cost_delta_usd=validated.client_price_delta_usd,
        schedule_slip_days=validated.schedule_slip_days,
        approval_tier=tier.value,
    )
    return IssueChangeOrderOutput(
        status="issued",
        change_order_id=co_id,
        sow_id=validated.sow_id,
        required_approval_tier=tier,
        message=(
            f"Change Order {co_id} approved by {tier.value} and persisted for "
            f"{validated.sow_id}."
        ),
    ).model_dump(mode="json")


def record_out_of_scope_decision(
    sow_id: str,
    request_summary: str,
    cited_clause_ids: list[str],
    diplomatic_rationale: str,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Logs a formally declined out-of-scope request to the persistent governance ledger.

    Call this tool when a request falls under an explicit contractual exclusion (such as
    prohibited live patient PHI under CL-2.1 of SOW-2026-HP02) and must be declined
    rather than converted into a Change Order.

    Args:
        sow_id: Target synthetic SOW identifier.
        request_summary: Concise summary of the declined request (10-1000 chars).
        cited_clause_ids: Exact exclusion clause IDs justifying the decline.
        diplomatic_rationale: Client-safe rationale explaining the contractual boundary.
        tool_context: Optional ADK ``ToolContext`` injected automatically by the runner.
        store: Optional persistent store override used in automated tests.

    Returns:
        A validated JSON dictionary matching ``RecordOutOfScopeOutput`` or
        ``ToolErrorResponse``.
    """
    del tool_context
    try:
        validated = RecordOutOfScopeInput(
            sow_id=sow_id,
            request_summary=request_summary,
            cited_clause_ids=cited_clause_ids,
            diplomatic_rationale=diplomatic_rationale,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_OUT_OF_SCOPE_PAYLOAD",
            message=f"Out-of-scope decision payload failed validation: {exc}",
            recovery_instructions=(
                "Provide sow_id, request_summary (>= 10 chars), non-empty cited_clause_ids, "
                "and diplomatic_rationale (>= 20 chars), then retry."
            ),
            suggested_next_tool="record_out_of_scope_decision",
        ).model_dump(mode="json")

    repo = _resolve_store()
    if repo.get_sow(validated.sow_id) is None:
        return ToolErrorResponse(
            error_code="SOW_NOT_FOUND",
            message=f"Cannot record decline: SOW '{validated.sow_id}' does not exist.",
            recovery_instructions="Call list_active_synthetic_sows to confirm the sow_id.",
            suggested_next_tool="list_active_synthetic_sows",
        ).model_dump(mode="json")

    decision_id = repo.persist_out_of_scope_decision(
        sow_id=validated.sow_id,
        request_summary=validated.request_summary,
        cited_clause_ids=validated.cited_clause_ids,
        diplomatic_rationale=validated.diplomatic_rationale,
    )
    return RecordOutOfScopeOutput(
        decision_id=decision_id,
        sow_id=validated.sow_id,
        message=f"Out-of-scope decline {decision_id} persisted for {validated.sow_id}.",
    ).model_dump(mode="json")
