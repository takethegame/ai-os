# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for L3 capability profiles (ADR-0001 scope, ADR-0004 neutrality)."""

import unittest

from memory import CapabilityMemory

SUBJECT = "user-alice"
AGENT = "agent://com.example.calendar/agent#9c"


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.m = CapabilityMemory()

    def test_observations_build_the_profile(self):
        for _ in range(9):
            self.m.observe(SUBJECT, AGENT, success=True, latency_ms=100)
        self.m.observe(SUBJECT, AGENT, success=False, latency_ms=120)
        profile = self.m.profile(SUBJECT, AGENT)
        self.assertEqual(profile["count"], 10)
        self.assertEqual(profile["success_rate"], 0.9)

    def test_an_unknown_agent_has_no_profile(self):
        self.assertIsNone(self.m.profile(SUBJECT, "agent://ghost#1"))

    def test_outlier_observations_are_clamped(self):
        for _ in range(20):
            self.m.observe(SUBJECT, AGENT, success=True, latency_ms=100)
        self.m.observe(SUBJECT, AGENT, success=True, latency_ms=10**9)  # a manipulated spike
        profile = self.m.profile(SUBJECT, AGENT)
        self.assertLess(profile["latency_ewma"], 100 * 10 + 1)  # clamped, not dominated

    def test_profiles_are_subject_partitioned(self):
        self.m.observe(SUBJECT, AGENT, success=True, latency_ms=100)
        self.m.observe("user-bob", AGENT, success=False, latency_ms=900)
        self.assertNotEqual(
            self.m.profile(SUBJECT, AGENT)["latency_ewma"],
            self.m.profile("user-bob", AGENT)["latency_ewma"],
        )

    def test_reset_is_the_user_clear_guarantee(self):
        self.m.observe(SUBJECT, AGENT, success=True, latency_ms=100)
        self.m.observe("user-bob", "agent://b#1", success=True, latency_ms=100)
        self.assertEqual(self.m.reset(subject=SUBJECT), 1)
        self.assertIsNone(self.m.profile(SUBJECT, AGENT))
        self.assertIsNotNone(self.m.profile("user-bob", "agent://b#1"))
        self.assertEqual(self.m.reset(), 1)  # clear everything

    def test_observations_validate_their_shape(self):
        with self.assertRaises(ValueError):
            self.m.observe(SUBJECT, AGENT, success="yes", latency_ms=100)
        with self.assertRaises(ValueError):
            self.m.observe(SUBJECT, AGENT, success=True, latency_ms=-5)


if __name__ == "__main__":
    unittest.main()
