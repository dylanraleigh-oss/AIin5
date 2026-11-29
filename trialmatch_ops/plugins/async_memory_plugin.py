"""ADK Async Memory Plugin: Non-blocking background memory consolidation.

Hooks into `after_run_callback` to push de-identified screening context onto
`AsyncMemoryConsolidator`'s background `asyncio.Queue` so memory extraction,
compaction, and Vertex AI Memory Bank syncing never block the user response.
"""

from __future__ import annotations

from typing import Any

from google.adk.plugins.base_plugin import BasePlugin

from trialmatch_ops.memory.async_memory import (
    AsyncMemoryConsolidator,
    MemoryConsolidationJob,
)
from trialmatch_ops.observability.logging_config import get_structured_logger


class AsyncMemoryPlugin(BasePlugin):
    """Schedules background memory consolidation at the end of each ADK run."""

    def __init__(self, consolidator: AsyncMemoryConsolidator) -> None:
        super().__init__(name="trialmatch_async_memory_plugin")
        self._consolidator = consolidator
        self._logger = get_structured_logger("trialmatch_ops.async_memory_plugin")

    async def after_run_callback(self, *, invocation_context: Any) -> None:
        session = getattr(invocation_context, "session", None)
        if session is None:
            return

        session_id = str(getattr(session, "id", "unknown"))
        state = getattr(session, "state", {}) or {}
        candidate_id = str(state.get("active_candidate_id", "SYNTH-UNKNOWN"))

        notes: list[str] = []
        for event in getattr(session, "events", []) or []:
            content = getattr(event, "content", None)
            for part in getattr(content, "parts", None) or []:
                text = getattr(part, "text", None)
                if isinstance(text, str) and text.strip():
                    author = getattr(event, "author", "unknown")
                    notes.append(f"[{author}] {text.strip()}")

        if not notes:
            return

        job = MemoryConsolidationJob(
            session_id=session_id,
            candidate_id=candidate_id,
            raw_notes=notes,
            adk_session=session,
            adk_memory_service=getattr(invocation_context, "memory_service", None),
        )
        await self._consolidator.schedule(job)

    async def close(self) -> None:
        await self._consolidator.shutdown()
