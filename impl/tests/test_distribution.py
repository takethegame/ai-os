# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the distribution channel (roadmap #5, ADR-0004 channels plural)."""

import unittest
from datetime import datetime, timezone

# importing the distribution package first puts the OSAP host on sys.path
from distribution import Channel
from examples_loader import load_manifest

from osap import OsapError

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
OK = lambda manifest: True
NO = lambda manifest: False


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.channel = Channel(name="test-channel", verifier=OK, clock=FIXED)
        self.manifest = load_manifest()

    def test_publish_without_a_verifier_fails_closed(self):
        channel = Channel(name="strict", clock=FIXED)
        with self.assertRaises(OsapError) as caught:
            channel.publish(self.manifest)
        self.assertEqual(caught.exception.code, "AUTH_DENIED")

    def test_a_failed_signature_fails_closed(self):
        channel = Channel(name="strict", verifier=NO, clock=FIXED)
        with self.assertRaises(OsapError) as caught:
            channel.publish(self.manifest)
        self.assertEqual(caught.exception.code, "AUTH_DENIED")

    def test_a_verified_manifest_publishes_and_fetches_detached(self):
        published = self.channel.publish(self.manifest)
        self.assertEqual(published["app"], self.manifest["app"])
        fetched = self.channel.fetch(self.manifest["app"])
        fetched["version"] = "tampered"
        self.assertEqual(self.channel.fetch(self.manifest["app"])["version"], "3.2.1")

    def test_fetch_unknown_is_denied(self):
        with self.assertRaises(OsapError) as caught:
            self.channel.fetch("app://com.example.ghost")
        self.assertEqual(caught.exception.code, "POLICY_DENIED")


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.channel = Channel(name="test-channel", verifier=OK, clock=FIXED)
        self.manifest = load_manifest()
        self.channel.publish(self.manifest)
        self.app = self.manifest["app"]

    def test_update_available_when_newer(self):
        self.assertEqual(self.channel.check_update(self.app, "3.1.0")["update_available"], True)

    def test_no_update_when_equal(self):
        self.assertEqual(self.channel.check_update(self.app, "3.2.1")["update_available"], False)

    def test_version_comparison_is_numeric_aware(self):
        self.channel.publish(dict(self.manifest, version="3.10.0"))
        self.assertEqual(self.channel.check_update(self.app, "3.9.9")["update_available"], True)


class RevocationTests(unittest.TestCase):
    def setUp(self):
        self.channel = Channel(name="test-channel", verifier=OK, clock=FIXED)
        self.manifest = load_manifest()
        self.channel.publish(self.manifest)

    def test_revocation_denies_fetch_and_is_journaled(self):
        self.channel.revoke(self.manifest["app"], reason="vendor_delisted")
        with self.assertRaises(OsapError) as caught:
            self.channel.fetch(self.manifest["app"])
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertTrue(any(e["action"] == "revoked" for e in self.channel.journal))


class PluralityTests(unittest.TestCase):
    """ADR-0004: two channels share no state; the catalog is exportable."""

    def test_channels_do_not_share_state(self):
        first = Channel(name="one", verifier=OK, clock=FIXED)
        second = Channel(name="two", verifier=OK, clock=FIXED)
        manifest = load_manifest()
        first.publish(manifest)
        with self.assertRaises(OsapError):
            second.fetch(manifest["app"])  # publishing to one never leaks to the other

    def test_the_catalog_exports_for_migration(self):
        channel = Channel(name="one", verifier=OK, clock=FIXED)
        channel.publish(load_manifest())
        bundle = channel.export()
        self.assertEqual(bundle["channel"], "one")
        self.assertEqual(len(bundle["catalog"]), 1)
        self.assertTrue(any(e["action"] == "published" for e in bundle["journal"]))


if __name__ == "__main__":
    unittest.main()
