"""Secure secret management backed by Google Cloud Secret Manager.

Never hardcode API keys, database passwords, or tokens in source control.
All sensitive credentials are resolved from Google Cloud Secret Manager
(`projects/{project_id}/secrets/{secret_id}/versions/{version}`) with an
explicit environment-variable fallback for offline local development and CI.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any


class SecretResolutionError(RuntimeError):
    """Raised when a required secret cannot be resolved securely."""


class SecretManagerClient:
    """Retrieves runtime secrets from Google Cloud Secret Manager.

    Secret values are cached in memory per process and are never written to
    logs, traces, or session state.
    """

    def __init__(
        self,
        project_id: str | None = None,
        client: Any | None = None,
    ) -> None:
        self._project_id = project_id or os.getenv("GOOGLE_CLOUD_PROJECT", "")
        self._client = client

    def _get_gcp_client(self) -> Any:
        """Lazily instantiates the Google Cloud Secret Manager gRPC client."""
        if self._client is not None:
            return self._client
        from google.cloud import secretmanager  # type: ignore[import-untyped]

        self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_id: str,
        *,
        version: str = "latest",
        env_fallback: str | None = None,
        required: bool = False,
    ) -> str | None:
        """Fetches a secret from Secret Manager or an optional local env var.

        Args:
            secret_id: The Secret Manager secret identifier (not the secret value).
            version: Secret version alias or numeric version (default: "latest").
            env_fallback: Environment variable name checked only when Secret
                Manager is unavailable or unconfigured in local development.
            required: If True, raises SecretResolutionError when no secret value
                can be resolved.

        Returns:
            The resolved secret string, or None when optional and unavailable.
        """
        if self._project_id and secret_id:
            try:
                client = self._get_gcp_client()
                resource_name = (
                    f"projects/{self._project_id}/secrets/{secret_id}/versions/{version}"
                )
                response = client.access_secret_version(request={"name": resource_name})
                payload = response.payload.data.decode("utf-8").strip()
                if payload:
                    return payload
            except Exception:
                # Fall through to explicit local-dev environment variable if permitted.
                pass

        if env_fallback:
            env_value = os.getenv(env_fallback)
            if env_value:
                return env_value.strip()

        if required:
            raise SecretResolutionError(
                f"Unable to resolve required secret '{secret_id}' from Google Cloud "
                f"Secret Manager (project='{self._project_id or 'UNSET'}') or env "
                f"fallback '{env_fallback or 'NONE'}'. Provision the secret via "
                "Terraform (`terraform/main.tf`) and grant "
                "`roles/secretmanager.secretAccessor` to the runtime service account."
            )
        return None


@lru_cache(maxsize=4)
def get_secret_manager_client(project_id: str = "") -> SecretManagerClient:
    """Returns a cached SecretManagerClient instance for the given GCP project."""
    return SecretManagerClient(project_id=project_id or None)
