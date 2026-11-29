"""Persistent SQLite vector protocol store with Vertex AI Search integration.

Stores synthetic clinical trial protocols with term-frequency vector embeddings
for cosine-similarity retrieval, persists coordinator-approved screening queue
entries, and stores PHI-scrubbed long-term screening memories. When
`TRIALMATCH_VERTEX_SEARCH_DATASTORE_ID` is configured, protocol search queries
Google Cloud Vertex AI Search (`discoveryengine_v1`) first and enriches results
from the persistent SQLite store.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import uuid
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from trialmatch_ops.data.synthetic_trials import SYNTHETIC_TRIAL_PROTOCOLS
from trialmatch_ops.security.phi_redactor import PhiRedactor

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> Counter[str]:
    return Counter(_TOKEN_RE.findall(text.lower()))


def _cosine_similarity(vec_a: Counter[str], vec_b: Counter[str]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    shared = set(vec_a).intersection(vec_b)
    if not shared:
        return 0.0
    dot = sum(vec_a[t] * vec_b[t] for t in shared)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return round(min(1.0, dot / (norm_a * norm_b)), 4)


class TrialProtocolStore:
    """Persistent database & vector-similarity store for clinical trial screening."""

    def __init__(
        self,
        db_path: str = "./trialmatch_protocols.db",
        *,
        project_id: str | None = None,
        vertex_search_datastore_id: str | None = None,
        redactor: PhiRedactor | None = None,
    ) -> None:
        self._db_path = db_path
        self._project_id = project_id or os.getenv("GOOGLE_CLOUD_PROJECT", "")
        self._vertex_datastore_id = vertex_search_datastore_id or os.getenv(
            "TRIALMATCH_VERTEX_SEARCH_DATASTORE_ID", ""
        )
        self._redactor = redactor or PhiRedactor(project_id=self._project_id)
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_synthetic_protocols()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS trial_protocols (
                    trial_id TEXT PRIMARY KEY,
                    therapeutic_area TEXT NOT NULL,
                    protocol_json TEXT NOT NULL,
                    search_vector_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS screening_queue (
                    record_id TEXT PRIMARY KEY,
                    candidate_id TEXT NOT NULL,
                    trial_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    match_confidence TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    missing_labs_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS consolidated_memories (
                    memory_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _seed_synthetic_protocols(self) -> None:
        with self._conn:
            for protocol in SYNTHETIC_TRIAL_PROTOCOLS:
                corpus_text = " ".join(
                    [
                        protocol["trial_id"],
                        protocol["title"],
                        protocol["therapeutic_area"],
                        protocol["phase"],
                        " ".join(protocol["inclusion_criteria"]),
                        " ".join(protocol["exclusion_criteria"]),
                    ]
                )
                vector = dict(_tokenize(corpus_text))
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO trial_protocols
                        (trial_id, therapeutic_area, protocol_json, search_vector_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        protocol["trial_id"],
                        protocol["therapeutic_area"],
                        json.dumps(protocol),
                        json.dumps(vector),
                    ),
                )

    def _search_vertex_ai_search(
        self, query: str, max_results: int
    ) -> list[str] | None:
        """Queries Vertex AI Search datastore when configured in GCP."""
        if not (self._project_id and self._vertex_datastore_id):
            return None
        try:
            from google.cloud import discoveryengine_v1 as discoveryengine  # type: ignore[import-untyped]

            client = discoveryengine.SearchServiceClient()
            serving_config = (
                f"projects/{self._project_id}/locations/global/collections/"
                f"default_collection/dataStores/{self._vertex_datastore_id}/"
                "servingConfigs/default_config"
            )
            request = discoveryengine.SearchRequest(
                serving_config=serving_config,
                query=query,
                page_size=max_results,
            )
            trial_ids: list[str] = []
            for result in client.search(request):
                doc_id = getattr(result.document, "id", "")
                if doc_id:
                    trial_ids.append(doc_id)
            return trial_ids or None
        except Exception:
            return None

    def list_trial_ids(self) -> list[str]:
        """Returns all registered synthetic trial IDs."""
        rows = self._conn.execute(
            "SELECT trial_id FROM trial_protocols ORDER BY trial_id"
        ).fetchall()
        return [row["trial_id"] for row in rows]

    def get_protocol(self, trial_id: str) -> dict[str, Any] | None:
        """Fetches a single trial protocol by exact trial_id."""
        row = self._conn.execute(
            "SELECT protocol_json FROM trial_protocols WHERE trial_id = ?",
            (trial_id,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["protocol_json"])

    def search_protocols(
        self,
        clinical_query: str,
        *,
        therapeutic_area: str = "all",
        max_results: int = 3,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Retrieves ranked clinical trial protocols using Vertex AI Search or SQLite vectors."""
        scrubbed_query = self._redactor.redact_text(clinical_query).redacted_text
        vertex_ids = self._search_vertex_ai_search(scrubbed_query, max_results)
        if vertex_ids:
            matches: list[dict[str, Any]] = []
            for rank, tid in enumerate(vertex_ids):
                proto = self.get_protocol(tid)
                if proto and (
                    therapeutic_area == "all"
                    or proto["therapeutic_area"] == therapeutic_area
                ):
                    enriched = dict(proto)
                    enriched["relevance_score"] = round(max(0.5, 1.0 - rank * 0.1), 4)
                    matches.append(enriched)
            if matches:
                return "vertex_ai_search", matches[:max_results]

        query_vec = _tokenize(scrubbed_query)
        sql = "SELECT protocol_json, search_vector_json FROM trial_protocols"
        params: tuple[Any, ...] = ()
        if therapeutic_area != "all":
            sql += " WHERE therapeutic_area = ?"
            params = (therapeutic_area,)

        rows = self._conn.execute(sql, params).fetchall()
        scored: list[dict[str, Any]] = []
        for row in rows:
            proto = json.loads(row["protocol_json"])
            proto_vec = Counter(json.loads(row["search_vector_json"]))
            sim = _cosine_similarity(query_vec, proto_vec)
            # Boost exact trial_id or therapeutic_area mentions.
            if proto["trial_id"].lower() in scrubbed_query.lower():
                sim = 1.0
            elif proto["therapeutic_area"] in scrubbed_query.lower():
                sim = min(1.0, round(sim + 0.25, 4))
            enriched = dict(proto)
            enriched["relevance_score"] = sim
            scored.append(enriched)

        scored.sort(key=lambda item: item["relevance_score"], reverse=True)
        filtered = [m for m in scored if m["relevance_score"] > 0.0]
        if not filtered:
            filtered = scored
        return "sqlite_vector_store", filtered[:max_results]

    def record_screening_enrollment(
        self,
        *,
        candidate_id: str,
        trial_id: str,
        match_confidence: str,
        rationale_summary: str,
        missing_labs_checklist: list[str],
        status: str = "ENROLLED_IN_SCREENING_QUEUE",
    ) -> dict[str, Any]:
        """Persists a coordinator-approved screening enrollment record (PHI-scrubbed)."""
        record_id = f"SCR-{uuid.uuid4().hex[:8].upper()}"
        created_at = datetime.now(tz=timezone.utc).isoformat()
        clean_summary = self._redactor.redact_text(rationale_summary).redacted_text
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO screening_queue
                    (record_id, candidate_id, trial_id, status, match_confidence,
                     summary, missing_labs_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    candidate_id,
                    trial_id,
                    status,
                    match_confidence,
                    clean_summary,
                    json.dumps(missing_labs_checklist),
                    created_at,
                ),
            )
        return {
            "record_id": record_id,
            "candidate_id": candidate_id,
            "trial_id": trial_id,
            "status": status,
            "summary": clean_summary,
            "created_at": created_at,
        }

    def query_screening_history(
        self,
        *,
        candidate_id: str | None = None,
        trial_id: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Retrieves persisted screening records filtered by candidate or trial."""
        clauses: list[str] = []
        params: list[Any] = []
        if candidate_id:
            clauses.append("candidate_id = ?")
            params.append(candidate_id)
        if trial_id:
            clauses.append("trial_id = ?")
            params.append(trial_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT record_id, candidate_id, trial_id, status, summary, created_at "
            f"FROM screening_queue {where} ORDER BY created_at DESC LIMIT ?"
        )
        params.append(limit)
        rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def save_consolidated_memory(
        self,
        *,
        session_id: str,
        candidate_id: str,
        summary: str,
    ) -> str:
        """Persists a PHI-redacted long-term consolidated screening memory."""
        memory_id = f"MEM-{uuid.uuid4().hex[:10].upper()}"
        created_at = datetime.now(tz=timezone.utc).isoformat()
        clean_summary = self._redactor.redact_text(summary).redacted_text
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO consolidated_memories
                    (memory_id, session_id, candidate_id, summary, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (memory_id, session_id, candidate_id, clean_summary, created_at),
            )
        return memory_id

    def list_consolidated_memories(
        self, *, session_id: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Reads persisted long-term memories (for recall and verification)."""
        if session_id:
            rows = self._conn.execute(
                "SELECT memory_id, session_id, candidate_id, summary, created_at "
                "FROM consolidated_memories WHERE session_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT memory_id, session_id, candidate_id, summary, created_at "
                "FROM consolidated_memories ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self._conn.close()


@lru_cache(maxsize=4)
def get_protocol_store(db_path: str = "./trialmatch_protocols.db") -> TrialProtocolStore:
    """Returns a cached persistent TrialProtocolStore instance."""
    return TrialProtocolStore(db_path=db_path)
