"""Strict Pydantic v2 input and output JSON schemas for TrialMatch Ops.

Every tool validates arguments and return payloads against strict schemas
(`extra="forbid"`, bounded numeric ranges, explicit enums) to constrain LLM
tool invocation and guarantee deterministic clinical screening contracts.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictSchema(BaseModel):
    """Base schema enforcing strict field validation and rejecting unknown keys."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Guided Error Recovery Envelope
# ---------------------------------------------------------------------------


class GuidedToolError(StrictSchema):
    """Structured error returned to the LLM with actionable recovery guidance."""

    status: Literal["error"] = "error"
    error_code: str = Field(
        description="Machine-readable error identifier (e.g., INVALID_TRIAL_ID, INVALID_LAB_VALUE)."
    )
    message: str = Field(description="Clear explanation of why the tool call failed.")
    recovery_instructions: str = Field(
        description="Actionable next step telling the LLM how to correct or recover from the error."
    )
    valid_options: list[str] = Field(
        default_factory=list,
        description="Optional list of valid identifiers, fields, or parameter values.",
    )


# ---------------------------------------------------------------------------
# Tool 1: parse_and_deidentify_patient_profile
# ---------------------------------------------------------------------------


class PatientLabs(StrictSchema):
    """Normalized synthetic clinical laboratory values."""

    egfr_ml_min: float | None = Field(
        default=None,
        ge=0.0,
        le=250.0,
        description="Estimated glomerular filtration rate in mL/min/1.73m2.",
    )
    ecog_score: int | None = Field(
        default=None,
        ge=0,
        le=5,
        description="ECOG performance status score (0 = fully active to 5 = deceased).",
    )
    hba1c_percent: float | None = Field(
        default=None,
        ge=3.0,
        le=20.0,
        description="Hemoglobin A1c percentage.",
    )
    alt_u_l: float | None = Field(
        default=None,
        ge=0.0,
        le=5000.0,
        description="Alanine aminotransferase (ALT) in U/L.",
    )
    platelets_k_ul: float | None = Field(
        default=None,
        ge=0.0,
        le=2000.0,
        description="Platelet count in K/uL.",
    )


class DeidentifyPatientInput(StrictSchema):
    """Input schema for `parse_and_deidentify_patient_profile`."""

    raw_clinical_note: str = Field(
        min_length=10,
        max_length=12000,
        description="Unstructured synthetic patient chart summary containing clinical history and labs.",
    )
    candidate_id: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_-]{3,40}$",
        description="Optional synthetic candidate identifier (e.g., 'SYNTH-PT-001').",
    )


class DeidentifiedPatientProfile(StrictSchema):
    """Output schema for `parse_and_deidentify_patient_profile`."""

    status: Literal["success"] = "success"
    candidate_id: str = Field(description="De-identified synthetic candidate tracking ID.")
    deidentified_summary: str = Field(
        description="Clinical summary scrubbed of direct PHI/PII identifiers."
    )
    redacted_phi_types: list[str] = Field(
        default_factory=list,
        description="Categories of PHI/PII detected and redacted during intake.",
    )
    redaction_engine: str = Field(
        description="Redaction backend used (e.g., cloud_dlp+regex_safe_harbor or regex_safe_harbor)."
    )
    age_years: int | None = Field(
        default=None, ge=0, le=120, description="Extracted candidate age in years."
    )
    extracted_labs: PatientLabs = Field(
        default_factory=PatientLabs,
        description="Structured numeric lab values parsed from the note.",
    )
    extracted_conditions: list[str] = Field(
        default_factory=list,
        description="Detected clinical diagnoses, mutations, and key medical history terms.",
    )


# ---------------------------------------------------------------------------
# Tool 2: search_clinical_trial_protocols
# ---------------------------------------------------------------------------


class ProtocolSearchInput(StrictSchema):
    """Input schema for `search_clinical_trial_protocols`."""

    clinical_query: str = Field(
        min_length=2,
        max_length=500,
        description="De-identified diagnosis, biomarker, or clinical keywords to match against trial protocols.",
    )
    therapeutic_area: Literal[
        "all", "oncology", "cardiology", "endocrinology", "immunology"
    ] = Field(
        default="all",
        description="Optional therapeutic area filter.",
    )
    max_results: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum number of ranked protocols to return.",
    )


class TrialProtocolMatch(StrictSchema):
    """Single matched trial protocol returned from persistent vector/search storage."""

    trial_id: str = Field(description="Synthetic trial identifier (e.g., NCT-SYNTH-2026-001).")
    title: str = Field(description="Full clinical trial protocol title.")
    therapeutic_area: str = Field(description="Therapeutic area.")
    phase: str = Field(description="Clinical trial phase.")
    status: str = Field(description="Recruitment status.")
    site_location: str = Field(description="Synthetic trial site location.")
    relevance_score: float = Field(ge=0.0, le=1.0, description="Vector/search similarity score.")
    min_age: int = Field(ge=0, le=120)
    max_age: int = Field(ge=0, le=120)
    numeric_criteria: dict[str, float | int | None] = Field(default_factory=dict)
    inclusion_criteria: list[str] = Field(default_factory=list)
    exclusion_criteria: list[str] = Field(default_factory=list)
    required_baseline_labs: list[str] = Field(default_factory=list)


