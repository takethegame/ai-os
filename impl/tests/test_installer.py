# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Install / update / uninstall over a channel (capability-surface §1).

Installation is where the client re-checks what it is about to trust:
the manifest is re-validated and its signature re-verified, the app
identity must match, updates are monotone, and every operation needs a
user consent receipt (L3, each time). The channel's publish check
protects the channel; this gate protects the device.
"""

import unittest
from datetime import datetime, timedelta, timezone

# importing the distribution package first puts the OSAP host on sys.path
from distribution import Channel, Installer
from examples_loader import load_manifest

from osap import OsapError, crypto
from osap.audit import AuditLedger, verify_chain
from osap.consent_flow import ConsentFlow
from shell import ConsentShell

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
USER = "user://local/alice"
SERVICE = "agent://system/distribution#0"
APP = "app://com.example.calendar"


class _StubChannel:
    """A malicious/broken channel: fetch returns whatever it is given."""

    name = "stub"

    def __init__(self, manifest):
        self.manifest = manifest

    def fetch(self, app):
        return dict(self.manifest)

    def check_update(self, app, installed_version):
        return {"app": app, "installed": installed_version,
                "latest": self.manifest["version"], "update_available": True}


class InstallerTests(unittest.TestCase):
    def build(self, clock=None):
        self.clock = clock or FIXED
        self.private, self.public = crypto.generate_keypair()
        self.manifest = crypto.sign_document(load_manifest(), self.private)
        self.verify_manifest = lambda manifest: crypto.verify_document(manifest, self.public)
        self.channel = Channel(name="test-channel", verifier=self.verify_manifest, clock=self.clock)
        self.channel.publish(self.manifest)

        self.flow = ConsentFlow(user=USER, clock=self.clock)
        self.shell = ConsentShell(self.flow)
        self.ledger = AuditLedger(trace_id="trace_installer", clock=self.clock)
        self.installer = self.make_installer(self.channel, self.verify_manifest)

    def make_installer(self, channel, manifest_verifier, *, service=SERVICE):
        return Installer(
            channel,
            receipt_verifier=self.flow.verify_receipt,
            manifest_verifier=manifest_verifier,
            service=service,
            clock=self.clock,
            ledger=self.ledger,
        )

    def signed(self, *, version=None, app=None):
        manifest = load_manifest()
        if version is not None:
            manifest["version"] = version
        if app is not None:
            manifest["app"] = app
        return crypto.sign_document(manifest, self.private)

    def consent(self, action, *, app=APP, audience=SERVICE, request_id=None):
        request_id = request_id or f"creq_{action}_{len(self.flow.requests)}"
        payload = {
            "request_id": request_id,
            "task_id": f"install-{app}",
            "agent": SERVICE,
            "audience": audience,
            "actions": [action],
            "resources": [app],
            "risk": "L3",
            "summary": f"User requests {action} of {app}",
            "intent_preview": {
                "what": f"{action} {app}",
                "data": [],
                "cost": {"money": 0, "external_calls": 0},
                "ttl": "PT10M",
                "irreversible": action == "uninstall",
            },
            "options": ["allow_once"],
        }
        self.flow.request(payload)
        view = self.shell.render(payload)
        return self.shell.decide(view, {"option": "allow_once"})

    # --- the happy path --------------------------------------------------------

    def test_install_records_the_version_and_audits(self):
        self.build()
        record = self.installer.install(APP, receipt=self.consent("install"))
        self.assertEqual(record["version"], "3.2.1")
        self.assertEqual(self.installer.view(APP)["version"], "3.2.1")
        self.assertFalse(self.installer.check_update(APP)["update_available"])

        event = self.ledger.events[0]
        self.assertEqual(event["action"], "capability.exercised")
        self.assertEqual(event["target"], APP)
        self.assertEqual(event["extensions"]["operation"], "install")
        self.assertEqual(event["extensions"]["version"], "3.2.1")
        self.assertTrue(verify_chain({"trace_id": "trace_installer", "events": self.ledger.events}))

    def test_update_requires_a_newer_version(self):
        self.build()
        self.installer.install(APP, receipt=self.consent("install"))
        with self.assertRaises(OsapError) as caught:
            self.installer.update(APP, receipt=self.consent("update"))
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

        self.channel.publish(self.signed(version="3.3.0"))
        updated = self.installer.update(APP, receipt=self.consent("update"))
        self.assertEqual(updated["version"], "3.3.0")
        self.assertEqual(self.installer.view(APP)["version"], "3.3.0")
        self.assertEqual([e["extensions"]["operation"] for e in self.ledger.events],
                         ["install", "update"])

    def test_uninstall_removes_the_app_and_audits(self):
        self.build()
        self.installer.install(APP, receipt=self.consent("install"))
        result = self.installer.uninstall(APP, receipt=self.consent("uninstall"))
        self.assertTrue(result["uninstalled"])
        self.assertIsNone(self.installer.view(APP))
        self.assertEqual(self.installer.installed(), [])
        self.assertEqual(self.ledger.events[-1]["extensions"]["operation"], "uninstall")

    def test_installed_state_is_detached(self):
        self.build()
        self.installer.install(APP, receipt=self.consent("install"))
        view = self.installer.view(APP)
        view["manifest"]["version"] = "tampered"
        self.assertEqual(self.installer.view(APP)["manifest"]["version"], "3.2.1")

    # --- the gate fails closed -------------------------------------------------

    def test_install_requires_a_consent_receipt(self):
        self.build()
        with self.assertRaises(OsapError) as caught:
            self.installer.install(APP, receipt=None)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_REQUIRED")
        self.assertEqual(self.installer.installed(), [])

    def test_a_receipt_for_another_action_is_refused(self):
        self.build()
        receipt = self.consent("install")
        with self.assertRaises(OsapError) as caught:
            self.installer.uninstall(APP, receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_SCOPE_MISMATCH")
        self.assertEqual(self.installer.installed(), [])

    def test_a_receipt_for_another_app_is_refused(self):
        self.build()
        receipt = self.consent("install", app="app://com.example.other")
        with self.assertRaises(OsapError) as caught:
            self.installer.install(APP, receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_SCOPE_MISMATCH")
        self.assertEqual(self.installer.installed(), [])

    def test_a_receipt_for_another_service_is_refused(self):
        self.build()
        receipt = self.consent("install", audience="agent://system/other#1")
        with self.assertRaises(OsapError) as caught:
            self.installer.install(APP, receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_SCOPE_MISMATCH")
        self.assertEqual(self.installer.installed(), [])

    def test_an_expired_receipt_is_refused(self):
        now = [FIXED()]
        self.build(clock=lambda: now[0])
        receipt = self.consent("install")
        now[0] = now[0] + timedelta(minutes=11)
        with self.assertRaises(OsapError) as caught:
            self.installer.install(APP, receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_EXPIRED")
        self.assertEqual(self.installer.installed(), [])

    def test_a_one_shot_receipt_cannot_be_replayed(self):
        self.build()
        receipt = self.consent("install")
        self.installer.install(APP, receipt=receipt)
        self.installer.uninstall(APP, receipt=self.consent("uninstall"))
        with self.assertRaises(OsapError) as caught:
            self.installer.install(APP, receipt=receipt)
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(caught.exception.details["reason"], "consent_exhausted")

    # --- the client re-checks the channel --------------------------------------

    def test_a_revoked_app_cannot_be_installed(self):
        self.build()
        self.channel.revoke(APP, reason="security")
        with self.assertRaises(OsapError) as caught:
            self.installer.install(APP, receipt=self.consent("install"))
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(self.installer.installed(), [])

    def test_the_manifest_signature_is_rechecked_at_install_time(self):
        self.build()
        bad = self.make_installer(self.channel, lambda manifest: False)
        with self.assertRaises(OsapError) as caught:
            bad.install(APP, receipt=self.consent("install"))
        self.assertEqual(caught.exception.code, "AUTH_DENIED")
        self.assertEqual(bad.installed(), [])

    def test_a_channel_serving_a_manifest_for_another_app_is_refused(self):
        self.build()
        other = "app://com.example.other"
        stub = _StubChannel(self.signed(app="app://com.example.calendar"))
        installer = self.make_installer(stub, self.verify_manifest)
        with self.assertRaises(OsapError) as caught:
            installer.install(other, receipt=self.consent("install", app=other))
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(installer.installed(), [])

    def test_a_malicious_channel_cannot_serve_a_downgrade(self):
        self.build()
        self.installer.install(APP, receipt=self.consent("install"))
        self.installer.channel = _StubChannel(self.signed(version="3.0.0"))
        with self.assertRaises(OsapError) as caught:
            self.installer.update(APP, receipt=self.consent("update"))
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(self.installer.view(APP)["version"], "3.2.1")

    def test_update_of_an_uninstalled_app_is_refused(self):
        self.build()
        with self.assertRaises(OsapError) as caught:
            self.installer.update(APP, receipt=self.consent("update"))
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(self.installer.installed(), [])


if __name__ == "__main__":
    unittest.main()
