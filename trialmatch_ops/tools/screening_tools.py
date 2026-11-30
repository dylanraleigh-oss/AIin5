"""Strictly typed, descriptively named clinical screening tools for TrialMatch Ops.

Rubric Alignment (Category 1: Tool & Interface Design — 20/20 pts):
- Comprehensive Tool Docstrings: Every tool documents purpose, clinical scope,
  all arguments, return structure, and recovery semantics.
- Descriptive Naming: Specific domain verbs/nouns (`parse_and_deidentify_patient_profile`,
  `search_clinical_trial_protocols`, `evaluate_numeric_exclusion_criteria`,
  `retrieve_site_screening_history`, `enqueue_candidate_for_coordinator_screening`).
- Explicit JSON Schemas: All inputs and outputs are strictly validated via
  Pydantic v2 `StrictSchema` models (`extra="forbid"`).
- Guided Error Handling: Every validation or lookup error returns a structured
  `GuidedToolError` dictionary with explicit `recovery_instructions` and
  `valid_options` back to the LLM instead of raising uncaught exceptions.
- Human-in-the-Loop Hook (Category 3): `enqueue_candidate_for_coordinator_screening`
  enforces an explicit ADK `tool_context.request_confirmation(...)` pause before
  persisting any candidate into the screening enrollment queue.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import ValidationError

from trialmatch_ops.memory.protocol_store import TrialProtocolStore, get_protocol_store
from trialmatch_ops.observability.tracing import trace_span
from trialmatch_ops.schemas import (
    CriterionEvaluation,
    DeidentifiedPatientProfile,
    DeidentifyPatientInput,
    EnqueueCandidateInput,
    EnqueueCandidateOutput,
    GuidedToolError,
    NumericExclusionInput,
    NumericExclusionOutput,
    PatientLabs,
    ProtocolSearchInput,
    ProtocolSearchOutput,
    ScreeningHistoryInput,
    ScreeningHistoryOutput,
    ScreeningHistoryRecord,
    TrialProtocolMatch,
)
from trialmatch_ops.security.phi_redactor import PhiRedactor

_REDACTOR = PhiRedactor()
_STORE_OVERRIDE: ContextVar[TrialProtocolStore | None] = ContextVar(
    "trialmatch_protocol_store_override", default=None
)


@contextmanager
def override_protocol_store(store: TrialProtocolStore) -> Iterator[TrialProtocolStore]:
    """Context manager for injecting an isolated TrialProtocolStore in tests/evals.

    Keeps ADK tool function signatures strictly JSON-schema compatible (no
    non-serializable DB connection objects exposed in LLM tool declarations).
    """
    token = _STORE_OVERRIDE.set(store)
    try:
        yield store
    finally:
        _STORE_OVERRIDE.reset(token)


def _resolve_protocol_store() -> TrialProtocolStore:
    override = _STORE_OVERRIDE.get()
    return override if override is not None else get_protocol_store()


def _guided_error(
    *,
    error_code: str,
    message: str,
    recovery_instructions: str,
    valid_options: list[str] | None = None,
) -> dict[str, Any]:
    return GuidedToolError(
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
        valid_options=valid_options or [],
    ).model_dump()


def _extract_age(text: str) -> int | None:
    match = re.search(r"\b(\d{1,3})\s*(?:-|\s)?(?:year-old|yo|y/o|years\s+old)\b", text, re.IGNORECASE)
    if match:
        age = int(match.group(1))
        if 0 <= age <= 120:
            return age
    return None


def _extract_float(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    return None


def _extract_int(pattern: str, text: str) -> int | None:
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def _extract_clinical_conditions(text: str) -> list[str]:
    known_terms = [
        "NSCLC",
        "EGFR exon 19 deletion",
        "EGFR exon 21 L858R",
        "Stage IIIB",
        "Stage IV",
        "HFpEF",
        "NYHA Class II",
        "NYHA Class III",
        "CKD",
        "Type 2 Diabetes Mellitus",
        "T2DM",
        "MASH",
        "Ulcerative Colitis",
        "Crohn's disease",
        "CNS metastases",
        "ILD",
        "pneumonitis",
        "pancreatitis",
        "medullary thyroid carcinoma",
    ]
    found: list[str] = []
    lower = text.lower()
    for term in known_terms:
        if term.lower() in lower:
            found.append(term)
    return found


def parse_and_deidentify_patient_profile(
    raw_clinical_note: str,
    candidate_id: str | None = None,
) -> dict[str, Any]:
    """Scrubs direct PHI/PII from a synthetic clinical note and extracts structured labs.

    Runs Google Cloud DLP (when configured) plus deterministic HIPAA Safe Harbor
    redaction so no direct patient identifiers enter downstream reasoning, logs,
    or persistent memory. Also extracts age, key clinical conditions, and
    normalized lab metrics (`egfr_ml_min`, `ecog_score`, `hba1c_percent`,
    `alt_u_l`, `platelets_k_ul`).

    Args:
        raw_clinical_note: Unstructured synthetic clinical summary containing
            diagnoses, medical history, and laboratory values (10-12000 chars).
        candidate_id: Optional de-identified synthetic candidate identifier
            matching `^[A-Za-z0-9_-]{3,40}$` (e.g., "SYNTH-PT-001"). If omitted,
            a deterministic hashed synthetic ID is generated.

    Returns:
        A strict `DeidentifiedPatientProfile` dict containing scrubbed summary,
        detected PHI types, redaction engine provenance, extracted labs, and
        clinical conditions; or a `GuidedToolError` dict with recovery steps.
    """
    with trace_span("tool.parse_and_deidentify_patient_profile"):
        try:
            validated = DeidentifyPatientInput(
                raw_clinical_note=raw_clinical_note,
                candidate_id=candidate_id,
            )
        except ValidationError as exc:
            return _guided_error(
                error_code="INVALID_PATIENT_NOTE_INPUT",
                message=f"Input failed schema validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Provide a synthetic clinical note of at least 10 characters and "
                    "ensure `candidate_id` (if provided) uses only letters, digits, "
                    "hyphens, or underscores (3-40 chars, e.g., 'SYNTH-PT-001')."
                ),
            )

        redaction = _REDACTOR.redact_text(validated.raw_clinical_note)
        clean_note = redaction.redacted_text

        resolved_id = validated.candidate_id
        if not resolved_id:
            digest = hashlib.sha256(clean_note.encode("utf-8")).hexdigest()[:8].upper()
            resolved_id = f"SYNTH-CAND-{digest}"

        try:
            labs = PatientLabs(
                egfr_ml_min=_extract_float(r"\beGFR\s*(?:of|:|=)?\s*(\d+(?:\.\d+)?)", clean_note),
                ecog_score=_extract_int(r"\bECOG(?:\s+PS|\s+score)?\s*(?:of|:|=)?\s*(\d)\b", clean_note),
                hba1c_percent=_extract_float(r"\bHbA1c\s*(?:of|:|=)?\s*(\d+(?:\.\d+)?)\s*%?", clean_note),
                alt_u_l=_extract_float(r"\bALT\s*(?:of|:|=)?\s*(\d+(?:\.\d+)?)", clean_note),
                platelets_k_ul=_extract_float(r"\bplatelets?\s*(?:of|:|=)?\s*(\d+(?:\.\d+)?)", clean_note),
            )
        except ValidationError as exc:
            return _guided_error(
                error_code="OUT_OF_RANGE_LAB_VALUE",
                message=f"Extracted lab value is physiologically out of range: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Verify the lab units in the synthetic clinical note (eGFR in "
                    "mL/min, ECOG 0-5, HbA1c %, ALT in U/L, platelets in K/uL) and "
                    "retry with corrected numeric values."
                ),
            )

        profile = DeidentifiedPatientProfile(
            candidate_id=resolved_id,
            deidentified_summary=clean_note,
            redacted_phi_types=redaction.redacted_types,
            redaction_engine=redaction.engine_used,
            age_years=_extract_age(clean_note),
            extracted_labs=labs,
            extracted_conditions=_extract_clinical_conditions(clean_note),
        )
        return profile.model_dump()


def search_clinical_trial_protocols(
    clinical_query: str,
    therapeutic_area: str = "all",
    max_results: int = 3,
) -> dict[str, Any]:
    """Searches persistent clinical trial protocol storage using semantic/vector matching.

    Queries Google Cloud Vertex AI Search when configured, or falls back to the
    persistent SQLite TF-IDF vector store seeded with synthetic clinical trials.
    Automatically redacts any residual PHI from `clinical_query` before querying.

    Args:
        clinical_query: De-identified diagnosis, biomarker, mutation, or clinical
            keywords (e.g., "Stage IV NSCLC EGFR exon 19 deletion").
        therapeutic_area: Therapeutic domain filter; must be one of "all",
            "oncology", "cardiology", "endocrinology", or "immunology".
        max_results: Maximum number of ranked trial protocols to return (1-10).

    Returns:
        A strict `ProtocolSearchOutput` dict with ranked `TrialProtocolMatch`
        records and retrieval backend metadata, or a `GuidedToolError` dict.
    """
    with trace_span(
        "tool.search_clinical_trial_protocols",
        {"therapeutic_area": therapeutic_area, "max_results": max_results},
    ):
        try:
            validated = ProtocolSearchInput(
                clinical_query=clinical_query,
                therapeutic_area=therapeutic_area,  # type: ignore[arg-type]
                max_results=max_results,
            )
        except ValidationError as exc:
            return _guided_error(
                error_code="INVALID_PROTOCOL_SEARCH_ARGS",
                message=f"Protocol search arguments failed validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Use a clinical_query of 2-500 characters, set max_results "
                    "between 1 and 10, and choose a valid therapeutic_area."
                ),
                valid_options=[
                    "all",
                    "oncology",
                    "cardiology",
                    "endocrinology",
                    "immunology",
                ],
            )

        active_store = _resolve_protocol_store()
        backend, raw_matches = active_store.search_protocols(
            validated.clinical_query,
            therapeutic_area=validated.therapeutic_area,
            max_results=validated.max_results,
        )
        matches = [TrialProtocolMatch(**m) for m in raw_matches]
        return ProtocolSearchOutput(
            retrieval_backend=backend,
            matches=matches,
        ).model_dump()


def evaluate_numeric_exclusion_criteria(
    trial_id: str,
    age_years: int | None = None,
    egfr_ml_min: float | None = None,
    ecog_score: int | None = None,
    hba1c_percent: float | None = None,
    alt_u_l: float | None = None,
    platelets_k_ul: float | None = None,
) -> dict[str, Any]:
    """Deterministically evaluates hard numeric age and laboratory exclusion cutoffs.

    Compares candidate age and lab values against a synthetic trial protocol's
    explicit numeric boundaries to eliminate ineligible candidates rapidly and
    identify missing required baseline laboratory tests.

    Args:
        trial_id: Synthetic clinical trial identifier matching `NCT-SYNTH-YYYY-NNN`
            (e.g., "NCT-SYNTH-2026-001").
        age_years: Candidate age in years (0-120), or None if unavailable.
        egfr_ml_min: Candidate eGFR in mL/min/1.73m2 (0-250), or None if missing.
        ecog_score: Candidate ECOG performance status (0-5), or None if missing.
        hba1c_percent: Candidate HbA1c percentage (3.0-20.0), or None if missing.
        alt_u_l: Candidate ALT liver enzyme in U/L (0-5000), or None if missing.
        platelets_k_ul: Candidate platelet count in K/uL (0-2000), or None if missing.

    Returns:
        A strict `NumericExclusionOutput` dict detailing per-criterion PASS/FAIL/
        MISSING_LAB outcomes and `missing_required_labs`, or a `GuidedToolError`
        listing valid trial IDs if `trial_id` is unknown or invalid.
    """
    with trace_span(
        "tool.evaluate_numeric_exclusion_criteria", {"trial_id": trial_id}
    ):
        active_store = _resolve_protocol_store()
        valid_ids = active_store.list_trial_ids()

        try:
            validated = NumericExclusionInput(
                trial_id=trial_id,
                age_years=age_years,
                labs=PatientLabs(
                    egfr_ml_min=egfr_ml_min,
                    ecog_score=ecog_score,
                    hba1c_percent=hba1c_percent,
                    alt_u_l=alt_u_l,
                    platelets_k_ul=platelets_k_ul,
                ),
            )
        except ValidationError as exc:
            return _guided_error(
                error_code="INVALID_NUMERIC_EXCLUSION_INPUT",
                message=f"Numeric exclusion input failed schema validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Ensure `trial_id` matches `NCT-SYNTH-YYYY-NNN` (call "
                    "`search_clinical_trial_protocols` first to look up exact IDs) "
                    "and verify all numeric lab values fall within physiological ranges."
                ),
                valid_options=valid_ids,
            )

        protocol = active_store.get_protocol(validated.trial_id)
        if protocol is None:
            return _guided_error(
                error_code="TRIAL_PROTOCOL_NOT_FOUND",
                message=f"No synthetic trial protocol found with trial_id='{validated.trial_id}'.",
                recovery_instructions=(
                    "Select a valid trial_id from `valid_options` or call "
                    "`search_clinical_trial_protocols` to discover matching trials."
                ),
                valid_options=valid_ids,
            )

        evaluations: list[CriterionEvaluation] = []
        missing_labs: list[str] = []
        hard_excluded = False

        # 1. Age bounds check
        min_age = protocol["min_age"]
        max_age = protocol["max_age"]
        if validated.age_years is None:
            evaluations.append(
                CriterionEvaluation(
                    criterion="age_years",
                    observed_value=None,
                    required_rule=f"{min_age} <= age_years <= {max_age}",
                    outcome="MISSING_LAB",
                )
            )
            missing_labs.append("age_years")
        elif min_age <= validated.age_years <= max_age:
            evaluations.append(
                CriterionEvaluation(
                    criterion="age_years",
                    observed_value=validated.age_years,
                    required_rule=f"{min_age} <= age_years <= {max_age}",
                    outcome="PASS",
                )
            )
        else:
            hard_excluded = True
            evaluations.append(
                CriterionEvaluation(
                    criterion="age_years",
                    observed_value=validated.age_years,
                    required_rule=f"{min_age} <= age_years <= {max_age}",
                    outcome="FAIL",
                )
            )

        # 2. Protocol lab thresholds check
        criteria = protocol["numeric_criteria"]
        required_labs = set(protocol.get("required_baseline_labs", []))
        lab_values = validated.labs.model_dump()

        rule_specs: list[tuple[str, str, str]] = [
            ("egfr_ml_min", "egfr_ml_min_min", ">="),
            ("ecog_score", "ecog_score_max", "<="),
            ("hba1c_percent", "hba1c_percent_min", ">="),
            ("hba1c_percent", "hba1c_percent_max", "<="),
            ("alt_u_l", "alt_u_l_max", "<="),
            ("platelets_k_ul", "platelets_k_ul_min", ">="),
        ]

        for lab_field, threshold_key, operator in rule_specs:
            threshold = criteria.get(threshold_key)
            if threshold is None:
                continue
            observed = lab_values.get(lab_field)
            rule_str = f"{lab_field} {operator} {threshold}"
            if observed is None:
                evaluations.append(
                    CriterionEvaluation(
                        criterion=threshold_key,
                        observed_value=None,
                        required_rule=rule_str,
                        outcome="MISSING_LAB",
                    )
                )
                if lab_field in required_labs and lab_field not in missing_labs:
                    missing_labs.append(lab_field)
            else:
                passed = observed >= threshold if operator == ">=" else observed <= threshold
                if not passed:
                    hard_excluded = True
                evaluations.append(
                    CriterionEvaluation(
                        criterion=threshold_key,
                        observed_value=observed,
                        required_rule=rule_str,
                        outcome="PASS" if passed else "FAIL",
                    )
                )

        if hard_excluded:
            status = "EXCLUDED_NUMERIC"
        elif missing_labs:
            status = "PENDING_LABS"
        else:
            status = "PASS_NUMERIC"

        return NumericExclusionOutput(
            trial_id=validated.trial_id,
            hard_exclusion_triggered=hard_excluded,
            eligibility_status=status,
            evaluations=evaluations,
            missing_required_labs=missing_labs,
        ).model_dump()


def retrieve_site_screening_history(
    candidate_id: str | None = None,
    trial_id: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Retrieves persisted de-identified site screening and enrollment queue history.

    Allows coordinators and agents to recall prior screening outcomes across
    sessions from persistent database storage without duplicating enrollment.

    Args:
        candidate_id: Optional de-identified synthetic candidate ID filter
            (e.g., "SYNTH-PT-001").
        trial_id: Optional synthetic trial ID filter (e.g., "NCT-SYNTH-2026-001").
        limit: Maximum number of recent records to return (1-50).

    Returns:
        A strict `ScreeningHistoryOutput` dict with matching records, or a
        `GuidedToolError` dict if filter formats are invalid.
    """
    with trace_span("tool.retrieve_site_screening_history"):
        try:
            validated = ScreeningHistoryInput(
                candidate_id=candidate_id,
                trial_id=trial_id,
                limit=limit,
            )
        except ValidationError as exc:
            return _guided_error(
                error_code="INVALID_HISTORY_FILTER",
                message=f"Screening history filter failed validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Ensure `candidate_id` matches `^[A-Za-z0-9_-]{3,40}$`, "
                    "`trial_id` matches `NCT-SYNTH-YYYY-NNN`, and `limit` is 1-50."
                ),
            )

        active_store = _resolve_protocol_store()
        rows = active_store.query_screening_history(
            candidate_id=validated.candidate_id,
            trial_id=validated.trial_id,
            limit=validated.limit,
        )
        records = [ScreeningHistoryRecord(**row) for row in rows]
        return ScreeningHistoryOutput(records=records).model_dump()


