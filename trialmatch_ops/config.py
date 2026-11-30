"""Runtime configuration and Strategic Model Routing for TrialMatch Ops.

Routes latency-sensitive extraction, retrieval, numeric screening, and history
compaction tasks to a lightweight Flash-Lite model (`gemini-3.5-flash-lite`)
while reserving deep reasoning (`gemini-4-neon`) for nuanced clinical inclusion
evaluation and coordinator brief synthesis.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

from trialmatch_ops.security.secret_manager import get_secret_manager_client


class TaskComplexity(StrEnum):
    """Workload classes mapped to distinct Gemini model tiers."""

    FAST_EXTRACTION = "fast_extraction"
    NUMERIC_FILTERING = "numeric_filtering"
    PROTOCOL_RETRIEVAL = "protocol_retrieval"
    HISTORY_COMPACTION = "history_compaction"
    CLINICAL_REASONING = "clinical_reasoning"
    COORDINATOR_SYNTHESIS = "coordinator_synthesis"


@dataclass(frozen=True)
class TrialMatchConfig:
    """Validated runtime settings loaded from environment + Secret Manager."""

    project_id: str
    location: str
    use_vertex_ai: bool
    fast_model: str
    reasoning_model: str
    session_db_url: str
    protocol_db_path: str
    agent_engine_id: str
    vertex_search_datastore_id: str
    enable_cloud_dlp: bool
    enable_model_armor: bool
    model_armor_template_id: str
    enable_cloud_trace: bool
    log_level: str
    google_api_key_secret_id: str
    session_db_url_secret_id: str

    def resolve_gemini_api_key(self) -> str | None:
        """Resolves optional Gemini API key via Secret Manager (never hardcoded)."""
        if self.use_vertex_ai:
            return None
        sm = get_secret_manager_client(self.project_id)
        return sm.get_secret(
            self.google_api_key_secret_id,
            env_fallback="GOOGLE_API_KEY",
            required=False,
        )

    def resolve_session_db_url(self) -> str:
        """Resolves persistent session DB URL via Secret Manager or local SQLite."""
        sm = get_secret_manager_client(self.project_id)
        secret_url = sm.get_secret(
            self.session_db_url_secret_id,
            env_fallback="TRIALMATCH_SESSION_DB_URL",
            required=False,
        )
        return secret_url or self.session_db_url


class ModelRouter:
    """Strategic Model Router selecting Flash vs. Pro by clinical task tier."""

    _FAST_TIERS: frozenset[TaskComplexity] = frozenset(
        {
            TaskComplexity.FAST_EXTRACTION,
            TaskComplexity.NUMERIC_FILTERING,
            TaskComplexity.PROTOCOL_RETRIEVAL,
            TaskComplexity.HISTORY_COMPACTION,
        }
    )

    def __init__(self, config: TrialMatchConfig) -> None:
        self._config = config

    def select_model(self, task: TaskComplexity) -> str:
        """Returns the optimal Gemini model ID for the requested task tier."""
        if task in self._FAST_TIERS:
            return self._config.fast_model
        return self._config.reasoning_model


@lru_cache(maxsize=1)
def load_config() -> TrialMatchConfig:
    """Loads TrialMatchConfig from environment variables with safe defaults."""
    return TrialMatchConfig(
        project_id=os.getenv("GOOGLE_CLOUD_PROJECT", ""),
        location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
        use_vertex_ai=os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "TRUE").upper() == "TRUE",
        fast_model=os.getenv("TRIALMATCH_FAST_MODEL", "gemini-3.5-flash-lite"),
        reasoning_model=os.getenv("TRIALMATCH_REASONING_MODEL", "gemini-4-neon"),
        session_db_url=os.getenv(
            "TRIALMATCH_SESSION_DB_URL",
            "sqlite+aiosqlite:///./trialmatch_sessions.db",
        ),
        protocol_db_path=os.getenv(
            "TRIALMATCH_PROTOCOL_DB_PATH",
            "./trialmatch_protocols.db",
        ),
        agent_engine_id=os.getenv("TRIALMATCH_AGENT_ENGINE_ID", ""),
        vertex_search_datastore_id=os.getenv(
            "TRIALMATCH_VERTEX_SEARCH_DATASTORE_ID", ""
        ),
        enable_cloud_dlp=os.getenv("TRIALMATCH_ENABLE_CLOUD_DLP", "FALSE").upper()
        == "TRUE",
        enable_model_armor=os.getenv("TRIALMATCH_ENABLE_MODEL_ARMOR", "FALSE").upper()
        == "TRUE",
        model_armor_template_id=os.getenv("TRIALMATCH_MODEL_ARMOR_TEMPLATE_ID", ""),
        enable_cloud_trace=os.getenv("TRIALMATCH_ENABLE_CLOUD_TRACE", "FALSE").upper()
        == "TRUE",
        log_level=os.getenv("TRIALMATCH_LOG_LEVEL", "INFO"),
        google_api_key_secret_id=os.getenv(
            "GOOGLE_API_KEY_SECRET_ID", "trialmatch-gemini-api-key"
        ),
        session_db_url_secret_id=os.getenv(
            "SESSION_DB_URL_SECRET_ID", "trialmatch-session-db-url"
        ),
    )
