# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the trigger registry (docs/triggers.md)."""

import unittest
from datetime import datetime, timezone

# importing the triggers package first puts the OSAP host on sys.path
from triggers import TriggerRegistry, fill, placeholders

from osap import OsapError
from osap.audit import verify_chain

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SUBJECT = "user-alice"
ALLOW = lambda receipt, definition: True

CONDITION = {"all": [{"field": "event.data.status", "op": "eq", "value": "changed"}]}
EVENT = {
    "topic": "event://calendar/changed", "event_id": "ev_1",
    "subject": SUBJECT, "data": {"status": "changed", "title": "standup"},
}


def registry(**overrides) -> TriggerRegistry:
    defaults = {"consent_verifier": ALLOW, "clock": FIXED}
    defaults.update(overrides)
    return TriggerRegistry(**defaults)


def definition(**overrides) -> dict:
    base = {
        "subject": SUBJECT,
        "topics": ["event://calendar/*"],
        "condition": CONDITION,
        "action": {"template": "create event: {{event.data.title}}"},
        "limits": {"max_uses": 5, "max_in_flight": 2},
    }
    base.update(overrides)
    return base


class CreationTests(unittest.TestCase):
    def test_create_requires_a_verifiable_consent(self):
        r = registry(consent_verifier=None)
        with self.assertRaises(OsapError) as caught:
            r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_REQUIRED")

    def test_a_failed_receipt_fails_closed(self):
        r = registry(consent_verifier=lambda *args: False)
        with self.assertRaises(OsapError):
            r.create(definition(), token_id="cap_1", consent_receipt_id="cr_bad")

    def test_create_binds_the_preauthorized_token(self):
        r = registry()
        record = r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")
        self.assertTrue(record["trigger_id"].startswith(f"trigger://{SUBJECT}/t_"))
        self.assertEqual(record["token_id"], "cap_1")
        self.assertEqual(record["consent_receipt_id"], "cr_1")
        self.assertEqual(record["status"], "active")

    def test_definition_shape_is_validated(self):
        r = registry()
        with self.assertRaises(OsapError):
            r.create(definition(condition={"all": [{"field": "a", "op": "hack", "value": 1}]}),
                     token_id="cap_1", consent_receipt_id="cr_1")
        with self.assertRaises(OsapError):
            r.create(definition(topics=["calendar/changed"]), token_id="cap_1",
                     consent_receipt_id="cr_1")


class FiringTests(unittest.TestCase):
    def setUp(self):
        self.r = registry()
        self.t = self.r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")
        self.calls = []
        self.execute = lambda token_id, action, attempt: self.calls.append((token_id, action))

    def test_firing_fills_the_template_and_consumes_a_use(self):
        result = self.r.handle_event(EVENT, execute=self.execute)
        self.assertEqual(result["fired"][0]["status"], "fired")
        self.assertEqual(self.calls[0], ("cap_1", "create event: standup"))
        self.assertEqual(self.r.view(SUBJECT)[0]["uses_left"], 4)
        # the firing is an OSAP audit event, chain-verifiable
        ledger = self.r._ledger_for(self.t["trigger_id"])
        self.assertTrue(verify_chain({"trace_id": self.t["trigger_id"], "events": ledger.events}))
        self.assertEqual(ledger.events[-1]["action"], "trigger.fired")
        self.assertEqual(ledger.events[-1]["attempt"], 1)

    def test_at_most_once_per_trigger_and_event(self):
        self.r.handle_event(EVENT, execute=self.execute)
        result = self.r.handle_event(EVENT, execute=self.execute)
        self.assertEqual(result["fired"], [])
        self.assertEqual(len(self.calls), 1)

    def test_a_non_matching_condition_never_fires(self):
        quiet = dict(EVENT, data={"status": "deleted"})
        result = self.r.handle_event(quiet, execute=self.execute)
        self.assertEqual(result["skipped"], [self.t["trigger_id"]])
        self.assertEqual(self.calls, [])

    def test_wildcard_topics_match(self):
        self.r.handle_event(dict(EVENT, topic="event://calendar/deleted"), execute=self.execute)
        self.assertEqual(len(self.calls), 1)

    def test_uses_exhaustion_is_a_terminal_state(self):
        r = registry()
        r.create(definition(limits={"max_uses": 1}), token_id="cap_1", consent_receipt_id="cr_1")
        r.handle_event(EVENT, execute=self.execute)
        result = r.handle_event(dict(EVENT, event_id="ev_2"), execute=self.execute)
        self.assertEqual(result["fired"][0]["reason"], "uses_exhausted")
        self.assertEqual(r.view(SUBJECT)[0]["status"], "exhausted")


