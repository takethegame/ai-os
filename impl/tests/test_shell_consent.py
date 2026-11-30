# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the consent shell (architecture.md §2.3, ADR-0004)."""

import unittest
from datetime import datetime, timedelta, timezone

# importing the shell package first puts the OSAP host on sys.path
from shell import ConsentShell, REQUIRED_VIEW_FIELDS

from osap import OsapError
from osap.consent_flow import ConsentFlow

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
PAYLOAD = {
    "request_id": "creq_test_0001",
    "task_id": "task_test_0001",
    "agent": "agent://com.example.orchestrator/main#1a2b",
    "audience": "agent://com.example.calendar/agent#9c",
    "actions": ["propose"],
    "resources": ["calendar:primary"],
    "risk": "L2",
    "summary": "在日历中创建一个 tentative 事件",
    "intent_preview": {
        "what": "创建 1 个 tentative 事件",
        "data": ["日历空闲信息"],
        "cost": {"money": 0, "external_calls": 0},
        "ttl": "PT10M",
        "irreversible": False,
    },
    "options": ["allow_once", "allow_task"],
}


def flow(clock=None) -> ConsentFlow:
    return ConsentFlow(user="user://local/alice", clock=clock or (lambda: NOW))


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.flow = flow()
        self.shell = ConsentShell(self.flow)
        self.flow.request(dict(PAYLOAD))

    def test_every_decision_element_is_rendered(self):
        view = self.shell.render(PAYLOAD)
        for field in REQUIRED_VIEW_FIELDS:
            self.assertIn(field, view)
        self.assertEqual(view["risk"], "L2")
        self.assertEqual(view["preview"]["what"], "创建 1 个 tentative 事件")
        self.assertFalse(view["preview"]["irreversible"])
        self.assertEqual(view["expires_at"], "2026-11-30T12:10:00Z")  # the 10 min TTL

    def test_deny_is_always_available(self):
        view = self.shell.render(PAYLOAD)
        self.assertIn("deny", view["options"])

    def test_no_choice_is_preselected(self):
        view = self.shell.render(PAYLOAD)
        self.assertTrue(view["commitments"]["no_default_choice"])

    def test_the_view_is_detached_from_the_flow_state(self):
        view = self.shell.render(PAYLOAD)
        view["options"].append("allow_forever")
        view["risk"] = "L0"
        self.assertEqual(self.flow.requests["creq_test_0001"]["payload"]["risk"], "L2")
        self.assertNotIn("allow_forever", self.flow.requests["creq_test_0001"]["payload"]["options"])


class DecideTests(unittest.TestCase):
    def setUp(self):
        self.flow = flow()
        self.shell = ConsentShell(self.flow)
        self.flow.request(dict(PAYLOAD))
        self.view = self.shell.render(PAYLOAD)

    def test_a_deny_records_the_denial(self):
        result = self.shell.decide(self.view, {"option": "deny", "reason": "user_denied"})
        self.assertEqual(self.flow.requests["creq_test_0001"]["status"], "denied")
        self.assertEqual(result["decision"], "deny")

    def test_an_allow_produces_a_flow_receipt_not_shell_fiction(self):
        receipt = self.shell.decide(self.view, {"option": "allow_once"})
        self.assertEqual(receipt["osap_receipt"], "0.1")
        self.assertIn(receipt["receipt_id"], self.flow.receipts)
        self.flow.verify_receipt(receipt)  # raises unless the PCS proof verifies

    def test_a_choice_for_an_unrendered_option_is_rejected(self):
        with self.assertRaises(OsapError) as caught:
            self.shell.decide(self.view, {"option": "allow_forever"})
        self.assertEqual(caught.exception.code, "SCHEMA_INVALID")

    def test_a_decision_on_an_expired_request_surfacing(self):
        mutable = [NOW]
        later = flow(clock=lambda: mutable[0])
        shell = ConsentShell(later)
        later.request(dict(PAYLOAD))  # created at NOW, expires at NOW + 10 min
        mutable[0] = NOW + timedelta(minutes=11)
        with self.assertRaises(OsapError) as caught:
            shell.render(dict(PAYLOAD))  # expiry surfaces at render time, before asking
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_EXPIRED")


class ForgeryTests(unittest.TestCase):
    def test_a_shell_forged_receipt_never_verifies(self):
        flow_instance = flow()
        shell = ConsentShell(flow_instance)
        flow_instance.request(dict(PAYLOAD))
        view = shell.render(PAYLOAD)
        shell.decide(view, {"option": "allow_once"})
        # A fabricated receipt (no PCS signature) must fail verification.
        forged = {
            "receipt_id": "cr_forge",
            "request_id": "creq_test_0001",
            "option": "allow_once",
        }
        with self.assertRaises(OsapError):
            flow_instance.verify_receipt(forged)


if __name__ == "__main__":
    unittest.main()
