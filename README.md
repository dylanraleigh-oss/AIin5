# TrialMatch Ops — Clinical Trial Eligibility & Site Screening Copilot

> **Synthetic Data & Safety Disclaimer:** All clinical trial protocols (`NCT-SYNTH-*`), medical sites, and candidate profiles in this repository are **100% synthetic and fictional**, created strictly for educational demonstration of enterprise AgentOps patterns with the Google Agent Development Kit (ADK). This project contains **zero real PHI, zero customer data, and zero hardcoded credentials**, and does **not** provide medical diagnosis or clinical advice.

---

## Problem & Solution

**Problem:** Clinical research coordinators (CRCs) spend hours per candidate manually reading unstructured patient charts, cross-referencing multi-page clinical trial inclusion/exclusion protocols, checking numeric laboratory cutoffs, flagging missing baseline labs, and scrubbing protected health information (PHI) before site screening handoffs.

**Solution:** **TrialMatch Ops** is a multi-agent Google ADK copilot that automates synthetic clinical trial pre-screening while enforcing strict healthcare governance:
1. **De-identifies first:** Scrubs direct PHI/PII via Google Cloud DLP (Sensitive Data Protection API) + deterministic HIPAA Safe Harbor defense-in-depth before reasoning, logging, or memory writes.
2. **Parallel hybrid screening:** Concurrently runs a fast deterministic numeric exclusion screener (**Gemini 3.5 Flash-Lite**) alongside a nuanced clinical inclusion reasoner (**Gemini 4 Neon**).
3. **Human-in-the-Loop (HITL) control:** Synthesizes a cited Coordinator Screening Brief with a Missing-Labs Checklist and enforces a mandatory ADK `request_confirmation` gate before persisting any candidate to the site screening queue.

---

## Multi-Agent Architecture

```mermaid
flowchart TD
    User["Clinical Research Coordinator<br/>(Synthetic Candidate Note / Query)"] --> GuardIn["ClinicalGuardrailsPlugin<br/>(Prompt Injection, HITL Bypass, Model Armor)"]
    GuardIn --> Root["trialmatch_coordinator_agent<br/>(Root Coordinator — Gemini 3.5 Flash-Lite)"]

    Root -->|"Quick Lookup"| DirectTools["search_clinical_trial_protocols<br/>retrieve_site_screening_history"]
    Root -->|"Screen Candidate"| Pipeline["trialmatch_screening_pipeline<br/>(ADK SequentialAgent)"]

    subgraph Pipeline["Sequential Screening Pipeline"]
        S1["1. deid_cohort_parser_agent<br/>(Gemini 3.5 Flash-Lite)<br/>PHI Redaction + Protocol Retrieval"]
        S2["2. parallel_eligibility_screeners<br/>(ADK ParallelAgent)"]
        S2A["2A. numeric_exclusion_screener_agent<br/>(Gemini 3.5 Flash-Lite)<br/>Deterministic Age/Lab Thresholds"]
        S2B["2B. clinical_inclusion_reasoner_agent<br/>(Gemini 4 Neon)<br/>Qualitative Criteria & Citations"]
        S3["3. coordinator_brief_and_enrollment_agent<br/>(Gemini 4 Neon)<br/>Ranked Brief + Missing-Lab Checklist + HITL Gate"]

        S1 --> S2
        S2 --> S2A
        S2 --> S2B
        S2A --> S3
        S2B --> S3
    end

    S3 -->|"High-Stakes Action"| HITL{"ADK HITL Gate<br/>tool_context.request_confirmation()"}
    HITL -->|"Approved"| DB["Persistent Storage<br/>DatabaseSessionService + SQLite/Vertex AI Search"]
    S3 --> GuardOut["ClinicalGuardrailsPlugin<br/>(Self-Eval PHI Leak & Non-Diagnostic Check)"]

    Pipeline -.->|"before_tool / after_tool / on_event"| Obs["AgentObservabilityPlugin<br/>Structured JSON Logs (Intent vs. Outcome) + OpenTelemetry Cloud Trace"]
    Pipeline -.->|"after_run (non-blocking)"| AsyncMem["AsyncMemoryPlugin + AsyncMemoryConsolidator<br/>asyncio Queue -> PHI Scrub -> Compact -> Memory Bank / DB"]
```

---

## AgentOps Code Review Matrix (95-Point Evidence Map)

