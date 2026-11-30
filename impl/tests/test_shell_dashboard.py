# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the dashboard and notification center (presentation only)."""

import unittest
from datetime import datetime, timezone

# importing the shell package first puts the OSAP host on sys.path
from shell import NotificationCenter, TaskDashboard

from osap import OsapError
from osap.events import EventBroker

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SUBJECT = "user-alice"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.board = TaskDashboard(clock=FIXED)
        self.board.register("t1", subject=SUBJECT, title="周末安排", agent="agent://a#1")
        self.board.register("t2", subject="user-bob", title="Bob 的任务", agent="agent://b#1")

    def test_progress_updates_land(self):
        self.board.report("t1", state="running", progress=40)
        view = self.board.view(SUBJECT)
        self.assertEqual(view[0]["state"], "running")
        self.assertEqual(view[0]["progress"], 40)

    def test_the_board_is_subject_partitioned(self):
        self.board.report("t1", state="running", progress=40)
        self.assertEqual([t["task_id"] for t in self.board.view(SUBJECT)], ["t1"])
        self.assertEqual([t["task_id"] for t in self.board.view("user-bob")], ["t2"])

    def test_progress_shaves_and_states_validate(self):
        with self.assertRaises(OsapError):
            self.board.report("t1", state="running", progress=140)
        with self.assertRaises(OsapError):
            self.board.report("t1", state="vibing")

    def test_progress_for_an_unknown_task_is_denied(self):
        with self.assertRaises(OsapError) as caught:
            self.board.report("ghost", state="running")
        self.assertEqual(caught.exception.code, "POLICY_DENIED")


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.broker = EventBroker(authorize=lambda agent, topics: True)
        self.center = NotificationCenter(self.broker)
        self.center.listen(SUBJECT, "agent://a#1", topics=["event://calendar/*"])
        self.event = {
            "event_id": "ev_1", "topic": "calendar/changed",
            "origin": {"agent": "agent://com.example.calendar/agent#9c"},
        }

    def test_subscription_requires_the_broker_capability(self):
        strict = EventBroker(authorize=lambda **kwargs: False)  # fail closed
        center = NotificationCenter(strict)
        with self.assertRaises(OsapError):
            center.listen(SUBJECT, "agent://a#1", topics=["event://calendar/*"])

    def test_delivery_is_at_most_once_per_subject(self):
        self.assertTrue(self.center.deliver(SUBJECT, self.event))
        self.assertFalse(self.center.deliver(SUBJECT, dict(self.event)))
        self.assertEqual(len(self.center.view(SUBJECT)), 1)

    def test_views_are_subject_partitioned_and_detached(self):
        self.center.deliver(SUBJECT, self.event)
        view = self.center.view(SUBJECT)
        view[0]["event_id"] = "tampered"
        self.assertEqual(self.center.view(SUBJECT)[0]["event_id"], "ev_1")
        self.assertEqual(self.center.view("user-bob"), [])


if __name__ == "__main__":
    unittest.main()
