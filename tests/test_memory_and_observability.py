"""Tests for Persistent Vector Memory, History Compaction, Async Memory, and Structured Logs."""

from __future__ import annotations

import asyncio
import io
import json
import unittest

from trialmatch_ops.config import ModelRouter, TaskComplexity, load_config
from trialmatch_ops.memory.async_memory import (
    AsyncMemoryConsolidator,
    MemoryConsolidationJob,
    compact_history_window,
)
from trialmatch_ops.memory.protocol_store import TrialProtocolStore
from trialmatch_ops.observability.logging_config import (
    configure_structured_logging,
    get_structured_logger,
    log_tool_intent,
    log_tool_outcome,
)
from trialmatch_ops.observability.tracing import (
    context_with_span,
    extract_span_trace_id,
    get_tracer,
)


class TestMemoryRoutingAndObservability(unittest.TestCase):
    def test_strategic_model_routing_selects_fast_and_reasoning_tiers(self) -> None:
        cfg = load_config()
        router = ModelRouter(cfg)
        fast_extract = router.select_model(TaskComplexity.FAST_EXTRACTION)
        fast_numeric = router.select_model(TaskComplexity.NUMERIC_FILTERING)
        deep_reason = router.select_model(TaskComplexity.CLINICAL_REASONING)
        deep_synth = router.select_model(TaskComplexity.COORDINATOR_SYNTHESIS)
        self.assertEqual(fast_extract, cfg.fast_model)
        self.assertEqual(fast_numeric, cfg.fast_model)
        self.assertEqual(deep_reason, cfg.reasoning_model)
        self.assertEqual(deep_synth, cfg.reasoning_model)
        self.assertNotEqual(fast_extract, deep_reason)
        self.assertIn("flash", fast_extract.lower())

    def test_persistent_protocol_vector_store_ranks_relevant_trials(self) -> None:
        store = TrialProtocolStore(db_path=":memory:")
        try:
            backend, matches = store.search_protocols(
                "ulcerative colitis biologic refractory modified mayo score",
                therapeutic_area="all",
                max_results=2,
            )
            self.assertEqual(backend, "sqlite_vector_store")
            self.assertEqual(matches[0]["trial_id"], "NCT-SYNTH-2026-004")
            self.assertGreater(matches[0]["relevance_score"], 0.0)
        finally:
            store.close()

    def test_history_compaction_bounds_token_growth(self) -> None:
        long_history = [f"Turn {i}: " + ("clinical note detail " * 30) for i in range(12)]
        compacted = compact_history_window(long_history, max_tokens=400, keep_recent=3)
        self.assertEqual(len(compacted), 4)  # 1 compacted digest + 3 recent turns
        self.assertTrue(compacted[0].startswith("[COMPACTED_HISTORY (9 earlier turns)]:"))
        self.assertEqual(compacted[-1], long_history[-1])

    def test_async_memory_consolidator_runs_in_background_and_redacts_phi(self) -> None:
        async def _run() -> None:
            store = TrialProtocolStore(db_path=":memory:")
            consolidator = AsyncMemoryConsolidator(protocol_store=store)
            try:
                await consolidator.schedule(
                    MemoryConsolidationJob(
                        session_id="sess-test-1",
                        candidate_id="SYNTH-PT-001",
                        raw_notes=[
                            "Patient Name: Alex Sample, SSN: 123-45-6789 screened for NCT-SYNTH-2026-001.",
                            "Numeric exclusion check passed with eGFR 74 mL/min.",
                        ],
                    )
                )
                await consolidator.drain(timeout_seconds=3.0)
                self.assertEqual(consolidator.processed_count, 1)
                memories = store.list_consolidated_memories(session_id="sess-test-1")
                self.assertEqual(len(memories), 1)
                self.assertNotIn("123-45-6789", memories[0]["summary"])
                self.assertNotIn("Alex Sample", memories[0]["summary"])
                self.assertIn("NCT-SYNTH-2026-001", memories[0]["summary"])
            finally:
                await consolidator.shutdown()
                store.close()

        asyncio.run(_run())

    def test_structured_json_logging_captures_intent_and_outcome_without_phi(self) -> None:
        buf = io.StringIO()
        configure_structured_logging(level="INFO", stream=buf, force=True)
        logger = get_structured_logger("trialmatch_ops.test_logger")

        log_tool_intent(
            logger,
            agent_name="deid_cohort_parser_agent",
            tool_name="parse_and_deidentify_patient_profile",
            tool_args={"raw_clinical_note": "SSN: 123-45-6789 Stage IV NSCLC"},
            session_id="sess-obs-1",
            invocation_id="inv-obs-1",
            trace_id="0123456789abcdef0123456789abcdef",
        )
        log_tool_outcome(
            logger,
            agent_name="deid_cohort_parser_agent",
            tool_name="parse_and_deidentify_patient_profile",
            outcome_status="success",
            latency_ms=14.25,
            session_id="sess-obs-1",
            invocation_id="inv-obs-1",
            result_summary={"candidate_id": "SYNTH-PT-001"},
            trace_id="0123456789abcdef0123456789abcdef",
        )

        lines = [line for line in buf.getvalue().strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        intent_record = json.loads(lines[0])
        outcome_record = json.loads(lines[1])

        self.assertEqual(intent_record["phase"], "INTENT")
        self.assertEqual(outcome_record["phase"], "OUTCOME")
        self.assertEqual(outcome_record["outcome_status"], "success")
        self.assertNotIn("123-45-6789", lines[0])
        self.assertIn("[REDACTED_SSN]", lines[0])

    def test_distributed_tracing_extracts_trace_id_and_links_parent_span(self) -> None:
        class _FakeSpan:
            def get_span_context(self):
                return type("_Ctx", (), {"trace_id": 0x1234567890ABCDEF1234567890ABCDEF})()

        self.assertEqual(
            extract_span_trace_id(_FakeSpan()),
            "1234567890abcdef1234567890abcdef",
        )
        tracer = get_tracer("trialmatch_ops.test_tracer")
        parent = tracer.start_span("trialmatch.invocation")
        parent_ctx = context_with_span(parent)
        child = tracer.start_span("trialmatch.tool.sample", context=parent_ctx)
        child.end()
        parent.end()


if __name__ == "__main__":
    unittest.main()
