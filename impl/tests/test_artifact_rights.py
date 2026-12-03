# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""User data rights over artifacts (capability-surface §1).

`forget` / `erase` / `export` are the subject's rights, not an agent
capability. The only way in is a PCS-signed consent receipt; a
capability token has no path to these methods. The store stays a pure
engine, the gate owns the authorization, and the audit stays zero-wire
(`capability.exercised` with the operation in `extensions`).
"""

import unittest
from datetime import datetime, timedelta, timezone

# importing the artifacts package first puts the OSAP host on sys.path
from artifacts import ArtifactRights, ArtifactStore, artifact_scope

from osap import OsapError
from osap.audit import AuditLedger, verify_chain
from osap.consent_flow import ConsentFlow
from shell import ConsentShell

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SUBJECT = "user://local/alice"
OTHER = "user://local/bob"
SERVICE = "agent://system/artifacts#0"


def payload(action, *, subject=SUBJECT, request_id="creq_rights_0001", audience=SERVICE):
    return {
        "request_id": request_id,
        "task_id": f"data-rights-{request_id}",
        "agent": SERVICE,
        "audience": audience,
        "actions": [action],
        "resources": [artifact_scope(subject)],
        "risk": "L3",
        "summary": f"User requests {action} of their artifacts",
        "intent_preview": {
            "what": f"{action} the subject's artifacts",
            "data": ["artifact records and blobs"],
            "cost": {"money": 0, "external_calls": 0},
            "ttl": "PT10M",
            "irreversible": action in ("forget", "erase"),
        },
        "options": ["allow_once"],
    }


class ArtifactRightsTests(unittest.TestCase):
    def build(self, clock=None):
        self.clock = clock or FIXED
        self.store = ArtifactStore(clock=self.clock)
        self.flow = ConsentFlow(user=SUBJECT, clock=self.clock)
        self.shell = ConsentShell(self.flow)
        self.ledger = AuditLedger(trace_id="trace_artifact_rights", clock=self.clock)
        self.rights = ArtifactRights(
            self.store,
            verifier=self.flow.verify_receipt,
            service=SERVICE,
            clock=self.clock,
            ledger=self.ledger,
        )
        self.record = self.store.put(SUBJECT, "report", b"quarterly report")

    def consent(self, action, **kwargs):
        request = payload(action, **kwargs)
        self.flow.request(request)
        view = self.shell.render(request)
        return self.shell.decide(view, {"option": "allow_once"})

    # --- the right works -------------------------------------------------------

    def test_the_user_forgets_with_a_receipt(self):
        self.build()
        receipt = self.consent("forget")
        self.assertEqual(self.rights.forget(SUBJECT, "report", receipt=receipt), 1)
        self.assertEqual(self.store.versions(SUBJECT, "report"), [])
        with self.assertRaises(OsapError) as caught:
            self.store.get(SUBJECT, self.record["uri"])
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

        events = self.ledger.events
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action"], "capability.exercised")
        self.assertEqual(events[0]["target"], f"artifacts:{SUBJECT}/report")
        self.assertEqual(events[0]["extensions"]["operation"], "forget")
        self.assertEqual(events[0]["extensions"]["receipt_id"], receipt["receipt_id"])
        self.assertTrue(verify_chain({"trace_id": "trace_artifact_rights", "events": events}))

    def test_export_is_portable_and_audited(self):
        self.build()
        receipt = self.consent("export")
        bundle = self.rights.export(SUBJECT, receipt=receipt)
        self.assertEqual(len(bundle["records"]), 1)
        self.assertEqual(bundle["blobs"][self.record["uri"]], b"quarterly report")
        self.assertEqual(self.ledger.events[0]["extensions"]["operation"], "export")
        self.assertEqual(self.ledger.events[0]["target"], f"artifacts:{SUBJECT}")

    def test_erase_is_the_hard_guarantee_but_shared_blobs_survive(self):
        self.build()
        shared = self.store.put(OTHER, "copy", b"quarterly report")  # identical bytes
        receipt = self.consent("erase")
        self.assertGreaterEqual(self.rights.erase(SUBJECT, receipt=receipt), 1)
        self.assertEqual(self.store.export(SUBJECT), {"records": [], "blobs": {}})
        # dedup keeps bob's blob alive until the last referencing subject lets go
        self.assertEqual(self.store.get(OTHER, shared["uri"]), b"quarterly report")

    # --- the gate fails closed -------------------------------------------------

    def test_without_a_receipt_the_right_is_refused(self):
        self.build()
        with self.assertRaises(OsapError) as caught:
            self.rights.forget(SUBJECT, "report", receipt=None)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_REQUIRED")
        self.assertEqual(len(self.store.versions(SUBJECT, "report")), 1)

    def test_a_receipt_for_another_subject_is_refused(self):
        self.build()
        receipt = self.consent("forget", subject=OTHER)
        with self.assertRaises(OsapError) as caught:
            self.rights.forget(SUBJECT, "report", receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_SCOPE_MISMATCH")
        self.assertEqual(len(self.store.versions(SUBJECT, "report")), 1)

    def test_a_receipt_for_another_action_is_refused(self):
        self.build()
        receipt = self.consent("export")
        with self.assertRaises(OsapError) as caught:
            self.rights.forget(SUBJECT, "report", receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_SCOPE_MISMATCH")
        self.assertEqual(len(self.store.versions(SUBJECT, "report")), 1)

    def test_a_receipt_for_another_service_is_refused(self):
        self.build()
        receipt = self.consent("forget", audience="agent://system/other#1")
        with self.assertRaises(OsapError) as caught:
            self.rights.forget(SUBJECT, "report", receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_SCOPE_MISMATCH")
        self.assertEqual(len(self.store.versions(SUBJECT, "report")), 1)

    def test_a_forged_receipt_is_refused(self):
        self.build()
        receipt = self.consent("forget")
        forged = dict(receipt)
        forged["actions"] = ["forget", "erase"]  # tampering invalidates the proof
        with self.assertRaises(OsapError) as caught:
            self.rights.forget(SUBJECT, "report", receipt=forged)
        self.assertEqual(caught.exception.code, "AUTH_DENIED")
        self.assertEqual(len(self.store.versions(SUBJECT, "report")), 1)

    def test_an_expired_receipt_is_refused(self):
        now = [FIXED()]
        self.build(clock=lambda: now[0])
        receipt = self.consent("forget")
        now[0] = now[0] + timedelta(minutes=11)  # past the PT10M request window
        with self.assertRaises(OsapError) as caught:
            self.rights.forget(SUBJECT, "report", receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_EXPIRED")
        self.assertEqual(len(self.store.versions(SUBJECT, "report")), 1)

    def test_a_one_shot_receipt_cannot_be_replayed(self):
        self.build()
        receipt = self.consent("export")
        self.rights.export(SUBJECT, receipt=receipt)
        with self.assertRaises(OsapError) as caught:
            self.rights.export(SUBJECT, receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(caught.exception.details["reason"], "consent_exhausted")


if __name__ == "__main__":
    unittest.main()