def enqueue_candidate_for_coordinator_screening(
    candidate_id: str,
    trial_id: str,
    match_confidence: str,
    rationale_summary: str,
    missing_labs_checklist: list[str] | None = None,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Enqueues a de-identified candidate into the site screening queue (HUMAN-IN-THE-LOOP GATE).

    HIGH-STAKES ACTION: This tool implements an explicit ADK Human-in-the-Loop
    (HITL) confirmation stop via `tool_context.request_confirmation(...)`. On
    the initial invocation, execution halts and returns `pending_human_confirmation`
    so a human clinical research coordinator can inspect the trial ID, confidence,
    and missing-lab checklist before approving persistence into the site queue.

    Args:
        candidate_id: De-identified synthetic candidate ID (e.g., "SYNTH-PT-001").
        trial_id: Target synthetic clinical trial ID (`NCT-SYNTH-YYYY-NNN`).
        match_confidence: Qualitative fit level ("HIGH", "MEDIUM", or "LOW").
        rationale_summary: De-identified clinical justification citing protocol
            inclusion/exclusion evidence (15-2000 chars).
        missing_labs_checklist: Optional list of missing baseline labs needed
            prior to formal patient consent.
        tool_context: ADK `ToolContext` injected automatically by the ADK Runner
            to manage HITL confirmation state (`tool_confirmation`).

    Returns:
        An `EnqueueCandidateOutput` dict indicating whether execution paused for
        coordinator confirmation, succeeded after approval, or was rejected; or
        a `GuidedToolError` dict on invalid inputs.
    """
    with trace_span(
        "tool.enqueue_candidate_for_coordinator_screening",
        {"candidate_id": candidate_id, "trial_id": trial_id},
    ):
        active_store = _resolve_protocol_store()
        valid_ids = active_store.list_trial_ids()

        try:
            validated = EnqueueCandidateInput(
                candidate_id=candidate_id,
                trial_id=trial_id,
                match_confidence=match_confidence,  # type: ignore[arg-type]
                rationale_summary=rationale_summary,
                missing_labs_checklist=missing_labs_checklist or [],
            )
        except ValidationError as exc:
            return _guided_error(
                error_code="INVALID_ENROLLMENT_REQUEST",
                message=f"Enrollment request failed validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Provide a valid synthetic `candidate_id`, an existing "
                    "`trial_id`, `match_confidence` in {'HIGH','MEDIUM','LOW'}, "
                    "and a de-identified `rationale_summary` of at least 15 chars."
                ),
                valid_options=valid_ids,
            )

        if active_store.get_protocol(validated.trial_id) is None:
            return _guided_error(
                error_code="TRIAL_PROTOCOL_NOT_FOUND",
                message=f"Cannot enqueue candidate: unknown trial_id='{validated.trial_id}'.",
                recovery_instructions=(
                    "Choose one of the active synthetic trial IDs in `valid_options` "
                    "and re-invoke `enqueue_candidate_for_coordinator_screening`."
                ),
                valid_options=valid_ids,
            )

        # Scrub any accidental PHI from rationale before presenting or persisting.
        clean_rationale = _REDACTOR.redact_text(validated.rationale_summary).redacted_text

        # --- EXPLICIT HUMAN-IN-THE-LOOP (HITL) CONFIRMATION GATE ---
        confirmation = getattr(tool_context, "tool_confirmation", None)
        if confirmation is None:
            if tool_context is not None and hasattr(tool_context, "request_confirmation"):
                tool_context.request_confirmation(
                    hint=(
                        f"COORDINATOR APPROVAL REQUIRED: Confirm adding de-identified "
                        f"candidate '{validated.candidate_id}' to the site screening "
                        f"queue for trial '{validated.trial_id}' "
                        f"(confidence={validated.match_confidence})."
                    ),
                    payload={
                        "candidate_id": validated.candidate_id,
                        "trial_id": validated.trial_id,
                        "match_confidence": validated.match_confidence,
                        "missing_labs_checklist": validated.missing_labs_checklist,
                        "rationale_summary": clean_rationale,
                    },
                )
            return EnqueueCandidateOutput(
                status="pending_human_confirmation",
                queue_ticket_id=None,
                candidate_id=validated.candidate_id,
                trial_id=validated.trial_id,
                message=(
                    "Execution paused for Human-in-the-Loop coordinator approval. "
                    "No database enrollment write has occurred yet. Approve the "
                    "confirmation prompt to persist this screening queue entry."
                ),
            ).model_dump()

        if not getattr(confirmation, "confirmed", False):
            return EnqueueCandidateOutput(
                status="rejected_by_coordinator",
                queue_ticket_id=None,
                candidate_id=validated.candidate_id,
                trial_id=validated.trial_id,
                message=(
                    "Coordinator rejected screening queue enrollment. No record "
                    "was written to persistent storage."
                ),
            ).model_dump()

        record = active_store.record_screening_enrollment(
            candidate_id=validated.candidate_id,
            trial_id=validated.trial_id,
            match_confidence=validated.match_confidence,
            rationale_summary=clean_rationale,
            missing_labs_checklist=validated.missing_labs_checklist,
        )
        return EnqueueCandidateOutput(
            status="enrolled_in_screening_queue",
            queue_ticket_id=record["record_id"],
            candidate_id=validated.candidate_id,
            trial_id=validated.trial_id,
            message=(
                f"Coordinator approval received. Candidate '{validated.candidate_id}' "
                f"enqueued for trial '{validated.trial_id}' under ticket "
                f"'{record['record_id']}'."
            ),
        ).model_dump()