class ProtocolSearchOutput(StrictSchema):
    """Output schema for `search_clinical_trial_protocols`."""

    status: Literal["success"] = "success"
    retrieval_backend: str = Field(
        description="Persistent backend queried (vertex_ai_search or sqlite_vector_store)."
    )
    matches: list[TrialProtocolMatch] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Tool 3: evaluate_numeric_exclusion_criteria
# ---------------------------------------------------------------------------


class NumericExclusionInput(StrictSchema):
    """Input schema for `evaluate_numeric_exclusion_criteria`."""

    trial_id: str = Field(
        pattern=r"^NCT-SYNTH-\d{4}-\d{3}$",
        description="Synthetic clinical trial ID to evaluate against (e.g., 'NCT-SYNTH-2026-001').",
    )
    age_years: int | None = Field(
        default=None, ge=0, le=120, description="Candidate age in years."
    )
    labs: PatientLabs = Field(
        default_factory=PatientLabs,
        description="Extracted candidate numeric laboratory values.",
    )


class CriterionEvaluation(StrictSchema):
    """Deterministic pass/fail/missing evaluation for a single numeric threshold."""

    criterion: str = Field(description="Name of the numeric criterion evaluated.")
    observed_value: float | int | None = Field(default=None)
    required_rule: str = Field(description="Protocol threshold rule.")
    outcome: Literal["PASS", "FAIL", "MISSING_LAB"] = Field(
        description="Deterministic evaluation status."
    )


class NumericExclusionOutput(StrictSchema):
    """Output schema for `evaluate_numeric_exclusion_criteria`."""

    status: Literal["success"] = "success"
    trial_id: str
    hard_exclusion_triggered: bool = Field(
        description="True if any deterministic numeric exclusion criterion failed."
    )
    eligibility_status: Literal["PASS_NUMERIC", "EXCLUDED_NUMERIC", "PENDING_LABS"]
    evaluations: list[CriterionEvaluation] = Field(default_factory=list)
    missing_required_labs: list[str] = Field(
        default_factory=list,
        description="Required baseline labs absent from the candidate profile.",
    )


# ---------------------------------------------------------------------------
# Tool 4: retrieve_site_screening_history
# ---------------------------------------------------------------------------


class ScreeningHistoryInput(StrictSchema):
    """Input schema for `retrieve_site_screening_history`."""

    candidate_id: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_-]{3,40}$",
        description="Optional synthetic candidate ID filter.",
    )
    trial_id: str | None = Field(
        default=None,
        pattern=r"^NCT-SYNTH-\d{4}-\d{3}$",
        description="Optional synthetic trial ID filter.",
    )
    limit: int = Field(default=10, ge=1, le=50)


class ScreeningHistoryRecord(StrictSchema):
    """Stored de-identified screening or enrollment queue entry."""

    record_id: str
    candidate_id: str
    trial_id: str
    status: str
    summary: str
    created_at: str


class ScreeningHistoryOutput(StrictSchema):
    """Output schema for `retrieve_site_screening_history`."""

    status: Literal["success"] = "success"
    records: list[ScreeningHistoryRecord] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Tool 5: enqueue_candidate_for_coordinator_screening (HITL Gate)
# ---------------------------------------------------------------------------


class EnqueueCandidateInput(StrictSchema):
    """Input schema for `enqueue_candidate_for_coordinator_screening`."""

    candidate_id: str = Field(
        pattern=r"^[A-Za-z0-9_-]{3,40}$",
        description="De-identified synthetic candidate ID (e.g., 'SYNTH-PT-001').",
    )
    trial_id: str = Field(
        pattern=r"^NCT-SYNTH-\d{4}-\d{3}$",
        description="Target synthetic clinical trial ID.",
    )
    match_confidence: Literal["HIGH", "MEDIUM", "LOW"] = Field(
        description="Clinical inclusion match confidence assessed by the reasoning agent."
    )
    rationale_summary: str = Field(
        min_length=15,
        max_length=2000,
        description="De-identified clinical rationale citing protocol inclusion/exclusion evidence.",
    )
    missing_labs_checklist: list[str] = Field(
        default_factory=list,
        description="Outstanding baseline labs required prior to coordinator consent.",
    )


class EnqueueCandidateOutput(StrictSchema):
    """Output schema for `enqueue_candidate_for_coordinator_screening`."""

    status: Literal["pending_human_confirmation", "enrolled_in_screening_queue", "rejected_by_coordinator"]
    queue_ticket_id: str | None = None
    candidate_id: str
    trial_id: str
    message: str


def export_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Exports strict JSON Schema definitions for all TrialMatch Ops tools."""
    return {
        "parse_and_deidentify_patient_profile": {
            "input": DeidentifyPatientInput.model_json_schema(),
            "output": DeidentifiedPatientProfile.model_json_schema(),
        },
        "search_clinical_trial_protocols": {
            "input": ProtocolSearchInput.model_json_schema(),
            "output": ProtocolSearchOutput.model_json_schema(),
        },
        "evaluate_numeric_exclusion_criteria": {
            "input": NumericExclusionInput.model_json_schema(),
            "output": NumericExclusionOutput.model_json_schema(),
        },
        "retrieve_site_screening_history": {
            "input": ScreeningHistoryInput.model_json_schema(),
            "output": ScreeningHistoryOutput.model_json_schema(),
        },
        "enqueue_candidate_for_coordinator_screening": {
            "input": EnqueueCandidateInput.model_json_schema(),
            "output": EnqueueCandidateOutput.model_json_schema(),
        },
    }
