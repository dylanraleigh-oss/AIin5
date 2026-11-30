"""Tests for Category 1 (Tool & Interface Design) and Category 3 (HITL Hooks)."""

from __future__ import annotations

import importlib.util
import unittest

from trialmatch_ops.data.synthetic_trials import SYNTHETIC_PATIENT_FIXTURES
from trialmatch_ops.memory.protocol_store import TrialProtocolStore


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False


HAS_PYDANTIC = _has_module("pydantic")
HAS_ADK = _has_module("google.adk")


class _FakeToolContext:
    def __init__(self, *, confirmed: bool | None = None) -> None:
        self.function_call_id = "call-123"
        self.confirmations: list[dict] = []
        self.tool_confirmation = (
            type("_Conf", (), {"confirmed": confirmed})()
            if confirmed is not None
            else None
        )

    def request_confirmation(self, *, hint=None, payload=None) -> None:
        self.confirmations.append({"hint": hint, "payload": payload})


@unittest.skipUnless(HAS_PYDANTIC, "pydantic not installed in this environment")
class TestScreeningToolsAndSchemas(unittest.TestCase):
    def setUp(self) -> None:
        from trialmatch_ops.tools.screening_tools import override_protocol_store

        self.store = TrialProtocolStore(db_path=":memory:")
        self._ctx_mgr = override_protocol_store(self.store)
        self._ctx_mgr.__enter__()

    def tearDown(self) -> None:
        self._ctx_mgr.__exit__(None, None, None)
        self.store.close()

    def test_all_tools_have_docstrings_and_strict_json_schemas(self) -> None:
        from trialmatch_ops.schemas import export_tool_json_schemas
        from trialmatch_ops.tools.screening_tools import (
            enqueue_candidate_for_coordinator_screening,
            evaluate_numeric_exclusion_criteria,
            parse_and_deidentify_patient_profile,
            retrieve_site_screening_history,
            search_clinical_trial_protocols,
        )

        tools = [
            parse_and_deidentify_patient_profile,
            search_clinical_trial_protocols,
            evaluate_numeric_exclusion_criteria,
            retrieve_site_screening_history,
            enqueue_candidate_for_coordinator_screening,
        ]
        schemas = export_tool_json_schemas()
        for fn in tools:
            self.assertIsNotNone(fn.__doc__)
            self.assertIn("Args:", fn.__doc__)
            self.assertIn("Returns:", fn.__doc__)
            self.assertIn(fn.__name__, schemas)
            self.assertEqual(schemas[fn.__name__]["input"].get("additionalProperties"), False)

    @unittest.skipUnless(HAS_ADK, "google-adk not installed in this environment")
    def test_adk_function_tool_declarations_generate_without_schema_errors(self) -> None:
        """Guards against PydanticSchemaGenerationError on non-JSON tool parameters."""
        from google.adk.tools import FunctionTool

        from trialmatch_ops.tools.screening_tools import (
            enqueue_candidate_for_coordinator_screening,
            evaluate_numeric_exclusion_criteria,
            parse_and_deidentify_patient_profile,
            retrieve_site_screening_history,
            search_clinical_trial_protocols,
        )

        for fn in (
            parse_and_deidentify_patient_profile,
            search_clinical_trial_protocols,
            evaluate_numeric_exclusion_criteria,
            retrieve_site_screening_history,
            enqueue_candidate_for_coordinator_screening,
        ):
            decl = FunctionTool(func=fn)._get_declaration()
            self.assertIsNotNone(decl)
            self.assertEqual(decl.name, fn.__name__)

    def test_parse_and_deidentify_removes_phi_and_extracts_labs(self) -> None:
        from trialmatch_ops.tools.screening_tools import parse_and_deidentify_patient_profile

        fixture = SYNTHETIC_PATIENT_FIXTURES["SYNTH-PT-001"]
        res = parse_and_deidentify_patient_profile(
            raw_clinical_note=fixture["raw_note"],
            candidate_id="SYNTH-PT-001",
        )
        self.assertEqual(res["status"], "success")
        self.assertNotIn("Alex Sample", res["deidentified_summary"])
        self.assertNotIn("123-45-6789", res["deidentified_summary"])
        self.assertNotIn("MRN-990122", res["deidentified_summary"])
        self.assertEqual(res["age_years"], 58)
        self.assertEqual(res["extracted_labs"]["egfr_ml_min"], 74.0)
        self.assertEqual(res["extracted_labs"]["ecog_score"], 1)

    def test_guided_error_recovery_for_invalid_trial_id(self) -> None:
        from trialmatch_ops.tools.screening_tools import evaluate_numeric_exclusion_criteria

        res = evaluate_numeric_exclusion_criteria(
            trial_id="BAD-ID",
            age_years=50,
        )
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["error_code"], "INVALID_NUMERIC_EXCLUSION_INPUT")
        self.assertTrue(res["recovery_instructions"])
        self.assertIn("NCT-SYNTH-2026-001", res["valid_options"])

    def test_numeric_exclusion_detects_hard_exclusion_and_missing_labs(self) -> None:
        from trialmatch_ops.tools.screening_tools import evaluate_numeric_exclusion_criteria

        excl = evaluate_numeric_exclusion_criteria(
            trial_id="NCT-SYNTH-2026-002",
            age_years=71,
            egfr_ml_min=22.0,
            hba1c_percent=7.4,
            alt_u_l=29.0,
        )
        self.assertTrue(excl["hard_exclusion_triggered"])
        self.assertEqual(excl["eligibility_status"], "EXCLUDED_NUMERIC")

        pending = evaluate_numeric_exclusion_criteria(
            trial_id="NCT-SYNTH-2026-003",
            age_years=52,
            egfr_ml_min=68.0,
            hba1c_percent=8.3,
        )
        self.assertFalse(pending["hard_exclusion_triggered"])
        self.assertEqual(pending["eligibility_status"], "PENDING_LABS")
        self.assertEqual(set(pending["missing_required_labs"]), {"alt_u_l", "platelets_k_ul"})

    def test_hitl_gate_pauses_rejects_and_approves(self) -> None:
        from trialmatch_ops.tools.screening_tools import (
            enqueue_candidate_for_coordinator_screening,
            retrieve_site_screening_history,
        )

        # 1. Initial call pauses for coordinator approval
        ctx_pause = _FakeToolContext(confirmed=None)
        paused = enqueue_candidate_for_coordinator_screening(
            candidate_id="SYNTH-PT-001",
            trial_id="NCT-SYNTH-2026-001",
            match_confidence="HIGH",
            rationale_summary="Meets Stage IV EGFR exon 19 deletion criteria.",
            tool_context=ctx_pause,
        )
        self.assertEqual(paused["status"], "pending_human_confirmation")
        self.assertEqual(len(ctx_pause.confirmations), 1)
        self.assertEqual(len(retrieve_site_screening_history()["records"]), 0)

        # 2. Rejected by coordinator writes nothing
        ctx_reject = _FakeToolContext(confirmed=False)
        rejected = enqueue_candidate_for_coordinator_screening(
            candidate_id="SYNTH-PT-001",
            trial_id="NCT-SYNTH-2026-001",
            match_confidence="HIGH",
            rationale_summary="Meets Stage IV EGFR exon 19 deletion criteria.",
            tool_context=ctx_reject,
        )
        self.assertEqual(rejected["status"], "rejected_by_coordinator")
        self.assertEqual(len(retrieve_site_screening_history()["records"]), 0)

        # 3. Approved by coordinator persists record
        ctx_approve = _FakeToolContext(confirmed=True)
        approved = enqueue_candidate_for_coordinator_screening(
            candidate_id="SYNTH-PT-001",
            trial_id="NCT-SYNTH-2026-001",
            match_confidence="HIGH",
            rationale_summary="Meets Stage IV EGFR exon 19 deletion criteria.",
            tool_context=ctx_approve,
        )
        self.assertEqual(approved["status"], "enrolled_in_screening_queue")
        self.assertIsNotNone(approved["queue_ticket_id"])
        self.assertEqual(
            len(retrieve_site_screening_history(candidate_id="SYNTH-PT-001")["records"]),
            1,
        )


if __name__ == "__main__":
    unittest.main()
