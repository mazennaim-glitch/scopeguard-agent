"""Unified ADK BasePlugin for ScopeGuard observability, guardrails, and async memory.

Implements all lifecycle hooks on top of ``google.adk.plugins.base_plugin.BasePlugin``:
- ``on_user_message_callback``: Prompt-injection guardrail (Model Armor + local rules).
- ``before_tool_callback``: Explicit **Intent** structured JSON log + OTel span start.
- ``after_tool_callback``: Explicit **Outcome** structured JSON log correlated via
  ``intent_id`` + latency measurement + OTel span completion.
- ``on_tool_error_callback``: Guided error recovery payload instead of crashing.
- ``after_run_callback``: Non-blocking asynchronous background memory consolidation.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.memory.async_memory import AsyncMemoryConsolidator, get_memory_consolidator
from scopeguard.observability.logging import get_logger
from scopeguard.observability.pii_redaction import PIIRedactor, get_pii_redactor
from scopeguard.observability.tracing import get_tracer
from scopeguard.plugins.guardrails import PolicyGuardrailEngine

try:
    from google.adk.plugins.base_plugin import BasePlugin as _ADKBasePlugin  # type: ignore[import-untyped]
except ImportError:

    class _ADKBasePlugin:  # type: ignore[no-redef]
        """Minimal BasePlugin shim enabling offline unit testing without google-adk."""

        def __init__(self, name: str) -> None:
            self.name = name


class ScopeGovernancePlugin(_ADKBasePlugin):
    """Application-wide ADK plugin enforcing guardrails, Intent->Outcome logs, and tracing."""

    def __init__(
        self,
        *,
        name: str = "scope_governance_plugin",
        settings: ScopeGuardSettings | None = None,
        guardrails: PolicyGuardrailEngine | None = None,
        redactor: PIIRedactor | None = None,
        memory_consolidator: AsyncMemoryConsolidator | None = None,
        logger: Any | None = None,
    ) -> None:
        super().__init__(name=name)
        self._settings = settings or get_settings()
        self._redactor = redactor or get_pii_redactor()
        self._guardrails = guardrails or PolicyGuardrailEngine(
            settings=self._settings, redactor=self._redactor
        )
        self._memory_consolidator = memory_consolidator or get_memory_consolidator(
            self._settings
        )
        self._logger = logger or get_logger(
            "scopeguard.plugin", settings=self._settings, redactor=self._redactor
        )
        self._tracer = get_tracer("scopeguard.plugin")
        self._inflight_intents: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _extract_text(content: Any) -> str:
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        parts = getattr(content, "parts", None) or []
        return " ".join(
            str(getattr(part, "text", ""))
            for part in parts
            if getattr(part, "text", None)
        ).strip()

    @staticmethod
    def _build_blocked_content(message: str) -> Any:
        try:
            from google.genai import types  # type: ignore[import-untyped]

            return types.Content(role="model", parts=[types.Part(text=message)])
        except ImportError:
            return {"role": "model", "text": message}

    async def on_user_message_callback(
        self,
        *,
        invocation_context: Any,
        user_message: Any,
    ) -> Any | None:
        """Runs input safety guardrails and logs redacted user intent."""
        raw_text = self._extract_text(user_message)
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", "unknown-session")

        with self._tracer.start_as_current_span(
            "scopeguard.guardrail.input_check",
            attributes={"session.id": session_id},
        ):
            decision = self._guardrails.check_user_input(raw_text)
            self._logger.info(
                "user_message_guardrail_evaluated",
                session_id=session_id,
                allowed=decision.allowed,
                guardrail_source=decision.source,
                violations=decision.violations,
            )
            if not decision.allowed:
                return self._build_blocked_content(
                    "Request blocked by ScopeGuard security policy "
                    f"({', '.join(decision.violations)}). Please submit a standard "
                    "scope or Change Order question without policy-override directives."
                )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        """Captures explicit tool **Intent** before execution with PII-redacted args."""
        tool_name = getattr(tool, "name", str(tool))
        call_key = (
            getattr(tool_context, "function_call_id", None)
            or f"{tool_name}:{uuid.uuid4().hex[:8]}"
        )
        intent_id = f"INT-{uuid.uuid4().hex[:10].upper()}"
        session = getattr(tool_context, "session", None)
        session_id = getattr(session, "id", "unknown-session")
        agent_name = getattr(tool_context, "agent_name", "unknown-agent")

        self._inflight_intents[call_key] = {
            "intent_id": intent_id,
            "tool_name": tool_name,
            "started_at": time.perf_counter(),
            "session_id": session_id,
            "agent_name": agent_name,
        }

        with self._tracer.start_as_current_span(
            f"scopeguard.tool.intent.{tool_name}",
            attributes={
                "intent.id": intent_id,
                "tool.name": tool_name,
                "agent.name": agent_name,
            },
        ):
            self._logger.info(
                "agent_tool_intent",
                intent_id=intent_id,
                session_id=session_id,
                agent_name=agent_name,
                tool_name=tool_name,
                intended_action=f"invoke:{tool_name}",
                tool_args=self._redactor.redact_payload(tool_args),
            )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Captures explicit tool **Outcome** correlated to its prior Intent record."""
        tool_name = getattr(tool, "name", str(tool))
        call_key = getattr(tool_context, "function_call_id", None)
        intent_meta = self._inflight_intents.pop(call_key, None) if call_key else None
        if intent_meta is None:
            # Match most recent entry for tool_name if function_call_id was absent.
            for k, v in list(self._inflight_intents.items()):
                if v.get("tool_name") == tool_name:
                    intent_meta = self._inflight_intents.pop(k)
                    break

        intent_id = (
            intent_meta["intent_id"]
            if intent_meta
            else f"INT-UNCORRELATED-{uuid.uuid4().hex[:6]}"
        )
        duration_ms = (
            round((time.perf_counter() - intent_meta["started_at"]) * 1000, 2)
            if intent_meta
            else 0.0
        )
        actual_status = (
            result.get("status", "unknown") if isinstance(result, dict) else "completed"
        )

        with self._tracer.start_as_current_span(
            f"scopeguard.tool.outcome.{tool_name}",
            attributes={
                "intent.id": intent_id,
                "tool.name": tool_name,
                "tool.status": str(actual_status),
                "tool.duration_ms": duration_ms,
            },
        ):
            self._logger.info(
                "agent_tool_outcome",
                intent_id=intent_id,
                session_id=intent_meta["session_id"] if intent_meta else "unknown-session",
                agent_name=intent_meta["agent_name"] if intent_meta else "unknown-agent",
                tool_name=tool_name,
                actual_status=actual_status,
                duration_ms=duration_ms,
                outcome_summary=self._redactor.redact_payload(result),
            )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Converts unexpected tool exceptions into guided recovery payloads for the LLM."""
        tool_name = getattr(tool, "name", str(tool))
        self._logger.error(
            "agent_tool_error",
            tool_name=tool_name,
            error_type=type(error).__name__,
            error_message=self._redactor.redact_text(str(error)),
            tool_args=self._redactor.redact_payload(tool_args),
        )
        return {
            "status": "error",
            "error_code": "UNEXPECTED_TOOL_EXECUTION_ERROR",
            "message": f"Tool '{tool_name}' encountered {type(error).__name__}: {error}",
            "recovery_instructions": (
                "Verify all required parameters match the tool schema and retry once. "
                "If referencing an SOW ID, call list_active_synthetic_sows first."
            ),
            "suggested_next_tool": "list_active_synthetic_sows",
        }

    async def after_run_callback(
        self, *, invocation_context: Any
    ) -> None:
        """Schedules non-blocking background memory consolidation after each run."""
        session = getattr(invocation_context, "session", None)
        if session is None:
            return
        session_id = getattr(session, "id", "unknown-session")
        user_id = getattr(session, "user_id", "unknown-user")
        state = getattr(session, "state", {}) or {}
        sow_id = state.get("active_sow_id")
        summary_parts = []
        if "clause_analysis" in state:
            summary_parts.append(f"ClauseAnalysis={state['clause_analysis']}")
        if "change_order_draft" in state:
            summary_parts.append(f"ChangeOrderDraft={state['change_order_draft']}")
        if not summary_parts:
            summary_parts.append(f"Completed governance turn for session {session_id}")

        self._memory_consolidator.schedule_consolidation(
            session_id=session_id,
            user_id=user_id,
            sow_id=str(sow_id) if sow_id else None,
            raw_summary=" | ".join(summary_parts),
            metadata={"app_name": self._settings.app_name, "backend": self._settings.backend},
            adk_session=session,
        )

    async def close(self) -> None:
        """Flushes pending async memory consolidation tasks on graceful shutdown."""
        await self._memory_consolidator.flush()
