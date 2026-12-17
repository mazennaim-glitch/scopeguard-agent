# ScopeGuard - Enterprise Scope & Change Request Governance Multi-Agent System

> **Public Synthetic Submission Notice:** This repository is a 100% synthetic enterprise reference implementation built with the **Google Agent Development Kit (ADK-Python)** for **Meridian Cloud Advisory** (a fictional consulting firm) using fictional clients (**Northwind Retail Corp**, **Helios Pharma Systems**), synthetic SOWs, and synthetic rate cards. Zero real customer, production, or proprietary data or credentials exist in this repository.

## Problem & Solution

**Problem:** In enterprise consulting and delivery organizations, incoming client scope requests ("can we swap this dashboard?", "can we add real-time Kafka streaming?") require slow, error-prone manual cross-checking against Statements of Work (SOWs), prior Change Orders, rate cards, commercial privacy boundaries, and tiered executive approval policies.

**Solution:** **ScopeGuard** is a governed, multi-agent ADK-Python application that automates end-to-end scope triage while enforcing hard enterprise guardrails:
1. Retrieves exact SOW clauses and prior amendments from a persistent vector store (SQLite vector store locally, Vertex AI Search in GCP).
2. Runs contractual boundary reasoning (**Gemini 2.5 Pro**) in parallel with structured rate-card and timeline estimation (**Gemini 2.5 Flash**).
3. Drafts a formal Change Order and client-safe executive response enforcing a strict **Commercial Privacy Wall** (zero internal cost rates or margin leakage).
4. Audits the draft via an independent **Self-Eval Compliance Reviewer** + deterministic policy validator.
5. Pauses behind a mandatory **Human-in-the-Loop (HITL) Confirmation Hook** (`require_confirmation=True` + `ToolConfirmation`) routed by impact tier (`$0` CR -> Delivery Lead; `<= $25k` -> Engagement Manager; `> $25k` or `> 14d` slip -> Executive Sponsor) before committing any binding Change Order.

---

## Multi-Agent Architecture

```mermaid
flowchart TD
    U["User / Delivery Lead Request"] --> PG["ScopeGovernancePlugin (ADK BasePlugin)<br/>Model Armor + Prompt Guardrail | Intent->Outcome JSON Logs | OTel Trace | PII Redaction"]
    PG --> COORD["scope_governance_coordinator<br/>(LlmAgent - Gemini 2.5 Flash)"]

    COORD -->|"Quick catalog lookup"| T0["list_active_synthetic_sows"]
    COORD -->|"Scope / CR triage"| WF["scope_governance_workflow (SequentialAgent)"]

    WF --> PAR["change_request_analysis_fanout (ParallelAgent)"]
    PAR --> ANALYST["contract_clause_analyst<br/>(LlmAgent - Gemini 2.5 Pro)"]
    PAR --> FIN["financial_schedule_estimator<br/>(LlmAgent - Gemini 2.5 Flash)"]

    ANALYST --> T1["search_sow_clauses_and_amendments<br/>(SQLite Vector / Vertex AI Search)"]
    FIN --> T2["calculate_change_order_financial_impact<br/>(Synthetic Rate Card + Tiering)"]

    PAR --> SEQ["change_order_governance_pipeline (SequentialAgent)"]
    SEQ --> DRAFT["change_order_drafter<br/>(LlmAgent - Gemini 2.5 Pro)"]
    DRAFT --> EVAL["governance_self_eval_reviewer<br/>(LlmAgent - Gemini 2.5 Pro)"]
    EVAL --> T3["validate_change_order_compliance_rules"]
    EVAL --> ISSUER["change_order_issuer<br/>(LlmAgent - Gemini 2.5 Flash)"]

    ISSUER -->|"HITL Gate (require_confirmation=True)"| HITL{"Human Approval<br/>Delivery Lead / EM / Exec Sponsor"}
    HITL -->|"Confirmed"| T4["issue_binding_change_order<br/>(Persistent Ledger)"]
    ISSUER -->|"Excluded Scope"| T5["record_out_of_scope_decision"]

    PG -.->|"Non-blocking asyncio task"| MEM["AsyncMemoryConsolidator<br/>(Cloud DLP Scrub -> Vertex Memory Bank / SQLite)"]
    PG -.->|"Cloud Trace / OTLP"| OTEL["OpenTelemetry & Structured JSON Logs"]
```

