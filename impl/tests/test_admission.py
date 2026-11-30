# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for concurrency quota admission (revision A, local simulation)."""

import unittest

# importing the scheduler package first puts the OSAP host on sys.path
from scheduler.admission import InFlight

from osap import OsapError


class InFlightTests(unittest.TestCase):
    def setUp(self):
        self.q = InFlight()

    def acquire(self, **overrides):
        kwargs = {"token_id": "tok", "task_id": "t1",
                  "max_in_flight": 2, "max_parallel": 3}
        kwargs.update(overrides)
        return self.q.acquire(**kwargs)

    def test_in_flight_counts_and_releases(self):
        self.acquire()
        self.acquire()
        self.assertEqual(self.q.in_flight("tok", "t1"), 2)
        self.q.release("tok", "t1")
        self.assertEqual(self.q.in_flight("tok", "t1"), 1)

    def test_max_in_flight_is_enforced_per_task(self):
        self.acquire()
        self.acquire()
        with self.assertRaises(OsapError) as caught:
            self.acquire()
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(caught.exception.details["constraint"], "max_in_flight")

    def test_release_frees_the_slot(self):
        self.acquire()
        self.acquire()
        self.q.release("tok", "t1")
        self.acquire()  # the released slot is reusable
        self.assertEqual(self.q.in_flight("tok", "t1"), 2)

    def test_max_parallel_spans_tasks_for_the_same_token(self):
        self.acquire(max_parallel=2)
        self.acquire(task_id="t2", max_parallel=2)
        with self.assertRaises(OsapError) as caught:
            self.acquire(task_id="t3", max_parallel=2)
        self.assertEqual(caught.exception.details["constraint"], "max_parallel")

    def test_parallel_cap_is_independent_per_token(self):
        self.acquire(max_parallel=1)
        self.acquire(token_id="other", max_parallel=1)  # different token: unaffected


if __name__ == "__main__":
    unittest.main()
