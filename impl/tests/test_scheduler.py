# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the scheduler: inheritance, fairness, waits, preemption, E2E."""

import unittest
from datetime import datetime, timezone

# importing the scheduler package first puts the OSAP host on sys.path
from scheduler import InferenceScheduler, PRIORITY_CLASSES

from osap import OsapError

FIXED_CLOCK = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def _exec(tokens=10, duration=5):
    return lambda model, step: (tokens, tokens // 2, duration)


def _router():
    from scheduler import ModelRouter
    return ModelRouter([{"id": "os-base", "tier": "base", "quality": 0.5}])


class InheritanceTests(unittest.TestCase):
    def setUp(self):
        self.s = InferenceScheduler(clock=FIXED_CLOCK, router=_router())

    def test_priority_classes_exist(self):
        self.assertEqual(PRIORITY_CLASSES, ("interactive", "normal", "batch"))

    def test_a_child_inherits_the_root_class(self):
        self.s.register_task("root", actor="agent://a#1", priority="batch")
        resolved = self.s.register_task("child", actor="agent://a#2",
                                        priority="interactive", parent="root")
        self.assertEqual(resolved, "batch")

    def test_unknown_parent_or_priority_is_rejected(self):
        with self.assertRaises(ValueError):
            self.s.register_task("x", actor="agent://a#1", parent="ghost")
        with self.assertRaises(ValueError):
            self.s.register_task("y", actor="agent://a#1", priority="urgent")


class FairnessTests(unittest.TestCase):
    def setUp(self):
        self.s = InferenceScheduler(clock=FIXED_CLOCK, router=_router())
        self.s.register_task("ui", actor="agent://a#1", priority="interactive")
        self.s.register_task("bg", actor="agent://a#1", priority="batch")

    def test_weights_give_batch_its_share(self):
        for n in range(9):
            self.s.submit("ui", n, executor=_exec())
        self.s.submit("bg", "only", executor=_exec())
        results = self.s.run()
        models = [r["model"] for r in results]
        # 9 interactive + 1 batch dispatched under 3:2:1 — the batch step
        # must appear within the first 6 dispatches (the cycle length).
        self.assertEqual(len(models), 10)
        self.assertIn("only", [r["step"] for r in results[:6]])

    def test_empty_queues_dispatch_nothing(self):
        self.assertIsNone(self.s.dispatch_next())


class WaitTests(unittest.TestCase):
    def setUp(self):
        self.s = InferenceScheduler(clock=FIXED_CLOCK, router=_router())
        for task in ("a", "b", "c"):
            self.s.register_task(task, actor="agent://a#1")

    def test_dag_waits_are_accepted(self):
        self.s.add_wait("a", "b")
        self.s.add_wait("b", "c")
        self.assertEqual(self.s.waits.waiters_on("c"), {"b"})

    def test_self_wait_is_rejected(self):
        with self.assertRaises(OsapError) as caught:
            self.s.add_wait("a", "a")
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

    def test_a_closing_edge_is_rejected(self):
        self.s.add_wait("a", "b")
        self.s.add_wait("b", "c")
        with self.assertRaises(OsapError) as caught:
            self.s.add_wait("c", "a")  # would close a → b → c → a
        self.assertEqual(caught.exception.code, "POLICY_DENIED")


class PreemptionTests(unittest.TestCase):
    def setUp(self):
        self.s = InferenceScheduler(clock=FIXED_CLOCK, router=_router())
        self.s.register_task("t", actor="agent://a#1")

    def test_suspend_parks_queued_steps_and_resume_reenqueues(self):
        self.s.submit("t", 1, executor=_exec())
        self.s.submit("t", 2, executor=_exec())
        handle = self.s.suspend("t")
        self.assertTrue(handle.startswith("snap_t_"))
        self.assertEqual(self.s.pending(), 0)
        with self.assertRaises(OsapError):
            self.s.submit("t", 3, executor=_exec())  # suspended tasks refuse steps
        self.assertEqual(self.s.resume("t"), 2)
        results = self.s.run()
        self.assertEqual([r["step"] for r in results], [1, 2])

    def test_resume_twice_is_an_error(self):
        self.s.suspend("t")
        self.s.resume("t")
        with self.assertRaises(ValueError):
            self.s.resume("t")


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.s = InferenceScheduler(clock=FIXED_CLOCK, router=_router())
        self.s.register_task("task", actor="agent://app/agent#9c", trace_id="trace_task")
        self.s.set_task_cap("task", 1000)

    def test_submit_dispatch_meters_through_the_osap_chain(self):
        self.s.submit("task", "summarize", executor=_exec(tokens=40))
        result = self.s.dispatch_next()
        self.assertEqual(result["model"], "os-base")
        self.assertEqual(result["reason"], "ladder:base")
        self.assertTrue(result["audit_id"])
        self.assertEqual(self.s.budget.task_used("task"), 60)  # 40 + 20

    def test_the_budget_gate_stops_dispatch(self):
        self.s.set_task_cap("task", 10)
        self.s.submit("task", "big", executor=_exec(tokens=100), estimate_tokens=100)
        with self.assertRaises(OsapError) as caught:
            self.s.dispatch_next()
        self.assertEqual(caught.exception.code, "RATE_LIMIT")

    def test_concurrency_quota_gates_dispatch(self):
        self.s.submit("task", "step", executor=_exec(), max_in_flight=0)
        with self.assertRaises(OsapError) as caught:
            self.s.dispatch_next()
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(caught.exception.details["constraint"], "max_in_flight")


if __name__ == "__main__":
    unittest.main()
