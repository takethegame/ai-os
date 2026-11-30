# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the budget (metering through the OSAP chain, derived aggregation)."""

import unittest
from datetime import datetime, timezone

# importing the scheduler package first puts the OSAP host on sys.path
from scheduler.budget import Budget

from osap import OsapError
from osap.audit import verify_chain

FIXED_CLOCK = lambda: datetime(2026, 11, 30, 23, 50, tzinfo=timezone.utc)


class MeteringTests(unittest.TestCase):
    def setUp(self):
        self.budget = Budget(clock=FIXED_CLOCK)
        self.budget.bind("t1", actor="agent://com.example.calendar/agent#9c")

    def meter(self, task_id="t1", **overrides):
        kwargs = {"model": "local/qwen-4b", "tokens_in": 100, "tokens_out": 50, "duration_ms": 40}
        kwargs.update(overrides)
        return self.budget.meter(task_id, **kwargs)

    def test_metering_goes_through_the_host_audit_chain(self):
        record = self.meter()
        self.assertTrue(record["audit_id"])
        ledger = self.budget._ledgers["t1"]
        event = ledger.events[0]
        self.assertEqual(event["action"], "inference.metered")
        self.assertEqual(event["model"], "local/qwen-4b")
        self.assertTrue(verify_chain({"trace_id": "t1", "events": ledger.events}))

    def test_metering_events_carry_counts_only(self):
        event = self.meter(cost={"unit": "usd-microunits", "amount": "14"},
                           consent_receipt_id="cr_cloud")
        self.assertEqual(set(event) - {"audit_id", "trace_id", "ts", "prev_hash", "hash"},
                         {"task_id", "actor", "action", "target", "decision", "model",
                          "tokens_in", "tokens_out", "duration_ms", "cost", "consent_receipt_id"})

    def test_unknown_metering_fields_are_rejected_before_the_chain(self):
        with self.assertRaises(ValueError):
            self.meter(prompt="payload-derived text")


class CapTests(unittest.TestCase):
    def setUp(self):
        self.budget = Budget(clock=FIXED_CLOCK)
        self.budget.bind("t1", actor="agent://com.example.calendar/agent#9c")
        self.budget.set_task_cap("t1", 200)
        self.budget.set_daily_cap(300)

    def test_the_task_cap_is_a_pre_execution_gate(self):
        self.budget.meter("t1", model="m", tokens_in=150, tokens_out=50, duration_ms=10)
        with self.assertRaises(OsapError) as caught:
            self.budget.precheck("t1", estimate_tokens=10)
        self.assertEqual(caught.exception.code, "RATE_LIMIT")
        self.assertEqual(caught.exception.details["reason"], "budget_exhausted")

    def test_the_daily_cap_resets_at_midnight(self):
        self.budget.set_task_cap("t1", 10**6)  # keep the task cap out of this test's way
        self.budget.meter("t1", model="m", tokens_in=250, tokens_out=50, duration_ms=10)
        with self.assertRaises(OsapError) as caught:
            self.budget.precheck("t1", estimate_tokens=1)
        self.assertEqual(caught.exception.code, "RATE_LIMIT")
        self.assertEqual(caught.exception.details["reason"], "daily_budget_exhausted")
        self.assertEqual(caught.exception.details["resets_at"], "2026-12-01T00:00:00Z")


class DerivationTests(unittest.TestCase):
    def setUp(self):
        self.budget = Budget(clock=FIXED_CLOCK)
        self.budget.bind("t1", actor="agent://a#1")
        self.budget.bind("t2", actor="agent://a#2")

    def test_aggregation_is_derived_from_the_metered_events(self):
        self.budget.meter("t1", model="m", tokens_in=100, tokens_out=50, duration_ms=10)
        self.budget.meter("t2", model="m", tokens_in=10, tokens_out=5, duration_ms=10)
        self.assertEqual(self.budget.task_used("t1"), 150)
        self.assertEqual(self.budget.day_used(), 165)
        self.assertEqual(self.budget.day_used("2026-11-29"), 0)

    def test_rebuild_restores_a_tampered_aggregation(self):
        self.budget.meter("t1", model="m", tokens_in=100, tokens_out=50, duration_ms=10)
        self.budget._agg["t1"]["tokens"] = 10**9  # simulate corruption of the derived cache
        replayed = self.budget.rebuild("t1")
        self.assertEqual(replayed, 1)
        self.assertEqual(self.budget.task_used("t1"), 150)

    def test_the_chain_itself_never_carries_aggregate_nodes(self):
        self.budget.meter("t1", model="m", tokens_in=100, tokens_out=50, duration_ms=10)
        ledger = self.budget._ledgers["t1"]
        for event in ledger.events:
            self.assertNotIn("aggregates", event)
            self.assertNotIn("totals", event)


if __name__ == "__main__":
    unittest.main()
