"""Asynchronous background memory consolidation & sliding-window history compaction.

Prevents expensive memory extraction, PHI redaction, and database/Memory-Bank
writes from blocking coordinator turns by offloading consolidation onto a
background `asyncio` worker queue.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from trialmatch_ops.memory.protocol_store import TrialProtocolStore
from trialmatch_ops.observability.logging_config import get_structured_logger
from trialmatch_ops.security.phi_redactor import PhiRedactor

logger = get_structured_logger("trialmatch_ops.memory.async_memory")


@dataclass(frozen=True)
class MemoryConsolidationJob:
    """Queued unit of background memory consolidation work."""

    session_id: str
    candidate_id: str
    raw_notes: list[str]
    adk_session: Any | None = None
    adk_memory_service: Any | None = None


def compact_history_window(
    messages: list[str],
    *,
    max_tokens: int = 1200,
    keep_recent: int = 4,
) -> list[str]:
    """Deterministically compacts conversation history under a token budget.

    Complements ADK's `EventsCompactionConfig` (`LlmEventSummarizer`) by
    enforcing a hard sliding-window + summary compression guarantee when
    consolidating multi-turn clinical screening transcripts.

    Args:
        messages: Chronological list of turn strings.
        max_tokens: Approximate maximum token budget (estimated at ~4 chars/token).
        keep_recent: Minimum number of most-recent turns preserved verbatim.

    Returns:
        Compacted list of turns staying within the target token budget.
    """
    if not messages:
        return []

    def _estimate_tokens(items: list[str]) -> int:
        return sum(max(1, len(m) // 4) for m in items)

    if _estimate_tokens(messages) <= max_tokens:
        return list(messages)

    split_idx = max(0, len(messages) - max(1, keep_recent))
    older = messages[:split_idx]
    recent = messages[split_idx:]

    if not older:
        return [m[: max_tokens * 4] for m in recent]

    # Summarize older turns into a single compact digest bullet.
    digest_snippets = [turn.strip().replace("\n", " ")[:120] for turn in older]
    compacted_header = (
        f"[COMPACTED_HISTORY ({len(older)} earlier turns)]: "
        + " | ".join(digest_snippets)
    )
    max_header_chars = max(200, (max_tokens - _estimate_tokens(recent)) * 4)
    if len(compacted_header) > max_header_chars:
        compacted_header = compacted_header[: max_header_chars - 3] + "..."

    return [compacted_header, *recent]


class AsyncMemoryConsolidator:
    """Non-blocking asyncio background worker for long-term memory consolidation."""

    def __init__(
        self,
        protocol_store: TrialProtocolStore,
        *,
        redactor: PhiRedactor | None = None,
        max_queue_size: int = 100,
    ) -> None:
        self._store = protocol_store
        self._redactor = redactor or PhiRedactor()
        self._queue: asyncio.Queue[MemoryConsolidationJob] = asyncio.Queue(
            maxsize=max_queue_size
        )
        self._worker_task: asyncio.Task[None] | None = None
        self._processed_count: int = 0

    @property
    def processed_count(self) -> int:
        return self._processed_count

    def ensure_started(self) -> None:
        """Starts the background asyncio consumer loop if not already running."""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(
                self._worker_loop(), name="trialmatch-async-memory-worker"
            )

    async def schedule(self, job: MemoryConsolidationJob) -> None:
        """Enqueues a memory consolidation job immediately without blocking UI."""
        self.ensure_started()
        await self._queue.put(job)
        logger.info(
            "async_memory_job_scheduled",
            session_id=job.session_id,
            candidate_id=job.candidate_id,
            queue_depth=self._queue.qsize(),
        )

    async def _process_job(self, job: MemoryConsolidationJob) -> None:
        compacted = compact_history_window(job.raw_notes, max_tokens=800, keep_recent=3)
        joined = "\n".join(compacted)
        redaction = self._redactor.redact_text(joined)

        memory_id = await asyncio.to_thread(
            self._store.save_consolidated_memory,
            session_id=job.session_id,
            candidate_id=job.candidate_id,
            summary=redaction.redacted_text,
        )

        if job.adk_memory_service is not None and job.adk_session is not None:
            try:
                await job.adk_memory_service.add_session_to_memory(job.adk_session)
            except Exception as exc:
                logger.warning(
                    "adk_memory_bank_sync_skipped",
                    session_id=job.session_id,
                    reason=str(exc),
                )

        self._processed_count += 1
        logger.info(
            "async_memory_job_completed",
            memory_id=memory_id,
            session_id=job.session_id,
            candidate_id=job.candidate_id,
            phi_redactions=redaction.redaction_count,
        )

    async def _worker_loop(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                await self._process_job(job)
            except Exception as exc:
                logger.error(
                    "async_memory_job_failed",
                    session_id=job.session_id,
                    error=str(exc),
                )
            finally:
                self._queue.task_done()

    async def drain(self, timeout_seconds: float = 5.0) -> None:
        """Waits for all queued background jobs to finish (useful in shutdown/tests)."""
        await asyncio.wait_for(self._queue.join(), timeout=timeout_seconds)

    async def shutdown(self) -> None:
        """Gracefully drains pending memory jobs and stops the background worker."""
        if self._worker_task and not self._worker_task.done():
            await self.drain()
            self._worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._worker_task
