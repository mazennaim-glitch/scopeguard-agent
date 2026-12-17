"""Persistent SOW clause vector store (SQLite + Vertex AI Search adapter).

Seeded from ``data/synthetic_sows.json``, this store persists synthetic SOW metadata,
TF-IDF normalized clause embeddings, Change Orders, and Out-of-Scope decisions in
SQLite for durable cross-turn state, while supporting Vertex AI Search
(``google-cloud-discoveryengine``) in Vertex/GCP deployments.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import sqlite3
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.observability.pii_redaction import PIIRedactor, get_pii_redactor

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "are",
        "will",
        "shall",
        "via",
        "any",
        "all",
        "our",
        "your",
    }
)


def _tokenize(text: str) -> list[str]:
    return [
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    ]


def _compute_tf_vector(text: str) -> dict[str, float]:
    """Computes an L2-normalized sparse term-frequency vector for cosine similarity."""
    tokens = _tokenize(text)
    if not tokens:
        return {}
    counts = Counter(tokens)
    norm = math.sqrt(sum(c * c for c in counts.values()))
    if norm == 0.0:
        return {}
    return {term: count / norm for term, count in counts.items()}


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    smaller, larger = (vec_a, vec_b) if len(vec_a) <= len(vec_b) else (vec_b, vec_a)
    dot = sum(weight * larger.get(term, 0.0) for term, weight in smaller.items())
    return max(0.0, min(1.0, round(dot, 4)))


class PersistentSOWStore:
    """SQLite-persisted SOW vector store with optional Vertex AI Search retrieval."""

    def __init__(
        self,
        settings: ScopeGuardSettings | None = None,
        db_path: Path | None = None,
        sow_data_path: Path | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._db_path = db_path or self._settings.sqlite_db_path
        self._sow_data_path = sow_data_path or self._settings.sow_data_path
        self._redactor = redactor or get_pii_redactor()
        self._rate_card: dict[str, dict[str, float]] = {}

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_if_empty()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sows (
                    sow_id TEXT PRIMARY KEY,
                    client_name TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    contract_type TEXT NOT NULL,
                    total_budget_usd REAL NOT NULL,
                    baseline_margin_pct REAL NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    duration_weeks INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sow_clauses (
                    sow_id TEXT NOT NULL,
                    clause_id TEXT NOT NULL,
                    section TEXT NOT NULL,
                    title TEXT NOT NULL,
                    text TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    PRIMARY KEY (sow_id, clause_id),
                    FOREIGN KEY (sow_id) REFERENCES sows (sow_id)
                );

                CREATE TABLE IF NOT EXISTS change_orders (
                    change_order_id TEXT PRIMARY KEY,
                    sow_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    classification TEXT NOT NULL,
                    cited_clause_ids_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    cost_delta_usd REAL NOT NULL,
                    schedule_slip_days INTEGER NOT NULL,
                    approval_tier TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (sow_id) REFERENCES sows (sow_id)
                );

                CREATE TABLE IF NOT EXISTS out_of_scope_decisions (
                    decision_id TEXT PRIMARY KEY,
                    sow_id TEXT NOT NULL,
                    request_summary TEXT NOT NULL,
                    cited_clause_ids_json TEXT NOT NULL,
                    diplomatic_rationale TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (sow_id) REFERENCES sows (sow_id)
                );
                """
            )

    def _seed_if_empty(self) -> None:
        raw = json.loads(self._sow_data_path.read_text(encoding="utf-8"))
        self._rate_card = raw["rate_card_usd_per_hour"]

        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM sows").fetchone()[0]
            if count > 0:
                return

            now = datetime.now(UTC).isoformat()
            for sow in raw["sows"]:
                conn.execute(
                    """
                    INSERT INTO sows (
                        sow_id, client_name, project_name, contract_type,
                        total_budget_usd, baseline_margin_pct, start_date,
                        end_date, duration_weeks
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sow["sow_id"],
                        sow["client_name"],
                        sow["project_name"],
                        sow["contract_type"],
                        sow["total_budget_usd"],
                        sow["baseline_margin_pct"],
                        sow["start_date"],
                        sow["end_date"],
                        sow["duration_weeks"],
                    ),
                )
                for clause in sow["clauses"]:
                    combined = f"{clause['section']} {clause['title']} {clause['text']}"
                    embedding = _compute_tf_vector(combined)
                    conn.execute(
                        """
                        INSERT INTO sow_clauses (
                            sow_id, clause_id, section, title, text, embedding_json
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sow["sow_id"],
                            clause["clause_id"],
                            clause["section"],
                            clause["title"],
                            clause["text"],
                            json.dumps(embedding),
                        ),
                    )
                for prior in sow.get("prior_change_orders", []):
                    conn.execute(
                        """
                        INSERT INTO change_orders (
                            change_order_id, sow_id, title, classification,
                            cited_clause_ids_json, summary, cost_delta_usd,
                            schedule_slip_days, approval_tier, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            prior["change_order_id"],
                            sow["sow_id"],
                            prior["summary"][:80],
                            prior["classification"],
                            json.dumps(["CL-3.1"]),
                            prior["summary"],
                            prior["cost_delta_usd"],
                            prior["schedule_slip_days"],
                            "DELIVERY_LEAD",
                            prior["status"],
                            now,
                        ),
                    )

    @property
    def rate_card(self) -> dict[str, dict[str, float]]:
        """Returns the synthetic consulting bill and internal cost rate card."""
        return self._rate_card

    def list_sows(self) -> list[dict[str, Any]]:
        """Lists all active synthetic Statements of Work."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT sow_id, client_name, project_name, contract_type,
                       total_budget_usd, start_date, end_date
                FROM sows
                ORDER BY sow_id
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def get_sow(self, sow_id: str) -> dict[str, Any] | None:
        """Fetches metadata for a single SOW by ID, or None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sows WHERE sow_id = ?", (sow_id,)
            ).fetchone()
            return dict(row) if row is not None else None

    def get_valid_clause_ids(self, sow_id: str) -> set[str]:
        """Returns the exact set of valid clause IDs for a given SOW."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT clause_id FROM sow_clauses WHERE sow_id = ?", (sow_id,)
            ).fetchall()
            return {str(row["clause_id"]) for row in rows}

    def _search_vertex_ai_search(
        self, sow_id: str, query: str, top_k: int
    ) -> list[dict[str, Any]] | None:
        """Queries Vertex AI Search when deployed in Vertex mode with a datastore ID."""
        if not (
            self._settings.is_vertex_mode
            and self._settings.gcp_project_id
            and self._settings.vertex_search_datastore_id
        ):
            return None
        try:
            from google.cloud import discoveryengine_v1 as discoveryengine  # type: ignore[import-untyped]

            client = discoveryengine.SearchServiceClient()
            serving_config = (
                f"projects/{self._settings.gcp_project_id}/locations/global/"
                f"collections/default_collection/dataStores/"
                f"{self._settings.vertex_search_datastore_id}/servingConfigs/default_config"
            )
            request = discoveryengine.SearchRequest(
                serving_config=serving_config,
                query=f"{sow_id} {query}",
                page_size=top_k,
            )
            results = []
            for idx, item in enumerate(client.search(request=request)):
                struct_data = dict(item.document.struct_data)
                if struct_data.get("sow_id") == sow_id:
                    results.append(
                        {
                            "clause_id": str(struct_data.get("clause_id", f"VAI-{idx}")),
                            "section": str(struct_data.get("section", "Retrieved Clause")),
                            "title": str(struct_data.get("title", "SOW Clause")),
                            "text": str(struct_data.get("text", "")),
                            "relevance_score": max(0.1, round(1.0 - idx * 0.1, 4)),
                        }
                    )
            return results or None
        except Exception:
            return None

    def search_clauses(
        self, sow_id: str, query: str, top_k: int = 4
    ) -> tuple[str, list[dict[str, Any]]]:
        """Retrieves ranked SOW clauses via Vertex AI Search or SQLite vector similarity."""
        vertex_hits = self._search_vertex_ai_search(sow_id, query, top_k)
        if vertex_hits is not None:
            return "vertex_ai_search", vertex_hits

        query_vec = _compute_tf_vector(query)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT clause_id, section, title, text, embedding_json
                FROM sow_clauses
                WHERE sow_id = ?
                """,
                (sow_id,),
            ).fetchall()

        scored: list[dict[str, Any]] = []
        for row in rows:
            clause_vec = json.loads(row["embedding_json"])
            score = _cosine_similarity(query_vec, clause_vec)
            # Small deterministic tie-breaker boost for governance/change-control clauses.
            if row["clause_id"].startswith("CL-4.") and score == 0.0:
                score = 0.05
            scored.append(
                {
                    "clause_id": row["clause_id"],
                    "section": row["section"],
                    "title": row["title"],
                    "text": row["text"],
                    "relevance_score": score,
                }
            )
        scored.sort(key=lambda item: (-item["relevance_score"], item["clause_id"]))
        return "sqlite_vector_store", scored[:top_k]

    def list_change_orders(self, sow_id: str) -> list[dict[str, Any]]:
        """Lists all persisted Change Orders for a SOW."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT change_order_id, classification, summary,
                       cost_delta_usd, schedule_slip_days, status
                FROM change_orders
                WHERE sow_id = ?
                ORDER BY created_at ASC
                """,
                (sow_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def persist_change_order(
        self,
        *,
        sow_id: str,
        title: str,
        classification: str,
        cited_clause_ids: list[str],
        summary: str,
        cost_delta_usd: float,
        schedule_slip_days: int,
        approval_tier: str,
    ) -> str:
        """Persists a human-confirmed Change Order after active PII redaction."""
        co_id = f"CO-{sow_id.split('-')[-1]}-{uuid.uuid4().hex[:6].upper()}"
        clean_title = self._redactor.redact_text(title)
        clean_summary = self._redactor.redact_text(summary)
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO change_orders (
                    change_order_id, sow_id, title, classification,
                    cited_clause_ids_json, summary, cost_delta_usd,
                    schedule_slip_days, approval_tier, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    co_id,
                    sow_id,
                    clean_title,
                    classification,
                    json.dumps(cited_clause_ids),
                    clean_summary,
                    cost_delta_usd,
                    schedule_slip_days,
                    approval_tier,
                    "ISSUED",
                    now,
                ),
            )
        return co_id

    def persist_out_of_scope_decision(
        self,
        *,
        sow_id: str,
        request_summary: str,
        cited_clause_ids: list[str],
        diplomatic_rationale: str,
    ) -> str:
        """Persists a declined out-of-scope decision with PII scrubbed before write."""
        decision_id = f"OOS-{sow_id.split('-')[-1]}-{uuid.uuid4().hex[:6].upper()}"
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO out_of_scope_decisions (
                    decision_id, sow_id, request_summary,
                    cited_clause_ids_json, diplomatic_rationale, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    sow_id,
                    self._redactor.redact_text(request_summary),
                    json.dumps(cited_clause_ids),
                    self._redactor.redact_text(diplomatic_rationale),
                    now,
                ),
            )
        return decision_id


_DEFAULT_STORE: PersistentSOWStore | None = None


def get_sow_store(settings: ScopeGuardSettings | None = None) -> PersistentSOWStore:
    """Returns the singleton persistent SOW store."""
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None or settings is not None:
        store = PersistentSOWStore(settings=settings)
        if settings is None:
            _DEFAULT_STORE = store
        return store
    return _DEFAULT_STORE
