"""ADK Persistent Session & Long-Term Memory Service Factories.

Configures:
- `DatabaseSessionService` backed by SQLite (`aiosqlite`) locally or Cloud SQL
  PostgreSQL (`asyncpg`) in Google Cloud for durable cross-turn session state.
- `VertexAiMemoryBankService` when deployed to Vertex AI Agent Engine, with a
  local `InMemoryMemoryService` fallback for offline development.
"""

from __future__ import annotations

from typing import Any

from trialmatch_ops.config import TrialMatchConfig
from trialmatch_ops.observability.logging_config import get_structured_logger

logger = get_structured_logger("trialmatch_ops.memory.session_factory")


def build_session_service(config: TrialMatchConfig) -> Any:
    """Builds a persistent ADK DatabaseSessionService (SQLite or Cloud SQL)."""
    from google.adk.sessions import DatabaseSessionService  # type: ignore[import-untyped]

    db_url = config.resolve_session_db_url()
    logger.info(
        "initializing_persistent_session_service",
        backend="DatabaseSessionService",
        driver=db_url.split("://", 1)[0],
    )
    return DatabaseSessionService(db_url=db_url)


def build_memory_service(config: TrialMatchConfig) -> Any:
    """Builds VertexAiMemoryBankService in GCP or InMemoryMemoryService locally."""
    if config.project_id and config.agent_engine_id:
        from google.adk.memory import (  # type: ignore[import-untyped]
            VertexAiMemoryBankService,
        )

        logger.info(
            "initializing_memory_service",
            backend="VertexAiMemoryBankService",
            location=config.location,
        )
        return VertexAiMemoryBankService(
            project=config.project_id,
            location=config.location,
            agent_engine_id=config.agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService  # type: ignore[import-untyped]

    logger.info(
        "initializing_memory_service",
        backend="InMemoryMemoryService",
        note="Set TRIALMATCH_AGENT_ENGINE_ID to enable Vertex AI Memory Bank.",
    )
    return InMemoryMemoryService()