| Category | Criterion | Implementation Evidence |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | [`trialmatch_ops/tools/screening_tools.py`](trialmatch_ops/tools/screening_tools.py) — Google-style docstrings covering clinical scope, all parameters, return schemas, and recovery behavior on all 5 tools. |
| | Descriptive Naming | `parse_and_deidentify_patient_profile`, `search_clinical_trial_protocols`, `evaluate_numeric_exclusion_criteria`, `retrieve_site_screening_history`, `enqueue_candidate_for_coordinator_screening`. |
| | Explicit JSON Schemas | [`trialmatch_ops/schemas.py`](trialmatch_ops/schemas.py) — Strict Pydantic v2 `StrictSchema` (`extra="forbid"`, bounded numeric fields, `Literal` enums, `export_tool_json_schemas()`). |
| | Guided Error Handling | `GuidedToolError` envelope in [`trialmatch_ops/schemas.py`](trialmatch_ops/schemas.py) & [`trialmatch_ops/tools/screening_tools.py`](trialmatch_ops/tools/screening_tools.py) returning `error_code`, `recovery_instructions`, and `valid_options` to the LLM. |
| **2. Context & Memory** | Robust System Instructions | [`trialmatch_ops/prompts.py`](trialmatch_ops/prompts.py) — Explicit `SYSTEM_CONSTITUTION` (persona, non-diagnostic boundary, PHI rules, citation rules, HITL mandate) shared across all sub-agents. |
| | History Compaction | `EventsCompactionConfig` (sliding window + token threshold) & `ContextCacheConfig` in [`trialmatch_ops/agent.py`](trialmatch_ops/agent.py) + `compact_history_window()` in [`trialmatch_ops/memory/async_memory.py`](trialmatch_ops/memory/async_memory.py). |
| | Persistent Session State | [`trialmatch_ops/memory/session_factory.py`](trialmatch_ops/memory/session_factory.py) (`DatabaseSessionService` for SQLite / Cloud SQL PostgreSQL + `VertexAiMemoryBankService`) and [`trialmatch_ops/memory/protocol_store.py`](trialmatch_ops/memory/protocol_store.py) (SQLite vector store + Vertex AI Search). |
| | Async Memory Operations | [`trialmatch_ops/memory/async_memory.py`](trialmatch_ops/memory/async_memory.py) & [`trialmatch_ops/plugins/async_memory_plugin.py`](trialmatch_ops/plugins/async_memory_plugin.py) — non-blocking `asyncio.Queue` + background worker scheduled in `after_run_callback`. |
| **3. Orchestration & Logic** | Multi-Agent Patterns | [`trialmatch_ops/agent.py`](trialmatch_ops/agent.py) — ADK Root Coordinator + `SequentialAgent` + `ParallelAgent` composing 4 specialized `LlmAgent`s. |
| | Strategic Model Routing | [`trialmatch_ops/config.py`](trialmatch_ops/config.py) (`ModelRouter` & `TaskComplexity`) — routes fast parsing/filtering to `gemini-3.5-flash-lite` and clinical inclusion reasoning/synthesis to `gemini-4-neon`. |
| | Guardrails & Policy Plugins | [`trialmatch_ops/plugins/guardrails_plugin.py`](trialmatch_ops/plugins/guardrails_plugin.py) — ADK `BasePlugin` blocking prompt injections / HITL bypasses (`before_model_callback`, optional Google Cloud Model Armor) + automated output self-evaluation (`after_model_callback`). |
| | Human-in-the-Loop Hooks | `enqueue_candidate_for_coordinator_screening` in [`trialmatch_ops/tools/screening_tools.py`](trialmatch_ops/tools/screening_tools.py) calling `tool_context.request_confirmation(...)` with `ResumabilityConfig(is_resumable=True)` on `App`. |
| **4. Observability & Tracing** | Structured JSON Logging | [`trialmatch_ops/observability/logging_config.py`](trialmatch_ops/observability/logging_config.py) — `structlog` JSON renderer (Cloud Logging compatible `severity`/`timestamp`) with mandatory PHI-scrubbing processor. |
| | Intent vs. Outcome Capture | [`trialmatch_ops/plugins/observability_plugin.py`](trialmatch_ops/plugins/observability_plugin.py) — logs explicit `phase="INTENT"` in `before_tool_callback` and `phase="OUTCOME"` (with latency & status) in `after_tool_callback` / `on_tool_error_callback`. |
| | Distributed Tracing | [`trialmatch_ops/observability/tracing.py`](trialmatch_ops/observability/tracing.py) — OpenTelemetry `TracerProvider` + ADK/GCP `CloudTraceSpanExporter` linking invocation → agent → tool spans. |
| | PII Redaction | [`trialmatch_ops/security/phi_redactor.py`](trialmatch_ops/security/phi_redactor.py) — Google Cloud DLP (`dlp_v2`) + deterministic HIPAA Safe Harbor regex scrubber wired into logging, `on_event_callback`, and async memory pipelines. |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | [`eval/golden_dataset.evalset.json`](eval/golden_dataset.evalset.json), [`eval/eval_config.json`](eval/eval_config.json), [`eval/run_eval_harness.py`](eval/run_eval_harness.py), and [`tests/test_golden_eval_regression.py`](tests/test_golden_eval_regression.py). |
| | Infrastructure as Code | [`terraform/`](terraform/) (`versions.tf`, `variables.tf`, `main.tf`, `outputs.tf`) + [`Dockerfile`](Dockerfile) + [`.github/workflows/ci.yml`](.github/workflows/ci.yml) + Agent Starter Pack CLI workflow below. |
| | Secure Secret Management | [`trialmatch_ops/security/secret_manager.py`](trialmatch_ops/security/secret_manager.py) — Google Cloud Secret Manager (`secretmanager.SecretManagerServiceClient`), zero hardcoded keys, CI secret-leak gate. |

