"""Active PII/PHI redaction pipeline using Google Cloud DLP with regex fallback.

This module enforces HIPAA Safe Harbor-style de-identification across all
logging, tracing, and persistent memory/session storage pipelines. When
`enable_cloud_dlp=True` and a valid `project_id` is configured, text is scrubbed
through the Google Cloud Sensitive Data Protection (Cloud DLP) API; deterministic
regex scrubbing always runs as defense-in-depth and offline fallback.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

# Standard Cloud DLP infoTypes covering healthcare PHI and direct identifiers.
DEFAULT_DLP_INFO_TYPES: tuple[str, ...] = (
    "PERSON_NAME",
    "DATE_OF_BIRTH",
    "US_SOCIAL_SECURITY_NUMBER",
    "PHONE_NUMBER",
    "EMAIL_ADDRESS",
    "MEDICAL_RECORD_NUMBER",
    "STREET_ADDRESS",
    "US_HEALTHCARE_NPI",
)

# Ordered deterministic HIPAA Safe Harbor patterns (run as defense-in-depth).
_PHI_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "US_SOCIAL_SECURITY_NUMBER",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "MEDICAL_RECORD_NUMBER",
        re.compile(r"\b(?:MRN|Medical\s+Record\s*(?:Number|No\.?|#))[\s:#-]*[A-Z0-9-]{4,16}\b", re.IGNORECASE),
        "[REDACTED_MRN]",
    ),
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "PHONE_NUMBER",
        re.compile(r"(?<!\w)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"),
        "[REDACTED_PHONE]",
    ),
    (
        "DATE_OF_BIRTH",
        re.compile(
            r"\b(?:DOB|Date\s+of\s+Birth|Born)[\s:,-]*(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})\b",
            re.IGNORECASE,
        ),
        "[REDACTED_DOB]",
    ),
    (
        "PERSON_NAME",
        re.compile(
            r"\b((?:Patient(?:\s+Name)?|Name|Subject)\s*:\s*)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b"
        ),
        r"\1[REDACTED_NAME]",
    ),
    (
        "STREET_ADDRESS",
        re.compile(
            r"\b\d{1,5}\s+[A-Z][a-zA-Z0-9.\s]{2,35}\s(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Lane|Ln\.?|Way)\b"
        ),
        "[REDACTED_ADDRESS]",
    ),
)

_SENSITIVE_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "patient_name",
        "full_name",
        "ssn",
        "social_security_number",
        "mrn",
        "medical_record_number",
        "dob",
        "date_of_birth",
        "email",
        "phone",
        "phone_number",
        "address",
        "street_address",
    }
)


@dataclass(frozen=True)
class PhiRedactionResult:
    """Structured output returned by `PhiRedactor.redact_text`."""

    redacted_text: str
    redacted_types: list[str] = field(default_factory=list)
    redaction_count: int = 0
    engine_used: str = "regex_safe_harbor"


class PhiRedactor:
    """Scrubs direct PHI/PII identifiers before logging, tracing, or persistence."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enable_cloud_dlp: bool | None = None,
        dlp_client: Any | None = None,
    ) -> None:
        self._project_id = project_id or os.getenv("GOOGLE_CLOUD_PROJECT", "")
        if enable_cloud_dlp is None:
            enable_cloud_dlp = (
                os.getenv("TRIALMATCH_ENABLE_CLOUD_DLP", "FALSE").upper() == "TRUE"
            )
        self._enable_cloud_dlp = enable_cloud_dlp
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any:
        if self._dlp_client is not None:
            return self._dlp_client
        from google.cloud import dlp_v2  # type: ignore[import-untyped]

        self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _redact_with_cloud_dlp(self, text: str) -> tuple[str, list[str], int] | None:
        """Attempts de-identification via Google Cloud DLP API."""
        if not (self._enable_cloud_dlp and self._project_id and text.strip()):
            return None
        try:
            client = self._get_dlp_client()
            parent = f"projects/{self._project_id}/locations/global"
            inspect_config = {
                "info_types": [{"name": t} for t in DEFAULT_DLP_INFO_TYPES],
                "min_likelihood": "POSSIBLE",
            }
            deidentify_config = {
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
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            redacted = response.item.value
            found_types: list[str] = []
            count = 0
            for summary in getattr(response.overview, "transformation_summaries", []):
                info_type_name = getattr(getattr(summary, "info_type", None), "name", "")
                if info_type_name:
                    found_types.append(info_type_name)
                for res in getattr(summary, "results", []):
                    count += int(getattr(res, "count", 0))
            return redacted, sorted(set(found_types)), count
        except Exception:
            # Fail safely into deterministic regex defense-in-depth redaction.
            return None

    def redact_text(self, text: str) -> PhiRedactionResult:
        """Redacts direct PHI/PII from a free-text string.

        Args:
            text: Raw input text (e.g., synthetic clinical note, log message, or
                memory summary).

        Returns:
            PhiRedactionResult with scrubbed text, detected entity categories,
            total redaction count, and engine provenance.
        """
        if not text:
            return PhiRedactionResult(redacted_text="")

        engine_used = "regex_safe_harbor"
        detected_types: set[str] = set()
        total_count = 0
        working = text

        dlp_outcome = self._redact_with_cloud_dlp(working)
        if dlp_outcome is not None:
            working, dlp_types, dlp_count = dlp_outcome
            detected_types.update(dlp_types)
            total_count += dlp_count
            engine_used = "cloud_dlp+regex_safe_harbor"

        for entity_type, pattern, replacement in _PHI_PATTERNS:
            working, matches = pattern.subn(replacement, working)
            if matches > 0:
                detected_types.add(entity_type)
                total_count += matches

        return PhiRedactionResult(
            redacted_text=working,
            redacted_types=sorted(detected_types),
            redaction_count=total_count,
            engine_used=engine_used,
        )

    def redact_payload(self, payload: Any) -> Any:
        """Recursively scrubs PHI/PII across nested dicts, lists, and strings."""
        if isinstance(payload, str):
            return self.redact_text(payload).redacted_text
        if isinstance(payload, dict):
            sanitized: dict[str, Any] = {}
            for key, value in payload.items():
                key_lower = str(key).lower()
                sanitized[key] = (
                    f"[REDACTED_{key_lower.upper()}]"
                    if key_lower in _SENSITIVE_FIELD_NAMES and value not in (None, "")
                    else self.redact_payload(value)
                )
            return sanitized
        if isinstance(payload, list):
            return [self.redact_payload(item) for item in payload]
        if isinstance(payload, tuple):
            return tuple(self.redact_payload(item) for item in payload)
        return payload

    def contains_phi(self, text: str) -> bool:
        """Returns True if any direct PHI/PII pattern is detected in `text`."""
        return self.redact_text(text).redaction_count > 0
