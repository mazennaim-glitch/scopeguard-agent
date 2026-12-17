"""Asynchronous background memory generation & consolidation pipeline.

Expensive memory extraction and consolidation run on non-blocking ``asyncio``
background tasks so user-facing agent turns return immediately without waiting on
storage writes. All persisted memory payloads pass through :class:`PIIRedactor`
before touching SQLite or Vertex AI Memory Bank.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings, get_settings
from scopeguard.observability.logging import get_logger
from scopeguard.observability.pii_redaction import PIIRedactor, get_pii_redactor
from scopeguard.observability.tracing import get_tracer


class AsyncMemoryConsolidator:
    """Dispatches non-blocking background memory consolidation tasks with PII scrubbing."""

    def __init__(
        self,
        settings: ScopeGuardSettings | None = None,
        db_path: Path | None = None,
        redactor: PIIRedactor | None = None,
        vertex_memory_service: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._db_path = db_path or self._settings.sqlite_db_path
        self._redactor = redactor or get_pii_redactor()
        self._vertex_memory_service = vertex_memory_service
        self._logger = get_logger("scopeguard.async_memory", settings=self._settings, redactor=self._redactor)
        self._tracer = get_tracer("scopeguard.async_memory")
        self._pending_tasks: set[asyncio.Task[Any]] = set()

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS episodic_memories (
                    memory_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    sow_id TEXT,
                    summary_text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _write_local_memory_sync(
        self,
        *,
        memory_id: str,
        session_id: str,
        user_id: str,
        sow_id: str | None,
        summary_text: str,
        metadata: dict[str, Any],
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episodic_memories (
                    memory_id, session_id, user_id, sow_id,
                    summary_text, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_id,
                    session_id,
                    user_id,
                    sow_id,
                    summary_text,
                    json.dumps(metadata),
                    now,
                ),
            )

    async def _consolidate_worker(
        self,
        *,
        session_id: str,
        user_id: str,
        sow_id: str | None,
        raw_summary: str,
        metadata: dict[str, Any],
        adk_session: Any | None = None,
    ) -> str:
        """Background coroutine: redacts PII, writes to Vertex Memory Bank or SQLite."""
        memory_id = f"MEM-{uuid.uuid4().hex[:10].upper()}"
        with self._tracer.start_as_current_span(
            "scopeguard.memory.async_consolidate",
            attributes={"session.id": session_id, "sow.id": sow_id or "none"},
        ):
            # Active PII redaction BEFORE any persistence write.
            scrubbed_summary = self._redactor.redact_text(raw_summary)
            scrubbed_meta = self._redactor.redact_payload(metadata)

            # In Vertex AI mode, forward session to VertexAiMemoryBankService asynchronously.
            if self._vertex_memory_service is not None and adk_session is not None:
                try:
                    await self._vertex_memory_service.add_session_to_memory(adk_session)
                except Exception as exc:
                    self._logger.warning(
                        "vertex_memory_bank_consolidation_fallback",
                        session_id=session_id,
                        error=str(exc),
                    )

            # Offload blocking SQLite write to a worker thread so the event loop stays free.
            await asyncio.to_thread(
                self._write_local_memory_sync,
                memory_id=memory_id,
                session_id=session_id,
                user_id=user_id,
                sow_id=sow_id,
                summary_text=scrubbed_summary,
                metadata=scrubbed_meta,
            )
            self._logger.info(
                "async_memory_consolidated",
                memory_id=memory_id,
                session_id=session_id,
                sow_id=sow_id,
            )
            return memory_id

    def schedule_consolidation(
        self,
        *,
        session_id: str,
        user_id: str,
        raw_summary: str,
        sow_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        adk_session: Any | None = None,
    ) -> asyncio.Task[str]:
        """Schedules memory consolidation asynchronously without blocking the caller."""
        task = asyncio.create_task(
            self._consolidate_worker(
                session_id=session_id,
                user_id=user_id,
                sow_id=sow_id,
                raw_summary=raw_summary,
                metadata=metadata or {},
                adk_session=adk_session,
            ),
            name=f"memory-consolidate-{session_id}",
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        return task

    async def flush(self) -> None:
        """Awaits all in-flight background consolidation tasks (graceful shutdown / tests)."""
        if not self._pending_tasks:
            return
        await asyncio.gather(*list(self._pending_tasks), return_exceptions=True)

    def query_memories(self, *, user_id: str | None = None, sow_id: str | None = None) -> list[dict[str, Any]]:
        """Retrieves persisted, PII-scrubbed episodic memories for audit or context injection."""
        with self._connect() as conn:
            if user_id and sow_id:
                rows = conn.execute(
                    "SELECT * FROM episodic_memories WHERE user_id = ? AND sow_id = ? ORDER BY created_at DESC",
                    (user_id, sow_id),
                ).fetchall()
            elif user_id:
                rows = conn.execute(
                    "SELECT * FROM episodic_memories WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            elif sow_id:
                rows = conn.execute(
                    "SELECT * FROM episodic_memories WHERE sow_id = ? ORDER BY created_at DESC",
                    (sow_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM episodic_memories ORDER BY created_at DESC"
                ).fetchall()
            return [
                {
                    "memory_id": r["memory_id"],
                    "session_id": r["session_id"],
                    "user_id": r["user_id"],
                    "sow_id": r["sow_id"],
                    "summary_text": r["summary_text"],
                    "metadata": json.loads(r["metadata_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]


_DEFAULT_CONSOLIDATOR: AsyncMemoryConsolidator | None = None


def get_memory_consolidator(
    settings: ScopeGuardSettings | None = None,
) -> AsyncMemoryConsolidator:
    """Returns the singleton async memory consolidator."""
    global _DEFAULT_CONSOLIDATOR
    if _DEFAULT_CONSOLIDATOR is None or settings is not None:
        consolidator = AsyncMemoryConsolidator(settings=settings)
        if settings is None:
            _DEFAULT_CONSOLIDATOR = consolidator
        return consolidator
    return _DEFAULT_CONSOLIDATOR
