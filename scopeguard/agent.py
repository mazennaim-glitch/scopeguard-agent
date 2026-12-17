"""ScopeGuard Multi-Agent Architecture implemented in Google ADK.

Topology (Hybrid Coordinator + Parallel Analysis + Sequential Governance):

    scope_governance_coordinator (LlmAgent, Gemini Flash)
      ├── Tool: list_active_synthetic_sows
      └── Sub-Agent: scope_governance_workflow (SequentialAgent)
            ├── Stage 1: change_request_analysis_fanout (ParallelAgent)
            │     ├── contract_clause_analyst (LlmAgent, Gemini Pro)
            │     └── financial_schedule_estimator (LlmAgent, Gemini Flash)
            └── Stage 2: change_order_governance_pipeline (SequentialAgent)
                  ├── change_order_drafter (LlmAgent, Gemini Pro)
                  ├── governance_self_eval_reviewer (LlmAgent, Gemini Pro)
                  └── change_order_issuer (LlmAgent, Gemini Flash + HITL ToolConfirmation)

Wrapped in an ADK ``App`` with:
- ``ScopeGovernancePlugin`` (Guardrails, Intent->Outcome JSON logs, OTel spans, Async Memory)
- ``EventsCompactionConfig`` (Sliding-window & token-threshold history compaction)
- ``ContextCacheConfig`` (Gemini prompt context caching)
- ``ResumabilityConfig(is_resumable=True)`` (Required for pausing/resuming HITL tool confirmations)
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.apps.app import App, ResumabilityConfig
from google.adk.tools import FunctionTool

from scopeguard.config.model_routing import ModelRouter, ModelTier
from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.memory.compaction import (
    build_adk_compaction_config,
    build_adk_context_cache_config,
)
from scopeguard.observability.logging import configure_structured_logging, get_logger
from scopeguard.observability.tracing import configure_tracing
from scopeguard.plugins.governance_plugin import ScopeGovernancePlugin
from scopeguard.prompts import (
    CHANGE_ORDER_DRAFTER_INSTRUCTION,
    CHANGE_ORDER_ISSUER_INSTRUCTION,
    CLAUSE_ANALYST_INSTRUCTION,
    COORDINATOR_INSTRUCTION,
    FINANCIAL_ESTIMATOR_INSTRUCTION,
    SELF_EVAL_REVIEWER_INSTRUCTION,
)
from scopeguard.schemas import (
    ChangeOrderDraftOutput,
    ClauseAnalysisOutput,
    ComplianceSelfEvalOutput,
    FinancialImpactOutput,
)
from scopeguard.tools.governance_tools import (
    calculate_change_order_financial_impact,
    issue_binding_change_order,
    list_active_synthetic_sows,
    record_out_of_scope_decision,
    search_sow_clauses_and_amendments,
    validate_change_order_compliance_rules,
)


def build_scope_governance_app(
    settings: ScopeGuardSettings | None = None,
) -> tuple[App, LlmAgent]:
    """Constructs the complete ScopeGuard ADK App and root coordinator agent."""
    cfg = settings or get_settings()
    configure_tracing(cfg)
    configure_structured_logging(cfg)
    logger = get_logger("scopeguard.agent", settings=cfg)

    router = ModelRouter(cfg)
    logger.info(
        "scopeguard_model_routing_initialized",
        backend=cfg.backend,
        routing_table=router.routing_table(),
    )

    # Stage 1 (Parallel Fan-Out): Clause Reasoning (Pro) || Financial Estimation (Flash)
    contract_clause_analyst = LlmAgent(
        name="contract_clause_analyst",
        model=router.model_for(ModelTier.COMPLEX_REASONING),
        description=(
            "Retrieves synthetic SOW clauses and prior Change Orders to classify "
            "incoming scope requests with exact clause citations."
        ),
        instruction=CLAUSE_ANALYST_INSTRUCTION,
        tools=[
            FunctionTool(list_active_synthetic_sows),
            FunctionTool(search_sow_clauses_and_amendments),
        ],
        output_schema=ClauseAnalysisOutput,
        output_key="clause_analysis",
    )

    financial_schedule_estimator = LlmAgent(
        name="financial_schedule_estimator",
        model=router.model_for(ModelTier.STRUCTURED_CALCULATION),
        description=(
            "Calculates incremental synthetic engineering cost, client fee delta, "
            "milestone schedule slip, and required HITL approval tier."
        ),
        instruction=FINANCIAL_ESTIMATOR_INSTRUCTION,
        tools=[FunctionTool(calculate_change_order_financial_impact)],
        output_schema=FinancialImpactOutput,
        output_key="financial_impact",
    )

    change_request_analysis_fanout = ParallelAgent(
        name="change_request_analysis_fanout",
        description=(
            "Runs SOW clause boundary analysis and financial/schedule estimation in parallel."
        ),
        sub_agents=[contract_clause_analyst, financial_schedule_estimator],
    )

    # Stage 2 (Sequential Governance): Draft (Pro) -> Self-Eval (Pro) -> HITL Issuer (Flash)
    change_order_drafter = LlmAgent(
        name="change_order_drafter",
        model=router.model_for(ModelTier.COMPLEX_REASONING),
        description=(
            "Drafts a structured Change Order proposal and a client-safe executive response "
            "enforcing the commercial privacy wall."
        ),
        instruction=CHANGE_ORDER_DRAFTER_INSTRUCTION,
        output_schema=ChangeOrderDraftOutput,
        output_key="change_order_draft",
    )

    governance_self_eval_reviewer = LlmAgent(
        name="governance_self_eval_reviewer",
        model=router.model_for(ModelTier.SELF_EVAL_REVIEW),
        description=(
            "Independently audits Change Order drafts for clause-citation accuracy, "
            "commercial-privacy compliance, and zero unredacted PII."
        ),
        instruction=SELF_EVAL_REVIEWER_INSTRUCTION,
        tools=[FunctionTool(validate_change_order_compliance_rules)],
        output_schema=ComplianceSelfEvalOutput,
        output_key="compliance_self_eval",
    )

    change_order_issuer = LlmAgent(
        name="change_order_issuer",
        model=router.model_for(ModelTier.TOOL_EXECUTION),
        description=(
            "Issues approved Change Orders behind a mandatory Human-in-the-Loop "
            "confirmation hook or logs out-of-scope rejections."
        ),
        instruction=CHANGE_ORDER_ISSUER_INSTRUCTION,
        tools=[
            # Explicit HITL stop requiring human confirmation before persistent write.
            FunctionTool(issue_binding_change_order, require_confirmation=True),
            FunctionTool(record_out_of_scope_decision),
        ],
    )

    change_order_governance_pipeline = SequentialAgent(
        name="change_order_governance_pipeline",
        description=(
            "Sequentially drafts, self-evaluates, and executes Change Orders behind HITL."
        ),
        sub_agents=[
            change_order_drafter,
            governance_self_eval_reviewer,
            change_order_issuer,
        ],
    )

    scope_governance_workflow = SequentialAgent(
        name="scope_governance_workflow",
        description=(
            "End-to-end scope triage workflow combining parallel clause/cost analysis "
            "with sequential drafting, self-eval compliance review, and HITL issuance."
        ),
        sub_agents=[
            change_request_analysis_fanout,
            change_order_governance_pipeline,
        ],
    )

    coordinator = LlmAgent(
        name="scope_governance_coordinator",
        model=router.model_for(ModelTier.FAST_ROUTING),
        description=(
            "Executive coordinator that triages SOW lookups directly and delegates "
            "scope change requests to the multi-agent governance workflow."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[FunctionTool(list_active_synthetic_sows)],
        sub_agents=[scope_governance_workflow],
    )

    governance_plugin = ScopeGovernancePlugin(settings=cfg)

    adk_app = App(
        name=cfg.app_name,
        root_agent=coordinator,
        plugins=[governance_plugin],
        events_compaction_config=build_adk_compaction_config(cfg),
        context_cache_config=build_adk_context_cache_config(cfg),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return adk_app, coordinator


# Top-level ADK CLI discovery symbols (`adk web`, `adk run`, `adk eval`, `adk deploy`).
app, root_agent = build_scope_governance_app()