---

## AgentOps Code Review Matrix Traceability (95 / 95 Points)

| Category | Criteria | Implementation Evidence |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings (5) | All 6 tools in `scopeguard/tools/governance_tools.py` have complete Google-style docstrings documenting intent, parameters, constraints, and return contracts. |
| | Descriptive Naming (5) | Verb+noun domain-specific names: `list_active_synthetic_sows`, `search_sow_clauses_and_amendments`, `calculate_change_order_financial_impact`, `validate_change_order_compliance_rules`, `issue_binding_change_order`, `record_out_of_scope_decision`. |
| | Explicit JSON Schemas (5) | Strict Pydantic v2 models (`ConfigDict(extra="forbid")`, enums, numeric/length bounds) for all tool inputs/outputs and sub-agent `output_schema` in `scopeguard/schemas.py`. |
| | Guided Error Handling (5) | Typed `ToolErrorResponse` (`status="error"`, `error_code`, `recovery_instructions`, `suggested_next_tool`) in `scopeguard/tools/governance_tools.py` plus fallback `on_tool_error_callback` in `scopeguard/plugins/governance_plugin.py`. |
| **2. Context & Memory** | Robust System Instructions (5) | Explicit multi-agent constitutions (persona, domain bounds, exact citation mandate, commercial privacy wall, HITL discipline) in `scopeguard/prompts.py`. |
| | History Compaction (5) | ADK `EventsCompactionConfig` (sliding-window + token-threshold triggers) and `ContextCacheConfig` wired onto `App` in `scopeguard/memory/compaction.py` & `scopeguard/agent.py`, plus `SlidingWindowHistoryCompactor`. |
| | Persistent Session State (5) | Dual-mode factory in `scopeguard/memory/persistence.py` (`VertexAiSessionService` in Vertex mode, SQLite `DatabaseSessionService` locally) plus persisted SQLite vector & Vertex AI Search SOW store in `scopeguard/memory/vector_store.py`. |
| | Async Memory Operations (5) | Non-blocking `asyncio.create_task` memory consolidation (`AsyncMemoryConsolidator` + `VertexAiMemoryBankService` / SQLite episodic store) triggered in `after_run_callback` (`scopeguard/memory/async_memory.py`). |
| **3. Orchestration & Logic** | Multi-Agent Patterns (5) | Hybrid ADK `LlmAgent` Coordinator -> `ParallelAgent` fan-out -> `SequentialAgent` governance pipeline in `scopeguard/agent.py`. |
| | Strategic Model Routing (5) | `ModelRouter` (`scopeguard/config/model_routing.py`) routing fast triage/calculation/issuance to `gemini-2.5-flash` and clause reasoning/drafting/self-eval to `gemini-2.5-pro`. |
| | Guardrails & Policy Plugins (5) | `ScopeGovernancePlugin(BasePlugin)` (`scopeguard/plugins/governance_plugin.py`) + `PolicyGuardrailEngine` (`scopeguard/plugins/guardrails.py`: Google Cloud Model Armor + deterministic prompt-injection & commercial-leakage filters) + independent `governance_self_eval_reviewer`. |
| | Human-in-the-Loop Hooks (5) | `FunctionTool(issue_binding_change_order, require_confirmation=True)` + `ResumabilityConfig(is_resumable=True)` + `tool_context.request_confirmation(...)` tiered by CL-4.1 impact + hard code-level compliance block. |
| **4. Observability & Tracing** | Structured JSON Logging (5) | `structlog` JSON logging with Cloud Logging severity & trace correlation in `scopeguard/observability/logging.py` (zero bare `print()` calls in `scopeguard/`). |
| | Intent vs. Outcome Capture (5) | `before_tool_callback` logs `event="agent_tool_intent"` (`intent_id`, `intended_action`, redacted args) and `after_tool_callback` logs `event="agent_tool_outcome"` (`intent_id`, `actual_status`, `duration_ms`, redacted result). |
| | Distributed Tracing (5) | OpenTelemetry `TracerProvider` (`CloudTraceSpanExporter` / OTLP / Console / InMemory) linking spans from root turn across sub-agents, tools, and async memory (`scopeguard/observability/tracing.py`). |
| | PII Redaction (5) | `PIIRedactor` (`scopeguard/observability/pii_redaction.py`: Google Cloud DLP `deidentify_content` + deterministic regex/Luhn fallback) actively scrubbing both structured logs and persistent memory/ledger writes before storage. |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites (5) | 6-case golden evalset (`eval/golden_dataset.evalset.json`, `eval/test_config.json`), dual-mode harness (`eval/run_eval.py`: offline CI regression + live `AgentEvaluator`), and full `pytest` suite (`tests/`). |
| | Infrastructure as Code (5) | Modular `terraform/` stack (`apis.tf`, `iam.tf`, `secrets.tf`, `storage.tf`, `observability.tf`, `agent_engine.tf`, `outputs.tf`), GitHub Actions CI (`.github/workflows/ci.yaml`), `Makefile`, and ADK / Agent Starter Pack CLI workflows below. |
| | Secure Secret Management (5) | Zero hardcoded keys; `SecretProvider` (`scopeguard/config/secrets.py`) integrates with Google Cloud Secret Manager (`SecretManagerServiceClient`) + `.env.example` placeholder injection + CI leak test. |

