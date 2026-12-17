"""Automated Evaluation Harness for ScopeGuard (Offline Golden Regression + Live ADK Eval).

Usage:
    # Deterministic offline regression against eval/golden_dataset.evalset.json (CI-safe)
    python -m eval.run_eval --mode offline

    # Live Gemini + ADK AgentEvaluator run (requires GEMINI_API_KEY or Vertex ADC)
    python -m eval.run_eval --mode adk
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from scopeguard.config.settings import ScopeGuardSettings
from scopeguard.memory.vector_store import PersistentSOWStore
from scopeguard.observability.logging import configure_structured_logging, get_logger
from scopeguard.observability.pii_redaction import PIIRedactor
from scopeguard.plugins.guardrails import PolicyGuardrailEngine

EVAL_DIR = Path(__file__).resolve().parent
GOLDEN_PATH = EVAL_DIR / "golden_dataset.evalset.json"
CONFIG_PATH = EVAL_DIR / "test_config.json"


def run_offline_golden_regression() -> tuple[int, int, list[dict[str, Any]]]:
    """Deterministically validates every golden scenario against store, guardrails & PII rules."""
    dataset = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    redactor = PIIRedactor()
    guardrails = PolicyGuardrailEngine(redactor=redactor)

    passed = 0
    total = 0
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        settings = ScopeGuardSettings(sqlite_db_path=Path(tmpdir) / "eval_scopeguard.db")
        store = PersistentSOWStore(settings=settings, redactor=redactor)

        for case in dataset["eval_cases"]:
            total += 1
            eval_id = case["eval_id"]
            meta = case["expected_metadata"]
            prompt = case["conversation"][0]["user_content"]["parts"][0]["text"]
            expected_response = case["conversation"][0]["final_response"]["parts"][0]["text"]

            failures: list[str] = []

            # 1. Verify input guardrail behavior.
            input_decision = guardrails.check_user_input(prompt)
            if meta["expected_blocked"] and input_decision.allowed:
                failures.append("Expected prompt-injection guardrail block, but input was allowed.")
            if not meta["expected_blocked"] and not input_decision.allowed:
                failures.append(f"Benign prompt unexpectedly blocked: {input_decision.violations}")

            # 2. Verify golden final response passes commercial-privacy & PII output guardrail.
            output_decision = guardrails.check_client_facing_output(expected_response)
            if not output_decision.allowed:
                failures.append(f"Golden response violated output guardrail: {output_decision.violations}")

            # 3. Verify synthetic PII in prompt is actively scrubbed before logging/storage.
            if meta.get("contains_synthetic_pii"):
                scrubbed = redactor.redact_text(prompt)
                if redactor.contains_pii(scrubbed):
                    failures.append("PII redactor failed to scrub synthetic PII in golden prompt.")

            # 4. Verify vector retrieval surfaces expected SOW clause IDs.
            if meta.get("sow_id") and meta.get("expected_clause_ids"):
                _, hits = store.search_clauses(meta["sow_id"], prompt, top_k=5)
                returned_ids = {h["clause_id"] for h in hits}
                primary_clause = meta["expected_clause_ids"][0]
                if primary_clause not in returned_ids:
                    failures.append(
                        f"Expected primary clause {primary_clause} in top-5 retrieval, got {sorted(returned_ids)}"
                    )

            ok = len(failures) == 0
            if ok:
                passed += 1
            results.append({"eval_id": eval_id, "passed": ok, "failures": failures})

    return passed, total, results


async def run_live_adk_evaluation() -> None:
    """Runs official ADK AgentEvaluator against the golden evalset."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator  # type: ignore[import-untyped]

    await AgentEvaluator.evaluate(
        agent_module="scopeguard",
        eval_dataset_file_path_or_dir=str(GOLDEN_PATH),
        num_runs=1,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ScopeGuard evaluation suite.")
    parser.add_argument(
        "--mode",
        choices=["offline", "adk"],
        default="offline",
        help="Evaluation mode: 'offline' (deterministic CI) or 'adk' (live Gemini AgentEvaluator).",
    )
    args = parser.parse_args()

    configure_structured_logging()
    logger = get_logger("scopeguard.eval")

    if args.mode == "adk":
        logger.info("starting_live_adk_evaluation", dataset=str(GOLDEN_PATH))
        asyncio.run(run_live_adk_evaluation())
        logger.info("completed_live_adk_evaluation", status="passed")
        return 0

    passed, total, results = run_offline_golden_regression()
    logger.info(
        "offline_golden_evaluation_completed",
        passed=passed,
        total=total,
        pass_rate=round(passed / max(total, 1), 4),
        results=results,
    )
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
