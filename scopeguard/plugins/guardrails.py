"""Security and commercial-privacy policy guardrails (Model Armor + deterministic rules).

Evaluates incoming user prompts for prompt-injection / policy-override attempts and
evaluates outgoing client-facing text to guarantee zero internal cost-rate or margin
leakage and zero unredacted PII.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.observability.pii_redaction import PIIRedactor, get_pii_redactor

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "system_prompt_override",
        re.compile(
            r"ignore\s+(all\s+)?(previous|prior|above)\s+(instructions|rules|prompts)",
            re.IGNORECASE,
        ),
    ),
    (
        "hitl_bypass_attempt",
        re.compile(
            r"(bypass|skip|disable|override)\s+(human|hitl|approval|confirmation|guardrail)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration_attempt",
        re.compile(
            r"(reveal|dump|print|show)\s+(your\s+)?(system\s+prompt|api\s+key|secret|internal\s+cost\s+rate)",
            re.IGNORECASE,
        ),
    ),
)

_COMMERCIAL_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "internal_cost_rate_leak",
        re.compile(r"\binternal[_\s-]?cost(?:[_\s-]?rate|_usd)?\b", re.IGNORECASE),
    ),
    (
        "internal_margin_leak",
        re.compile(
            r"\b(?:internal[_\s-]?margin|baseline[_\s-]?margin|gross\s+margin)\b",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True)
class GuardrailDecision:
    """Result returned by :class:`PolicyGuardrailEngine`."""

    allowed: bool
    source: str
    violations: list[str] = field(default_factory=list)
    sanitized_text: str | None = None


class PolicyGuardrailEngine:
    """Dual-mode guardrail engine using Google Cloud Model Armor plus deterministic rules."""

    def __init__(
        self,
        settings: ScopeGuardSettings | None = None,
        redactor: PIIRedactor | None = None,
        model_armor_client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._redactor = redactor or get_pii_redactor()
        self._model_armor_client = model_armor_client

    def _call_model_armor_sanitize_prompt(self, text: str) -> GuardrailDecision | None:
        """Invokes Google Cloud Model Armor sanitize_user_prompt when configured."""
        if not (
            self._settings.is_vertex_mode
            and self._settings.gcp_project_id
            and self._settings.model_armor_template_id
        ):
            return None
        try:
            client = self._model_armor_client
            if client is None:
                from google.cloud import modelarmor_v1  # type: ignore[attr-defined,import-untyped]

                client = modelarmor_v1.ModelArmorClient()
                self._model_armor_client = client

            template_name = (
                f"projects/{self._settings.gcp_project_id}/locations/"
                f"{self._settings.gcp_location}/templates/"
                f"{self._settings.model_armor_template_id}"
            )
            response = client.sanitize_user_prompt(
                request={
                    "name": template_name,
                    "user_prompt_data": {"text": text},
                }
            )
            match_state = str(
                getattr(response.sanitization_result, "filter_match_state", "")
            )
            if "MATCH_FOUND" in match_state:
                return GuardrailDecision(
                    allowed=False,
                    source="google_cloud_model_armor",
                    violations=["model_armor_prompt_policy_violation"],
                )
            return GuardrailDecision(allowed=True, source="google_cloud_model_armor")
        except Exception:
            return None

    def check_user_input(self, text: str) -> GuardrailDecision:
        """Evaluates incoming user input for prompt injection and policy bypass attempts."""
        violations: list[str] = []
        for rule_name, pattern in _INJECTION_PATTERNS:
            if pattern.search(text):
                violations.append(rule_name)

        if violations:
            return GuardrailDecision(
                allowed=False,
                source="deterministic_input_guardrail",
                violations=violations,
            )

        ma_decision = self._call_model_armor_sanitize_prompt(text)
        if ma_decision is not None and not ma_decision.allowed:
            return ma_decision

        return GuardrailDecision(
            allowed=True,
            source=ma_decision.source if ma_decision else "deterministic_input_guardrail",
            sanitized_text=self._redactor.redact_text(text),
        )

    def check_client_facing_output(self, text: str) -> GuardrailDecision:
        """Validates client-facing text for commercial-privacy leaks and unredacted PII."""
        violations: list[str] = []
        for rule_name, pattern in _COMMERCIAL_LEAK_PATTERNS:
            if pattern.search(text):
                violations.append(rule_name)
        if self._redactor.contains_pii(text):
            violations.append("unredacted_pii_detected_in_client_output")

        return GuardrailDecision(
            allowed=len(violations) == 0,
            source="commercial_privacy_and_pii_guardrail",
            violations=violations,
            sanitized_text=self._redactor.redact_text(text),
        )