class ConvergenceTests(unittest.TestCase):
    def firing_registry(self, executor):
        r = registry()
        r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")
        return r, executor

    def test_retries_are_capped_and_exhausted_is_audited(self):
        attempts = []
        def failing(token_id, action, attempt):
            attempts.append(attempt)
            raise RuntimeError("target down")
        r, _ = self.firing_registry(failing)
        result = r.handle_event(EVENT, execute=failing)
        self.assertEqual(result["fired"][0]["reason"], "retries_exhausted")
        self.assertEqual(len(attempts), 3)  # the cap, no infinite retries
        ledger = r._ledger_for(r.view(SUBJECT)[0]["trigger_id"])
        self.assertEqual(ledger.events[-1]["action"], "trigger.exhausted")
        self.assertEqual(ledger.events[-1]["reason"], "retries_exhausted")

    def test_the_circuit_breaker_pauses_after_consecutive_failures(self):
        r = registry()
        r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")
        def failing(token_id, action, attempt):
            raise RuntimeError("down")
        for n in range(2):
            r.handle_event(dict(EVENT, event_id=f"ev_{n}"), execute=failing)  # 2 failures x 3 retries = 6
        self.assertEqual(r.view(SUBJECT)[0]["status"], "paused")  # breaker limit 5 reached
        self.assertTrue(any(e["action"] == "trigger.exhausted" and e["reason"] == "circuit_breaker"
                            for e in r._ledger_for(r.view(SUBJECT)[0]["trigger_id"]).events))

    def test_a_firing_event_cannot_reenter_evaluation(self):
        r = registry()
        r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")
        with self.assertRaises(OsapError) as caught:
            r.handle_event(dict(EVENT, origin={"trigger": r.view(SUBJECT)[0]["trigger_id"]}),
                           execute=lambda *a: None)
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

    def test_unresolved_template_placeholder_is_a_firing_failure(self):
        r = registry()
        r.create(definition(action={"template": "hi {{event.data.ghost}}"}),
                 token_id="cap_1", consent_receipt_id="cr_1")
        result = r.handle_event(EVENT, execute=lambda *a: None)
        self.assertEqual(result["fired"][0]["reason"], "template_unresolved")
        self.assertEqual(r.view(SUBJECT)[0]["status"], "exhausted")


class TtlTests(unittest.TestCase):
    def test_ttl_expiry_is_terminal_at_fire_time(self):
        mutable = [datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)]
        r = registry(clock=lambda: mutable[0])
        r.create(definition(limits={"max_uses": 99, "ttl": "PT10M"}),
                 token_id="cap_1", consent_receipt_id="cr_1")
        calls = []
        self.assertEqual(r.handle_event(EVENT, execute=lambda *a: calls.append(1))["fired"][0]["status"], "fired")
        mutable[0] = mutable[0] + __import__("datetime").timedelta(minutes=11)
        result = r.handle_event(dict(EVENT, event_id="ev_late"), execute=lambda *a: calls.append(1))
        self.assertEqual(result["fired"][0]["reason"], "ttl_expired")
        self.assertEqual(r.view(SUBJECT)[0]["status"], "exhausted")
        self.assertEqual(len(calls), 1)  # the late event never executed


class PartitionTests(unittest.TestCase):
    def setUp(self):
        self.r = registry()
        self.t = self.r.create(definition(), token_id="cap_1", consent_receipt_id="cr_1")

    def test_only_the_owner_may_act(self):
        with self.assertRaises(OsapError) as caught:
            self.r.pause("user-bob", self.t["trigger_id"])
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

    def test_revocation_cascades_to_the_token(self):
        cascaded = []
        r = registry(on_revoke=lambda token_id, reason: cascaded.append((token_id, reason)))
        record = r.create(definition(), token_id="cap_9", consent_receipt_id="cr_1")
        r.revoke(SUBJECT, record["trigger_id"], reason="user_revoked")
        self.assertEqual(cascaded, [("cap_9", "user_revoked")])
        self.assertEqual(r.view(SUBJECT)[0]["status"], "revoked")

    def test_view_is_subject_partitioned(self):
        self.assertEqual(self.r.view("user-bob"), [])


class TemplateTests(unittest.TestCase):
    def test_substitution_only(self):
        event = {"data": {"title": "standup", "n": 3}}
        self.assertEqual(fill("hello {{data.title}} x{{data.n}}", event), "hello standup x3")
        # the substituted text is never evaluated:
        self.assertEqual(fill("{{data.title}}", {"data": {"title": "1+1"}}), "1+1")

    def test_placeholders_are_listed(self):
        self.assertEqual(placeholders("{{a.b}} and {{c}}"), ["a.b", "c"])

    def test_unresolved_and_non_scalar_are_rejected(self):
        with self.assertRaises(OsapError):
            fill("{{data.ghost}}", {"data": {"a": 1}})
        with self.assertRaises(OsapError):
            fill("{{data}}", {"data": {"a": 1}})


if __name__ == "__main__":
    unittest.main()
