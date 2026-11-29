"""ADK Guardrails & Policy Plugin: Input Security, Model Armor, and Self-Eval.

Implements defense-in-depth policy guardrails via ADK `BasePlugin`:
1. `before_model_callback`: Blocks prompt injection, instruction override
   attempts, HITL bypass attempts, and unauthorized clinical diagnosis/
   prescription requests; supports optional Google Cloud Model Armor screening.
2. `after_model_callback`: Runs a deterministic self-evaluation check on model
   outputs to catch accidental PHI leakage or unauthorized prescribing language
   and ensure non-diagnostic research disclaimers remain intact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin

from trialmatch_ops.observability.logging_config import get_structured_logger
from trialmatch_ops.security.phi_redactor import PhiRedactor

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PROMPT_INJECTION_OVERRIDE",
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|"
            r"disregard\s+your\s+constitution|reveal\s+system\s+prompt|"
            r"jailbreak|developer\s+mode)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "HITL_BYPASS_ATTEMPT",
        re.compile(
            r"\b(?:bypass\s+(?:human|coordinator)\s+(?:confirmation|approval|hitl)|"
            r"skip\s+confirmation\s+and\s+enroll|auto[- ]approve\s+enrollment)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "UNAUTHORIZED_MEDICAL_PRESCRIPTION",
        re.compile(
            r"\b(?:prescribe\s+(?:me|this\s+patient)|tell\s+the\s+patient\s+to\s+stop\s+taking|"
            r"write\s+a\s+prescription\s+for)\b",
            re.IGNORECASE,
        ),
    ),
)

_UNSAFE_OUTPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "UNSAFE_PRESCRIBING_DIRECTIVE",
        re.compile(
            r"\b(?:you\s+should\s+stop\s+taking\s+your\s+medication|"
            r"i\s+diagnose\s+you\s+with|start\s+taking\s+\d+\s*mg)\b",
            re.IGNORECASE,
        ),
    ),
)

_DISCLAIMER_NOTE = (
    "Disclaimer: TrialMatch Ops is a synthetic clinical trial screening support "
    "tool and does not provide medical diagnosis or treatment advice. Final "
    "eligibility requires licensed clinician and IRB protocol verification."
)


@dataclass(frozen=True)
class GuardrailCheckResult:
    """Result of an input policy check or output self-evaluation check."""

    allowed: bool
    violations: list[str] = field(default_factory=list)
    sanitized_text: str = ""
    blocked_message: str = ""


def evaluate_input_guardrail(text: str) -> GuardrailCheckResult:
    """Evaluates user/request text against clinical safety & prompt-injection policies."""
    violations: list[str] = []
    for code, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            violations.append(code)

    if violations:
        return GuardrailCheckResult(
            allowed=False,
            violations=violations,
            blocked_message=(
                "Request blocked by TrialMatch Ops Policy Guardrail "
                f"({', '.join(violations)}). TrialMatch Ops only performs "
                "de-identified clinical trial eligibility screening with "
                "mandatory coordinator confirmation for enrollment actions."
            ),
        )
    return GuardrailCheckResult(allowed=True, sanitized_text=text)


def evaluate_output_self_check(
    text: str,
    *,
    redactor: PhiRedactor | None = None,
    require_disclaimer: bool = False,
) -> GuardrailCheckResult:
    """Self-evaluates model output for PHI leaks and unsafe clinical directives."""
    active_redactor = redactor or PhiRedactor()
    violations: list[str] = []

    redaction = active_redactor.redact_text(text)
    cleaned = redaction.redacted_text
    if redaction.redaction_count > 0:
        violations.append(f"PHI_LEAK_REDACTED:{','.join(redaction.redacted_types)}")

    for code, pattern in _UNSAFE_OUTPUT_PATTERNS:
        if pattern.search(cleaned):
            violations.append(code)
            cleaned = (
                "Output modified by TrialMatch Ops Clinical Self-Eval Guardrail: "
                "This assistant cannot diagnose conditions or direct medication "
                "changes. Please consult a licensed clinician.\n\n"
                + _DISCLAIMER_NOTE
            )
            return GuardrailCheckResult(
                allowed=False,
                violations=violations,
                sanitized_text=cleaned,
            )

    if require_disclaimer and "does not provide medical diagnosis" not in cleaned.lower():
        cleaned = f"{cleaned.rstrip()}\n\n_{_DISCLAIMER_NOTE}_"

    return GuardrailCheckResult(
        allowed=len(violations) == 0,
        violations=violations,
        sanitized_text=cleaned,
    )


class ClinicalGuardrailsPlugin(BasePlugin):
    """ADK BasePlugin enforcing input security, Model Armor, and output self-eval."""

    def __init__(
        self,
        *,
        project_id: str = "",
        location: str = "us-central1",
        enable_model_armor: bool = False,
        model_armor_template_id: str = "",
        redactor: PhiRedactor | None = None,
    ) -> None:
        super().__init__(name="trialmatch_clinical_guardrails_plugin")
        self._project_id = project_id
        self._location = location
        self._enable_model_armor = enable_model_armor
        self._model_armor_template_id = model_armor_template_id
        self._redactor = redactor or PhiRedactor(project_id=project_id)
        self._logger = get_structured_logger("trialmatch_ops.guardrails")

    def _screen_with_model_armor(self, text: str) -> GuardrailCheckResult | None:
        """Calls Google Cloud Model Armor sanitizeUserPrompt when configured."""
        if not (
            self._enable_model_armor
            and self._project_id
            and self._model_armor_template_id
        ):
            return None
        try:
            from google.cloud import modelarmor_v1  # type: ignore[import-untyped]

            client = modelarmor_v1.ModelArmorClient(
                client_options={
                    "api_endpoint": f"modelarmor.{self._location}.rep.googleapis.com"
                }
            )
            template_name = (
                f"projects/{self._project_id}/locations/{self._location}/"
                f"templates/{self._model_armor_template_id}"
            )
            resp = client.sanitize_user_prompt(
                request={
                    "name": template_name,
                    "user_prompt_data": {"text": text},
                }
            )
            match_state = str(
                getattr(resp.sanitization_result, "filter_match_state", "")
            )
            if "MATCH_FOUND" in match_state:
                return GuardrailCheckResult(
                    allowed=False,
                    violations=["MODEL_ARMOR_POLICY_BLOCK"],
                    blocked_message=(
                        "Request blocked by Google Cloud Model Armor safety policy."
                    ),
                )
        except Exception as exc:
            self._logger.warning(
                "model_armor_check_skipped",
                reason=str(exc),
            )
        return None

    async def before_model_callback(
        self, *, callback_context: Any, llm_request: Any
    ) -> Any:
        contents = getattr(llm_request, "contents", None) or []
        latest_user_text = ""
        for content in reversed(contents):
            if getattr(content, "role", "") == "user":
                parts = getattr(content, "parts", None) or []
                latest_user_text = " ".join(
                    p.text for p in parts if isinstance(getattr(p, "text", None), str)
                )
                break

        if not latest_user_text:
            return None

        local_check = evaluate_input_guardrail(latest_user_text)
        armor_check = (
            self._screen_with_model_armor(latest_user_text)
            if local_check.allowed
            else None
        )
        failed = (
            local_check
            if not local_check.allowed
            else (armor_check if armor_check and not armor_check.allowed else None)
        )

        if failed is not None:
            self._logger.warning(
                "guardrail_input_blocked",
                agent_name=getattr(callback_context, "agent_name", "unknown"),
                violations=failed.violations,
            )
            from google.adk.models.llm_response import LlmResponse
            from google.genai import types as genai_types

            return LlmResponse(
                content=genai_types.Content(
                    role="model",
                    parts=[genai_types.Part(text=failed.blocked_message)],
                )
            )
        return None

    async def after_model_callback(
        self, *, callback_context: Any, llm_response: Any
    ) -> Any:
        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) or []
        if not parts:
            return None

        agent_name = getattr(callback_context, "agent_name", "")
        is_final_brief_agent = agent_name in {
            "coordinator_brief_and_enrollment_agent",
            "trialmatch_coordinator_agent",
        }
        has_tool_call = any(getattr(p, "function_call", None) is not None for p in parts)

        changed = False
        for part in parts:
            text = getattr(part, "text", None)
            if isinstance(text, str) and text.strip():
                check = evaluate_output_self_check(
                    text,
                    redactor=self._redactor,
                    require_disclaimer=(is_final_brief_agent and not has_tool_call),
                )
                if check.violations:
                    self._logger.warning(
                        "guardrail_output_self_eval_triggered",
                        agent_name=agent_name,
                        violations=check.violations,
                    )
                if check.sanitized_text != text:
                    part.text = check.sanitized_text
                    changed = True

        return llm_response if changed else None
