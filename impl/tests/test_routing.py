# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the model router (ADR-0002 ladder, ADR-0004 neutrality)."""

import unittest

# importing the scheduler package first puts the OSAP host on sys.path
from scheduler.routing import BASE_CONTRACT, TIERS, ModelRouter

from osap import OsapError

MODELS = [
    {"id": "os-base", "tier": "base", "quality": 0.5},
    {"id": "user-local-8b", "tier": "local", "quality": 0.8},
    {"id": "os-local-4b", "tier": "local", "quality": 0.7},
    {"id": "cloud-frontier", "tier": "cloud", "quality": 0.95},
]


class LadderTests(unittest.TestCase):
    def setUp(self):
        self.router = ModelRouter(MODELS)

    def test_default_ladder_starts_at_base(self):
        decision = self.router.route()
        self.assertEqual(decision["model"], "os-base")
        self.assertEqual(decision["reason"], "ladder:base")
        self.assertFalse(decision["degraded"])

    def test_a_higher_requirement_climbs_one_tier(self):
        decision = self.router.route(requirement=0.7)
        self.assertEqual(decision["tier"], "local")
        self.assertEqual(decision["reason"], "ladder:local")

    def test_within_a_tier_the_best_quality_wins_with_a_deterministic_tie(self):
        router = ModelRouter([{"id": "b-local", "tier": "local", "quality": 0.8},
                              {"id": "a-local", "tier": "local", "quality": 0.8},
                              {"id": "os-base", "tier": "base", "quality": 0.5}])
        self.assertEqual(router.route(requirement=0.7)["model"], "a-local")

    def test_the_explanation_names_the_candidates(self):
        decision = self.router.route()
        self.assertEqual(decision["candidates"], sorted(m["id"] for m in MODELS))
        self.assertTrue(decision["reason"])


class NeutralityTests(unittest.TestCase):
    """ADR-0004: no hidden self-preference for the bundled models."""

    def setUp(self):
        self.router = ModelRouter(MODELS)

    def test_a_user_model_outranks_an_equal_tier_os_model(self):
        router = ModelRouter([
            {"id": "os-local", "tier": "local", "quality": 0.7},
            {"id": "user-local", "tier": "local", "quality": 0.8},
        ])
        self.assertEqual(router.route(requirement=0.6)["model"], "user-local")

    def test_user_policy_pins_a_model(self):
        decision = self.router.route(policy={"fixed": "user-local-8b"})
        self.assertEqual(decision["model"], "user-local-8b")
        self.assertEqual(decision["reason"], "policy:fixed")

    def test_fixed_policy_on_an_unknown_model_is_policy_denied(self):
        with self.assertRaises(OsapError) as caught:
            self.router.route(policy={"fixed": "nope"})
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

    def test_forbidden_models_are_skipped(self):
        decision = self.router.route(requirement=0.7, policy={"forbidden": ["user-local-8b"]})
        self.assertEqual(decision["model"], "os-local-4b")


class CloudPolicyTests(unittest.TestCase):
    def setUp(self):
        self.router = ModelRouter(MODELS)

    def test_cloud_forbidden_never_leaves_the_device(self):
        decision = self.router.route(requirement=0.9, policy={"cloud_allowed": False})
        self.assertNotEqual(decision["tier"], "cloud")
        self.assertEqual(decision["reason"], "degraded:cloud_forbidden")
        self.assertTrue(decision["degraded"])

    def test_policy_never_silently_exiles_the_task(self):
        # No local model exists at all: the request fails loudly instead
        # of escaping to the cloud.
        with self.assertRaises(OsapError) as caught:
            self.router.route(
                requirement=0.9,
                policy={"cloud_allowed": False, "forbidden": ["os-base", "user-local-8b", "os-local-4b"]},
            )
        self.assertEqual(caught.exception.code, "POLICY_DENIED")


class ContractTests(unittest.TestCase):
    def test_the_base_contract_names_three_interfaces(self):
        self.assertEqual(
            BASE_CONTRACT["interfaces"],
            ("intent-classification", "embedding", "restricted-generation"),
        )
        self.assertTrue(BASE_CONTRACT["replaceable"])

    def test_models_validate_their_shape(self):
        with self.assertRaises(ValueError):
            ModelRouter([{"id": "x", "tier": "quantum", "quality": 0.5}])
        with self.assertRaises(ValueError):
            ModelRouter([{"id": "x", "tier": "base", "quality": 5}])
        self.assertEqual(tuple(sorted(TIERS)), ("base", "cloud", "local"))


if __name__ == "__main__":
    unittest.main()
