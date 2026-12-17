"""Tests for persistent vector store, history compaction, async memory, routing & secrets."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scopeguard.config.model_routing import ModelRouter, ModelTier
from scopeguard.config.secrets import SecretProvider, SecretResolutionError
from scopeguard.config.settings import ScopeGuardSettings
from scopeguard.memory.async_memory import AsyncMemoryConsolidator
from scopeguard.memory.compaction import SlidingWindowHistoryCompactor
from scopeguard.memory.vector_store import PersistentSOWStore


class TestMemoryCompactionRoutingAndSecrets(unittest.TestCase):
    """Validates Category 2 Context & Memory, Model Routing, and Secret Management."""

    def test_persistent_sow_vector_store_retrieval_and_durability(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sow_test.db"
            settings = ScopeGuardSettings(sqlite_db_path=db_path)

            store1 = PersistentSOWStore(settings=settings)
            sows = store1.list_sows()
            self.assertEqual(len(sows), 2)

            backend, hits = store1.search_clauses(
                "SOW-2026-NW01", "real-time Kafka CDC streaming fraud scoring", top_k=3
            )
            self.assertEqual(backend, "sqlite_vector_store")
            self.assertEqual(hits[0]["clause_id"], "CL-2.1")

            co_id = store1.persist_change_order(
                sow_id="SOW-2026-NW01",
                title="Add Kafka Streaming (Contact alice@example.com)",
                classification="PAID_CR",
                cited_clause_ids=["CL-2.1", "CL-4.1"],
                summary="Approved by alice@example.com for $38,700.",
                cost_delta_usd=38700.0,
                schedule_slip_days=21,
                approval_tier="EXECUTIVE_SPONSOR",
            )
            self.assertTrue(co_id.startswith("CO-NW01-"))

            # Re-open fresh instance against the same SQLite DB to prove persistence & PII scrubbing.
            store2 = PersistentSOWStore(settings=settings)
            persisted = store2.list_change_orders("SOW-2026-NW01")
            matching = [c for c in persisted if c["change_order_id"] == co_id]
            self.assertEqual(len(matching), 1)
            self.assertNotIn("alice@example.com", matching[0]["summary"])
            self.assertIn("[REDACTED_EMAIL]", matching[0]["summary"])

    def test_sliding_window_history_compaction_reduces_token_bloat(self) -> None:
        compactor = SlidingWindowHistoryCompactor(max_tokens=120, retain_recent_turns=2)
        turns = [
            {"role": "user", "content": f"Turn {i}: " + ("clause analysis context " * 12)}
            for i in range(8)
        ]
        result = compactor.compact(turns)
        self.assertTrue(result.was_compacted)
        self.assertEqual(result.original_turns, 8)
        self.assertEqual(result.retained_turns, 3)  # 1 summary + 2 recent verbatim turns
        self.assertLess(result.estimated_tokens_after, result.estimated_tokens_before)
        self.assertIsNotNone(result.summary_text)
        self.assertEqual(result.compacted_history[0]["role"], "system_summary")

    def test_async_memory_consolidation_is_non_blocking_and_redacts_pii(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                settings = ScopeGuardSettings(sqlite_db_path=Path(tmpdir) / "async_mem.db")
                consolidator = AsyncMemoryConsolidator(settings=settings)

                task = consolidator.schedule_consolidation(
                    session_id="sess-async-01",
                    user_id="user-synthetic",
                    sow_id="SOW-2026-NW01",
                    raw_summary="Sponsor jane.doe@example.com requested Kafka CDC (555-987-6543).",
                    metadata={"contact": "jane.doe@example.com"},
                )
                self.assertIsInstance(task, asyncio.Task)
                await consolidator.flush()

                rows = consolidator.query_memories(
                    user_id="user-synthetic", sow_id="SOW-2026-NW01"
                )
                self.assertEqual(len(rows), 1)
                self.assertNotIn("jane.doe@example.com", rows[0]["summary_text"])
                self.assertNotIn("555-987-6543", rows[0]["summary_text"])
                self.assertIn("[REDACTED_EMAIL]", rows[0]["summary_text"])
                self.assertEqual(rows[0]["metadata"]["contact"], "[REDACTED_EMAIL]")

        asyncio.run(_run())

    def test_strategic_model_routing_splits_flash_and_pro(self) -> None:
        router = ModelRouter(
            ScopeGuardSettings(
                fast_model="gemini-2.5-flash",
                reasoning_model="gemini-2.5-pro",
            )
        )
        self.assertEqual(router.model_for(ModelTier.FAST_ROUTING), "gemini-2.5-flash")
        self.assertEqual(
            router.model_for(ModelTier.STRUCTURED_CALCULATION), "gemini-2.5-flash"
        )
        self.assertEqual(router.model_for(ModelTier.COMPLEX_REASONING), "gemini-2.5-pro")
        self.assertEqual(router.model_for(ModelTier.SELF_EVAL_REVIEW), "gemini-2.5-pro")

    def test_secret_provider_uses_secret_manager_and_env_fallback(self) -> None:
        class _FakeSMClient:
            def access_secret_version(self, *, request: dict[str, str]) -> SimpleNamespace:
                assert "projects/synthetic-proj/secrets/demo-secret/versions/latest" == request["name"]
                return SimpleNamespace(payload=SimpleNamespace(data=b"sm-resolved-token"))

        settings = ScopeGuardSettings(backend="vertex", gcp_project_id="synthetic-proj")
        provider = SecretProvider(settings=settings, sm_client=_FakeSMClient())
        self.assertEqual(provider.get_secret("demo-secret"), "sm-resolved-token")

        # Missing required secret raises SecretResolutionError cleanly.
        local_provider = SecretProvider(settings=ScopeGuardSettings(backend="local"))
        os.environ.pop("NONEXISTENT_TEST_SECRET_ENV", None)
        with self.assertRaises(SecretResolutionError):
            local_provider.get_secret(
                "missing-secret", env_fallback="NONEXISTENT_TEST_SECRET_ENV", required=True
            )


if __name__ == "__main__":
    unittest.main()
