"""TrialMatch Ops Multi-Agent ADK Orchestration & App Definition.

Architecture (ADK Coordinator + SequentialAgent + ParallelAgent):
    trialmatch_coordinator_agent (Root Coordinator — Gemini 3.5 Flash-Lite)
      ├── Direct read tools: search_clinical_trial_protocols, retrieve_site_screening_history
      └── trialmatch_screening_pipeline (SequentialAgent)
            ├── 1. deid_cohort_parser_agent (Gemini 3.5 Flash-Lite — PHI scrubbing + protocol retrieval)
            ├── 2. parallel_eligibility_screeners (ParallelAgent)
            │     ├── numeric_exclusion_screener_agent (Gemini 3.5 Flash-Lite — deterministic thresholds)
            │     └── clinical_inclusion_reasoner_agent (Gemini 4 Neon — nuanced clinical reasoning)
            └── 3. coordinator_brief_and_enrollment_agent (Gemini 4 Neon — ranked brief + HITL gate)

App-Level AgentOps Configuration:
- `EventsCompactionConfig`: Sliding-window + token-threshold history compaction.
- `ContextCacheConfig`: Reusable protocol & constitution context caching on GCP.
- `ResumabilityConfig(is_resumable=True)`: Supports ADK HITL pause & resume.
- `plugins`: AgentObservabilityPlugin, ClinicalGuardrailsPlugin, AsyncMemoryPlugin.
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig, ResumabilityConfig
from google.genai import types as genai_types

from trialmatch_ops.config import ModelRouter, TaskComplexity, load_config
from trialmatch_ops.memory.async_memory import AsyncMemoryConsolidator
from trialmatch_ops.memory.protocol_store import get_protocol_store
from trialmatch_ops.observability.logging_config import configure_structured_logging
from trialmatch_ops.observability.tracing import configure_distributed_tracing
from trialmatch_ops.plugins.async_memory_plugin import AsyncMemoryPlugin
from trialmatch_ops.plugins.guardrails_plugin import ClinicalGuardrailsPlugin
from trialmatch_ops.plugins.observability_plugin import AgentObservabilityPlugin
from trialmatch_ops.prompts import (
    CLINICAL_INCLUSION_REASONER_INSTRUCTION,
    COORDINATOR_BRIEF_INSTRUCTION,
    DEID_COHORT_PARSER_INSTRUCTION,
    NUMERIC_EXCLUSION_SCREENER_INSTRUCTION,
    ROOT_COORDINATOR_INSTRUCTION,
)
from trialmatch_ops.security.phi_redactor import PhiRedactor
from trialmatch_ops.tools.screening_tools import (
    enqueue_candidate_for_coordinator_screening,
    evaluate_numeric_exclusion_criteria,
    parse_and_deidentify_patient_profile,
    retrieve_site_screening_history,
    search_clinical_trial_protocols,
)


def build_trialmatch_app() -> tuple[App, LlmAgent]:
    """Constructs the complete multi-agent ADK App with all AgentOps plugins."""
    config = load_config()
    configure_structured_logging(level=config.log_level)
    configure_distributed_tracing(
        project_id=config.project_id,
        enable_cloud_trace=config.enable_cloud_trace,
    )

    router = ModelRouter(config)
    fast_model = router.select_model(TaskComplexity.FAST_EXTRACTION)
    reasoning_model = router.select_model(TaskComplexity.CLINICAL_REASONING)

    redactor = PhiRedactor(
        project_id=config.project_id,
        enable_cloud_dlp=config.enable_cloud_dlp,
    )
    protocol_store = get_protocol_store(config.protocol_db_path)
    async_consolidator = AsyncMemoryConsolidator(
        protocol_store=protocol_store,
        redactor=redactor,
    )

    deterministic_gen_cfg = genai_types.GenerateContentConfig(
        temperature=0.1,
        max_output_tokens=4096,
    )
    reasoning_gen_cfg = genai_types.GenerateContentConfig(
        temperature=0.2,
        max_output_tokens=8192,
    )

    # Stage 1: Fast intake, PHI redaction, and persistent protocol search (Fast tier)
    deid_cohort_parser_agent = LlmAgent(
        name="deid_cohort_parser_agent",
        model=fast_model,
        description=(
            "Scrubs direct PHI/PII from synthetic clinical notes, extracts "
            "structured lab values, and searches active trial protocols."
        ),
        instruction=DEID_COHORT_PARSER_INSTRUCTION,
        generate_content_config=deterministic_gen_cfg,
        tools=[
            parse_and_deidentify_patient_profile,
            search_clinical_trial_protocols,
        ],
        output_key="deidentified_cohort_context",
    )

    # Stage 2A (Parallel): Fast deterministic numeric exclusion screening (Fast tier)
    numeric_exclusion_screener_agent = LlmAgent(
        name="numeric_exclusion_screener_agent",
        model=router.select_model(TaskComplexity.NUMERIC_FILTERING),
        description=(
            "Rapidly evaluates deterministic numeric age and lab exclusion "
            "thresholds and flags missing baseline lab tests."
        ),
        instruction=NUMERIC_EXCLUSION_SCREENER_INSTRUCTION,
        generate_content_config=deterministic_gen_cfg,
        tools=[evaluate_numeric_exclusion_criteria],
        output_key="numeric_exclusion_report",
    )

    # Stage 2B (Parallel): Deep nuanced clinical inclusion reasoning (Reasoning tier)
    clinical_inclusion_reasoner_agent = LlmAgent(
        name="clinical_inclusion_reasoner_agent",
        model=reasoning_model,
        description=(
            "Performs nuanced clinical evaluation of qualitative protocol "
            "inclusion and exclusion criteria with explicit citations."
        ),
        instruction=CLINICAL_INCLUSION_REASONER_INSTRUCTION,
        generate_content_config=reasoning_gen_cfg,
        output_key="clinical_inclusion_report",
    )

    parallel_eligibility_screeners = ParallelAgent(
        name="parallel_eligibility_screeners",
        description=(
            "Concurrently executes deterministic numeric exclusion filtering "
            "(Gemini 3.5 Flash-Lite) and nuanced qualitative inclusion reasoning "
            "(Gemini 4 Neon)."
        ),
        sub_agents=[
            numeric_exclusion_screener_agent,
            clinical_inclusion_reasoner_agent,
        ],
    )

    # Stage 3: Coordinator brief synthesis + HITL screening enrollment hook (Reasoning tier)
    coordinator_brief_and_enrollment_agent = LlmAgent(
        name="coordinator_brief_and_enrollment_agent",
        model=router.select_model(TaskComplexity.COORDINATOR_SYNTHESIS),
        description=(
            "Synthesizes ranked trial match report, missing-lab checklist, and "
            "triggers the Human-in-the-Loop confirmation gate for enrollment."
        ),
        instruction=COORDINATOR_BRIEF_INSTRUCTION,
        generate_content_config=reasoning_gen_cfg,
        tools=[
            retrieve_site_screening_history,
            enqueue_candidate_for_coordinator_screening,
        ],
        output_key="coordinator_screening_brief",
    )

    # Sequential multi-agent screening pipeline
    trialmatch_screening_pipeline = SequentialAgent(
        name="trialmatch_screening_pipeline",
        description=(
            "End-to-end synthetic clinical trial screening pipeline: "
            "De-identification -> Parallel Eligibility Screening -> Coordinator Brief & HITL."
        ),
        sub_agents=[
            deid_cohort_parser_agent,
            parallel_eligibility_screeners,
            coordinator_brief_and_enrollment_agent,
        ],
    )

    # Root Coordinator Agent
    coordinator_agent = LlmAgent(
        name="trialmatch_coordinator_agent",
        model=fast_model,
        description=(
            "Root coordinator routing clinical trial candidate screening to the "
            "multi-agent pipeline and handling quick protocol/history queries."
        ),
        instruction=ROOT_COORDINATOR_INSTRUCTION,
        generate_content_config=deterministic_gen_cfg,
        tools=[
            search_clinical_trial_protocols,
            retrieve_site_screening_history,
        ],
        sub_agents=[trialmatch_screening_pipeline],
    )

    # Application container with Compaction, Caching, Resumability (HITL), and Plugins
    adk_app = App(
        name="trialmatch_ops",
        root_agent=coordinator_agent,
        plugins=[
            AgentObservabilityPlugin(redactor=redactor),
            ClinicalGuardrailsPlugin(
                project_id=config.project_id,
                location=config.location,
                enable_model_armor=config.enable_model_armor,
                model_armor_template_id=config.model_armor_template_id,
                redactor=redactor,
            ),
            AsyncMemoryPlugin(consolidator=async_consolidator),
        ],
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=4,
            overlap_size=1,
            token_threshold=12000,
            event_retention_size=4,
        ),
        context_cache_config=ContextCacheConfig(
            cache_intervals=10,
            ttl_seconds=1800,
            min_tokens=2048,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return adk_app, coordinator_agent


app, root_agent = build_trialmatch_app()
