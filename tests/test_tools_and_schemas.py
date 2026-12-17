"""Tests for strictly typed Pydantic tools, guided error handling, and tiered HITL hooks."""

from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    import pydantic  # noqa: F401

    _HAS_PYDANTIC = True
except ImportError:
    _HAS_PYDANTIC = False


@unittest.skipUnless(_HAS_PYDANTIC, "pydantic not installed in minimal offline runtime")
class TestToolsSchemasAndHITL(unittest.TestCase):
    """Validates Category 1 Tool Design & Category 3 HITL confirmation hooks."""

    def setUp(self) -> None:
        from scopeguard.config.settings import ScopeGuardSettings
        from scopeguard.memory.vector_store import PersistentSOWStore

        self._tmpdir = tempfile.TemporaryDirectory()
        settings = ScopeGuardSettings(
            sqlite_db_path=Path(self._tmpdir.name) / "tools_test.db"
        )
        from scopeguard.tools.governance_tools import set_tool_dependencies
        self.store = PersistentSOWStore(settings=settings)
        set_tool_dependencies(store=self.store)

    def tearDown(self) -> None:
        from scopeguard.tools.governance_tools import reset_tool_dependencies
        reset_tool_dependencies()
        self._tmpdir.cleanup()

    def test_all_tools_have_descriptive_names_and_comprehensive_docstrings(self) -> None:
        from scopeguard.tools import governance_tools as gt

        tools = [
            gt.list_active_synthetic_sows,
            gt.search_sow_clauses_and_amendments,
            gt.calculate_change_order_financial_impact,
            gt.validate_change_order_compliance_rules,
            gt.issue_binding_change_order,
            gt.record_out_of_scope_decision,
        ]
        for fn in tools:
            self.assertGreaterEqual(len(fn.__name__.split("_")), 3)
            doc = inspect.getdoc(fn) or ""
            self.assertIn("Args:", doc)
            self.assertIn("Returns:", doc)

    def test_guided_error_handling_never_crashes_on_unknown_sow_or_bad_inputs(self) -> None:
        from scopeguard.tools.governance_tools import (
            calculate_change_order_financial_impact,
            search_sow_clauses_and_amendments,
        )

        missing = search_sow_clauses_and_amendments(
            sow_id="SOW-DOES-NOT-EXIST", query="kafka streaming"
        )
        self.assertEqual(missing["status"], "error")
        self.assertEqual(missing["error_code"], "SOW_NOT_FOUND")
        self.assertIn("SOW-2026-NW01", missing["recovery_instructions"])
        self.assertEqual(missing["suggested_next_tool"], "list_active_synthetic_sows")

        bad_role = calculate_change_order_financial_impact(
            sow_id="SOW-2026-NW01",
            role_efforts=[{"role": "unknown_wizard", "hours": 10}],
        )
        self.assertEqual(bad_role["status"], "error")
        self.assertEqual(bad_role["error_code"], "INVALID_FINANCIAL_ESTIMATE_INPUT")
        self.assertIn("solution_architect", bad_role["recovery_instructions"])

        swap_cap = calculate_change_order_financial_impact(
            sow_id="SOW-2026-NW01",
            role_efforts=[{"role": "data_engineer", "hours": 40}],
            is_zero_dollar_swap=True,
        )
        self.assertEqual(swap_cap["status"], "error")
        self.assertEqual(swap_cap["error_code"], "ZERO_DOLLAR_SWAP_HOURS_EXCEEDED")

    def test_tiered_approval_routing_and_hitl_confirmation_lifecycle(self) -> None:
        from scopeguard.tools.governance_tools import (
            calculate_change_order_financial_impact,
            issue_binding_change_order,
            validate_change_order_compliance_rules,
        )

        # Tier 1: $0 CR -> DELIVERY_LEAD
        zero_est = calculate_change_order_financial_impact(
            sow_id="SOW-2026-NW01",
            role_efforts=[{"role": "data_engineer", "hours": 16}],
            schedule_slip_days=0,
            is_zero_dollar_swap=True,
        )
        self.assertEqual(zero_est["required_approval_tier"], "DELIVERY_LEAD")

        # Tier 2: <= $25k Paid CR -> ENGAGEMENT_MANAGER
        mid_est = calculate_change_order_financial_impact(
            sow_id="SOW-2026-NW01",
            role_efforts=[{"role": "data_engineer", "hours": 50}],
            schedule_slip_days=7,
            is_zero_dollar_swap=False,
        )
        self.assertEqual(mid_est["required_approval_tier"], "ENGAGEMENT_MANAGER")

        # Tier 3: > $25k Paid CR -> EXECUTIVE_SPONSOR
        exec_est = calculate_change_order_financial_impact(
            sow_id="SOW-2026-NW01",
            role_efforts=[
                {"role": "solution_architect", "hours": 80},
                {"role": "data_engineer", "hours": 100},
            ],
            schedule_slip_days=21,
            is_zero_dollar_swap=False,
        )
        self.assertEqual(exec_est["client_price_delta_usd"], 38700.0)
        self.assertEqual(exec_est["required_approval_tier"], "EXECUTIVE_SPONSOR")

        # Compliance catches hallucinated clause IDs and commercial leaks.
        bad_comp = validate_change_order_compliance_rules(
            sow_id="SOW-2026-NW01",
            classification="PAID_CR",
            cited_clause_ids=["CL-99.9"],
            client_price_delta_usd=38700.0,
            schedule_slip_days=21,
            client_facing_message="Our internal_margin is 42% so we must charge $38,700.",
        )
        self.assertFalse(bad_comp["approved"])
        self.assertGreaterEqual(len(bad_comp["violations"]), 2)

        # Hard code-level block when compliance_passed=False.
        blocked = issue_binding_change_order(
            sow_id="SOW-2026-NW01",
            title="Real-Time Kafka CDC Expansion",
            classification="PAID_CR",
            cited_clause_ids=["CL-2.1", "CL-4.1"],
            client_price_delta_usd=38700.0,
            schedule_slip_days=21,
            client_facing_summary="Per CL-2.1, real-time CDC streaming adds $38,700 and 21 days.",
            compliance_passed=False,
        )
        self.assertEqual(blocked["error_code"], "COMPLIANCE_GATE_BLOCKED")

        # HITL pause when tool_confirmation is absent.
        requested: list[dict] = []
        pause_ctx = SimpleNamespace(
            state={"last_compliance_approved": True},
            tool_confirmation=None,
            request_confirmation=lambda **kwargs: requested.append(kwargs),
        )
        paused = issue_binding_change_order(
            sow_id="SOW-2026-NW01",
            title="Real-Time Kafka CDC Expansion",
            classification="PAID_CR",
            cited_clause_ids=["CL-2.1", "CL-4.1"],
            client_price_delta_usd=38700.0,
            schedule_slip_days=21,
            client_facing_summary="Per CL-2.1, real-time CDC streaming adds $38,700 and 21 days.",
            compliance_passed=True,
            tool_context=pause_ctx,
        )
        self.assertEqual(paused["status"], "pending_human_confirmation")
        self.assertEqual(paused["required_approval_tier"], "EXECUTIVE_SPONSOR")
        self.assertEqual(len(requested), 1)

        # HITL human rejection writes nothing.
        reject_ctx = SimpleNamespace(
            state={"last_compliance_approved": True},
            tool_confirmation=SimpleNamespace(confirmed=False),
        )
        rejected = issue_binding_change_order(
            sow_id="SOW-2026-NW01",
            title="Real-Time Kafka CDC Expansion",
            classification="PAID_CR",
            cited_clause_ids=["CL-2.1", "CL-4.1"],
            client_price_delta_usd=38700.0,
            schedule_slip_days=21,
            client_facing_summary="Per CL-2.1, real-time CDC streaming adds $38,700 and 21 days.",
            compliance_passed=True,
            tool_context=reject_ctx,
        )
        self.assertEqual(rejected["status"], "rejected_by_human")

        # HITL human approval persists the Change Order.
        approve_ctx = SimpleNamespace(
            state={"last_compliance_approved": True},
            tool_confirmation=SimpleNamespace(confirmed=True),
        )
        issued = issue_binding_change_order(
            sow_id="SOW-2026-NW01",
            title="Real-Time Kafka CDC Expansion",
            classification="PAID_CR",
            cited_clause_ids=["CL-2.1", "CL-4.1"],
            client_price_delta_usd=38700.0,
            schedule_slip_days=21,
            client_facing_summary="Per CL-2.1, real-time CDC streaming adds $38,700 and 21 days.",
            compliance_passed=True,
            tool_context=approve_ctx,
        )
        self.assertEqual(issued["status"], "issued")
        self.assertIsNotNone(issued["change_order_id"])


if __name__ == "__main__":
    unittest.main()
