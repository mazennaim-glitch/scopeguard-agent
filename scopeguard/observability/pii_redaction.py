"""Active PII redaction pipeline for logs, traces, and persistent memory storage.

Supports Google Cloud Sensitive Data Protection (Cloud DLP ``deidentify_content``)
when running in Vertex/GCP mode, paired with a deterministic regex/Luhn fallback
so zero raw PII can ever leak in local development or offline CI environments.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]\d{3,4}\b"
)
_CC_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_API_KEY_RE = re.compile(r"\b(?:AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9]{20,})\b")

# Cloud DLP info types inspected when running against Google Cloud DLP API.
DEFAULT_DLP_INFO_TYPES: tuple[str, ...] = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
    "CREDIT_CARD_NUMBER",
    "PERSON_NAME",
)


def _passes_luhn(digits: str) -> bool:
    """Validates candidate payment card numbers using the Luhn checksum."""
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _redact_credit_cards(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _passes_luhn(digits):
            return "[REDACTED_CREDIT_CARD]"
        return raw

    return _CC_RE.sub(_replace, text)


class PIIRedactor:
    """Redacts sensitive PII and secrets from text and nested JSON payloads.

    Uses Google Cloud DLP in GCP mode when enabled, always reinforced by deterministic
    local scrubbing so secrets, emails, phone numbers, SSNs, and card numbers are
    never written to structured logs or persisted memory stores.
    """

    def __init__(
        self,
        settings: ScopeGuardSettings | None = None,
        dlp_client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if self._dlp_client is not None:
            return self._dlp_client
        if not self._settings.is_vertex_mode or not self._settings.gcp_project_id:
            return None
        try:
            from google.cloud import dlp_v2  # type: ignore[import-untyped]

            self._dlp_client = dlp_v2.DlpServiceClient()
            return self._dlp_client
        except ImportError:
            return None

    def _redact_with_cloud_dlp(self, text: str) -> str | None:
        client = self._get_dlp_client()
        if client is None or not self._settings.gcp_project_id:
            return None
        parent = f"projects/{self._settings.gcp_project_id}/locations/global"
        inspect_config = {
            "info_types": [{"name": t} for t in DEFAULT_DLP_INFO_TYPES],
        }
        deidentify_config: dict[str, Any] = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        try:
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return str(response.item.value)
        except Exception:
            # Fail safe to deterministic local scrubbing rather than crashing or leaking.
            return None

    @staticmethod
    def redact_local(text: str) -> str:
        """Deterministic offline PII and credential scrubber."""
        scrubbed = _API_KEY_RE.sub("[REDACTED_SECRET]", text)
        scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
        scrubbed = _SSN_RE.sub("[REDACTED_SSN]", scrubbed)
        scrubbed = _redact_credit_cards(scrubbed)
        scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
        return scrubbed

    def redact_text(self, text: str) -> str:
        """Scrubs PII from a string using Cloud DLP (when configured) plus local rules."""
        if not text:
            return text
        dlp_result = self._redact_with_cloud_dlp(text)
        candidate = dlp_result if dlp_result is not None else text
        return self.redact_local(candidate)

    def redact_payload(self, value: Any) -> Any:
        """Recursively scrubs PII across dicts, lists, tuples, and strings."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {k: self.redact_payload(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_payload(item) for item in value)
        return value

    def contains_pii(self, text: str) -> bool:
        """Returns True if deterministic scrubbing detects PII or credentials in text."""
        return self.redact_local(text) != text


@lru_cache(maxsize=1)
def get_pii_redactor() -> PIIRedactor:
    """Returns the process-wide PIIRedactor instance."""
    return PIIRedactor()