---

## Quickstart

### 1. Local Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Edit .env with your GCP sandbox project ID (never commit .env)
```

### 2. Run Unit Tests & Automated Golden Evaluation Harness
```bash
# Run full unit & regression test suite
pytest tests/

# Run deterministic golden dataset regression evaluation
python -m eval.run_eval_harness --strict

# Run live ADK LLM-as-judge evaluation against Vertex AI (requires GCP auth)
adk eval trialmatch_ops eval/golden_dataset.evalset.json \
  --config_file_path eval/eval_config.json
```

### 3. Run the Agent Locally (ADK Web UI or CLI)
```bash
# Launch the interactive ADK Web UI (supports visual traces & HITL approval prompts)
adk web .

# Or run the interactive terminal CLI with persistent SQLite sessions
python -m trialmatch_ops.main
```

**Sample Synthetic Prompt to Try:**
> Screen candidate `SYNTH-PT-001`: Patient Name: Alex Sample, MRN: MRN-990122, DOB: 1968-04-12, SSN: 123-45-6789, Email: alex.sample@example.org. 58-year-old adult with Stage IV NSCLC harboring EGFR exon 19 deletion. Progressed after first-line osimertinib. Measurable lung lesion on CT. No CNS metastases or ILD. Labs: eGFR 74 mL/min, ECOG 1, ALT 36 U/L, platelets 210 K/uL. If eligible, enqueue for coordinator screening.

---

## Infrastructure as Code & Google Cloud Deployment

### Option A: Terraform (`terraform/`)
```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Set project_id in terraform.tfvars (gitignored)

terraform init
terraform validate
terraform plan
terraform apply
```
After provisioning Secret Manager containers, add secret versions out-of-band (never in Git):
```bash
printf '%s' "postgresql+asyncpg://user:pass@/trialmatch_sessions" | \
  gcloud secrets versions add trialmatch-session-db-url --data-file=-
```

### Option B: Google Cloud ADK CLI & Agent Starter Pack
Deploy directly using the official ADK CLI or enhance with Google's [Agent Starter Pack](https://github.com/GoogleCloudPlatform/agent-starter-pack) CLI for managed **Vertex AI Agent Engine** or **Cloud Run** deployments with CI/CD:
```bash
# Deploy directly to Cloud Run via ADK CLI
adk deploy cloud_run \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="us-central1" \
  --service_name="trialmatch-ops" \
  --with_ui \
  trialmatch_ops

# Or deploy to Vertex AI Agent Engine via ADK CLI
adk deploy agent_engine \
  --project="${GOOGLE_CLOUD_PROJECT}" \
  --region="us-central1" \
  --staging_bucket="gs://${GOOGLE_CLOUD_PROJECT}-trialmatch-staging" \
  --display_name="TrialMatch Ops" \
  trialmatch_ops

# Or scaffold managed IaC + CI/CD via Agent Starter Pack CLI
uvx agent-starter-pack enhance . --adk -d agent_engine
```

---

## Repository Structure

```text
AIin5/
├── trialmatch_ops/
│   ├── agent.py                  # Root Coordinator, SequentialAgent, ParallelAgent, ADK App
│   ├── config.py                 # Settings + Strategic Model Routing (gemini-3.5-flash-lite vs. gemini-4-neon)
│   ├── prompts.py                # System Constitution & per-agent instructions
│   ├── schemas.py                # Strict Pydantic v2 input/output JSON schemas
│   ├── main.py                   # CLI runner with persistent sessions & HITL display
│   ├── data/synthetic_trials.py  # 100% synthetic trial protocols & fictional test notes
│   ├── tools/screening_tools.py  # 5 strictly typed tools + guided error recovery + HITL hook
│   ├── memory/                   # DatabaseSessionService, Vertex AI Search/SQLite vectors, Async consolidator
│   ├── plugins/                  # Observability, Clinical Guardrails + Self-Eval, Async Memory plugins
│   ├── observability/            # structlog JSON logging + OpenTelemetry Cloud Trace
│   └── security/                 # Cloud DLP PHI redactor + Secret Manager client
├── eval/                         # ADK golden EvalSet JSON, eval_config.json, regression harness
├── tests/                        # Unit, guardrail, memory, observability & golden regression tests
├── terraform/                    # GCP APIs, IAM, Secret Manager, Cloud SQL, Vertex AI Search, Cloud Run
├── Dockerfile                    # Hardened non-root ADK API server image
└── .github/workflows/ci.yml      # Secret check, Ruff lint, pytest, golden eval, Terraform validate
```

## License
Apache-2.0