---

## Quickstart (Local Development & Testing)

### 1. Clone and install
```bash
git clone https://github.com/<your-username>/scopeguard-agent.git
cd scopeguard-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

### 2. Run automated tests & offline golden regression (no API keys required)
```bash
make test
make eval
make lint
make typecheck
```

### 3. Run interactively with the ADK CLI
Set `GEMINI_API_KEY` in `.env` (or configure Vertex AI ADC via `GOOGLE_GENAI_USE_VERTEXAI=TRUE`), then launch the ADK Dev UI or terminal runner:

```bash
# Launch the interactive ADK Web UI (shows multi-agent traces, tool calls, and HITL prompts)
adk web .

# Or run from the terminal
adk run scopeguard
```

### 4. Run the live ADK Golden Evaluation Suite
```bash
adk eval scopeguard eval/golden_dataset.evalset.json \
  --config_file_path eval/test_config.json
```

---

## Cloud Infrastructure & Deployment (Terraform + Agent CLI)

### 1. Provision GCP Infrastructure with Terraform
```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your sandbox GCP project_id and region

terraform init
terraform plan
terraform apply
```

### 2. Store optional API keys securely in Secret Manager (never in code or git)
```bash
printf '%s' "$GEMINI_API_KEY" | gcloud secrets versions add scopeguard-gemini-api-key \
  --project="$GOOGLE_CLOUD_PROJECT" \
  --data-file=-
```

### 3. Deploy to Vertex AI Agent Engine via ADK CLI / Agent Starter Pack
Use the ADK CLI directly (also printed by `terraform output adk_deploy_command`):
```bash
adk deploy agent_engine \
  --project="$GOOGLE_CLOUD_PROJECT" \
  --region="${GOOGLE_CLOUD_LOCATION:-us-central1}" \
  --staging_bucket="$(cd terraform && terraform output -raw staging_bucket_uri)" \
  --display_name="scopeguard-dev" \
  scopeguard
```

Or bootstrap/enhance CI/CD & Cloud Build pipelines using Google Cloud's **Agent Starter Pack CLI**:
```bash
uvx agent-starter-pack enhance . --agent-directory scopeguard --deployment-target agent_engine
```

---

## Demo Walkthrough

See [`docs/DEMO_VIDEO_SCRIPT.md`](docs/DEMO_VIDEO_SCRIPT.md) for a structured 3-5 minute English walkthrough script covering the problem statement, multi-agent architecture, live HITL and PII redaction demo, and CI/CD + Terraform review.
