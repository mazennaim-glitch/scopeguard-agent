"""Secure secret management backed by Google Cloud Secret Manager with env fallback.

No API keys or credentials are hardcoded anywhere in this repository. In GCP/Vertex
deployments, secrets are fetched at runtime from Google Cloud Secret Manager using
Application Default Credentials (ADC) bound to a least-privilege service account.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Protocol

from scopeguard.config.settings import ScopeGuardSettings, get_settings


class SecretResolutionError(RuntimeError):
    """Raised when a required secret cannot be retrieved from any configured source."""


class SecretManagerClientProtocol(Protocol):
    """Minimal protocol matching google.cloud.secretmanager.SecretManagerServiceClient."""

    def access_secret_version(self, *, request: dict[str, str]) -> object:
        """Fetches a secret version payload by fully qualified resource name."""


class SecretProvider:
    """Retrieves secrets from Google Cloud Secret Manager with local env fallback."""

    def __init__(
        self,
        settings: ScopeGuardSettings | None = None,
        sm_client: SecretManagerClientProtocol | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._sm_client = sm_client
        self._cache: dict[str, str] = {}

    def _get_client(self) -> SecretManagerClientProtocol | None:
        if self._sm_client is not None:
            return self._sm_client
        if not self._settings.gcp_project_id:
            return None
        try:
            from google.cloud import secretmanager  # type: ignore[import-untyped]

            self._sm_client = secretmanager.SecretManagerServiceClient()
            return self._sm_client
        except ImportError:
            return None

    def get_secret(
        self,
        secret_name: str,
        *,
        env_fallback: str | None = None,
        version: str = "latest",
        required: bool = False,
    ) -> str | None:
        """Resolves a secret value without ever writing it to logs or disk.

        Lookup order:
        1. In-memory process cache.
        2. Google Cloud Secret Manager (when GCP_PROJECT_ID is set and SDK available).
        3. Named environment variable fallback (for local development & CI).

        Args:
            secret_name: Short name of the secret in Google Cloud Secret Manager.
            env_fallback: Optional environment variable name for local development.
            version: Secret Manager version alias or integer string (default ``latest``).
            required: If True, raises :class:`SecretResolutionError` when missing.

        Returns:
            The resolved secret string, or ``None`` if optional and unavailable.
        """
        cache_key = f"{secret_name}:{version}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        # 1. Try Google Cloud Secret Manager first in Vertex/GCP deployments.
        client = self._get_client()
        if client is not None and self._settings.gcp_project_id:
            resource_name = (
                f"projects/{self._settings.gcp_project_id}"
                f"/secrets/{secret_name}/versions/{version}"
            )
            try:
                response = client.access_secret_version(request={"name": resource_name})
                payload_bytes = response.payload.data  # type: ignore[attr-defined]
                value = str(payload_bytes.decode("utf-8")).strip()
                if value:
                    self._cache[cache_key] = value
                    return value
            except Exception as exc:
                logging.getLogger(__name__).debug("Secret Manager fallback for %s: %s", secret_name, type(exc).__name__)

        # 2. Local environment variable injection (never hardcoded).
        if env_fallback:
            env_value = os.getenv(env_fallback, "").strip()
            if env_value and not env_value.startswith("replace-with-"):
                self._cache[cache_key] = env_value
                return env_value

        if required:
            raise SecretResolutionError(
                f"Secret '{secret_name}' could not be resolved from Secret Manager "
                f"or environment variable '{env_fallback or 'N/A'}'."
            )
        return None

    def get_gemini_api_key(self, *, required: bool = False) -> str | None:
        """Convenience accessor for the Gemini API key when not using Vertex AI ADC."""
        return self.get_secret(
            self._settings.gemini_api_key_secret_name,
            env_fallback="GEMINI_API_KEY",
            required=required,
        )

    def clear_cache(self) -> None:
        """Clears cached secrets from memory (useful in tests and key rotation)."""
        self._cache.clear()


@lru_cache(maxsize=1)
def get_secret_provider() -> SecretProvider:
    """Returns the singleton SecretProvider instance."""
    return SecretProvider()
