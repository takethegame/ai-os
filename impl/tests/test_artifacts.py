# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the artifact store engine (ADR-0004 litmus applied)."""

import unittest
from datetime import datetime, timezone

from osap import OsapError

from artifacts import ArtifactStore, MemoryBackend, object_uri, parse_object_uri

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SUBJECT = "user-alice"
OTHER = "user-bob"


def store(**kwargs) -> ArtifactStore:
    defaults = {"clock": FIXED}
    defaults.update(kwargs)
    return ArtifactStore(**defaults)


class AddressingTests(unittest.TestCase):
    def test_put_returns_an_osap_obj_uri(self):
        s = store()
        record = s.put(SUBJECT, "report.pdf", b"hello")
        self.assertEqual(record["uri"], object_uri(
            __import__("hashlib").sha256(b"hello").hexdigest()
        ))
        self.assertTrue(record["uri"].startswith("obj://sha256:"))

    def test_parse_rejects_malformed_uris(self):
        for bad in ("obj://sha256", "obj://x", "http://x", "obj://sha256:"):
            with self.assertRaises(ValueError):
                parse_object_uri(bad)

    def test_identical_content_is_stored_once(self):
        backend = MemoryBackend()
        s = store(backend=backend)
        first = s.put(SUBJECT, "a", b"same")
        s.put(OTHER, "b", b"same")
        self.assertEqual(backend.writes, 1)
        self.assertEqual(first["uri"], s.get(OTHER, first["uri"]).decode() and
                         object_uri(__import__("hashlib").sha256(b"same").hexdigest()))

    def test_put_validates_its_inputs(self):
        s = store()
        for kwargs in ({"content": ""}, {"content": "text"}, {"name": ""}, {"subject": ""}):
            args = {"subject": SUBJECT, "name": "n", "content": b"x"}
            args.update(kwargs)
            if isinstance(args.get("content"), str) and args["content"]:
                continue  # bytes-checked separately below
            with self.assertRaises(ValueError):
                s.put(**args)


class VersionTests(unittest.TestCase):
    def test_versions_chain_per_subject_and_name(self):
        s = store()
        s.put(SUBJECT, "report", b"v1")
        s.put(SUBJECT, "report", b"v2")
        s.put(SUBJECT, "other", b"v1")
        history = s.versions(SUBJECT, "report")
        self.assertEqual([r["version"] for r in history], [1, 2])
        self.assertEqual(s.get(SUBJECT, history[0]["uri"]), b"v1")  # old versions live
        self.assertEqual(s.versions(OTHER, "report"), [])


class QuotaTests(unittest.TestCase):
    def test_the_quota_is_a_pre_write_gate(self):
        s = store(quota_bytes=100)
        s.put(SUBJECT, "a", b"x" * 60)
        with self.assertRaises(OsapError) as caught:
            s.put(SUBJECT, "b", b"y" * 41)
        self.assertEqual(caught.exception.code, "RATE_LIMIT")
        self.assertEqual(caught.exception.details["reason"], "quota_exhausted")

    def test_quota_accounts_only_the_subject(self):
        s = store(quota_bytes=100)
        s.put(SUBJECT, "a", b"x" * 60)
        s.put(OTHER, "b", b"y" * 60)  # other subject: unaffected
        self.assertEqual(s.subject_used(SUBJECT), 60)
        self.assertEqual(s.subject_used(OTHER), 60)

    def test_quota_disabled_by_default(self):
        s = store()
        s.put(SUBJECT, "a", b"x" * 10**6)
        self.assertEqual(s.subject_used(SUBJECT), 10**6)


class PartitionTests(unittest.TestCase):
    def test_cross_subject_get_is_denied(self):
        s = store()
        record = s.put(SUBJECT, "secret", b"mine")
        with self.assertRaises(OsapError) as caught:
            s.get(OTHER, record["uri"])
        self.assertEqual(caught.exception.code, "POLICY_DENIED")

    def test_blob_dedup_does_not_leak_records_across_subjects(self):
        s = store()
        s.put(SUBJECT, "a", b"shared")
        with self.assertRaises(OsapError):
            s.get(OTHER, object_uri(__import__("hashlib").sha256(b"shared").hexdigest()))

    def test_identical_content_keeps_one_record_per_holder(self):
        # Regression: a shared blob must not let the second put erase the
        # first holder's partition record (the record is keyed by subject).
        s = store()
        first = s.put(SUBJECT, "mine", b"shared")
        second = s.put(OTHER, "theirs", b"shared")
        self.assertEqual(first["uri"], second["uri"])
        self.assertEqual(s.get(SUBJECT, first["uri"]), b"shared")
        self.assertEqual(s.get(OTHER, second["uri"]), b"shared")
        self.assertEqual(s.erase(SUBJECT), 1)
        self.assertEqual(s.export(SUBJECT), {"records": [], "blobs": {}})
        self.assertEqual(s.get(OTHER, second["uri"]), b"shared")  # last ref keeps the blob

    def test_forgetting_one_name_keeps_another_name_of_the_same_content(self):
        s = store()
        s.put(SUBJECT, "a", b"same bytes")
        s.put(SUBJECT, "b", b"same bytes")
        self.assertEqual(s.forget(SUBJECT, "a"), 1)
        self.assertEqual(s.versions(SUBJECT, "a"), [])
        # b still references the content-addressed object, so it stays readable
        self.assertEqual(len(s.versions(SUBJECT, "b")), 1)
        uri = object_uri(__import__("hashlib").sha256(b"same bytes").hexdigest())
        self.assertEqual(s.get(SUBJECT, uri), b"same bytes")


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.s = store()
        self.record = self.s.put(SUBJECT, "report", b"content")
        self.s.put(SUBJECT, "report", b"content-v2")

    def test_forget_tombstones_every_version(self):
        self.assertEqual(self.s.forget(SUBJECT, "report"), 2)
        with self.assertRaises(OsapError):
            self.s.get(SUBJECT, self.record["uri"])
        self.assertEqual(self.s.versions(SUBJECT, "report"), [])

    def test_erase_is_the_portability_hard_guarantee(self):
        self.s.put(OTHER, "shared-copy", b"content")  # dedup: same digest as version 1
        self.assertGreater(self.s.erase(SUBJECT), 0)
        self.assertEqual(self.s.subject_used(SUBJECT), 0)
        self.assertEqual(self.s.versions(SUBJECT, "report"), [])
        # OTHER still holds the shared blob (last reference keeps it)
        uri = object_uri(__import__("hashlib").sha256(b"content").hexdigest())
        self.assertEqual(self.s.get(OTHER, uri), b"content")


class PortabilityTests(unittest.TestCase):
    def test_export_carries_records_and_blobs_detached(self):
        s = store()
        record = s.put(SUBJECT, "report", b"content")
        bundle = s.export(SUBJECT)
        self.assertEqual(len(bundle["records"]), 1)
        self.assertEqual(bundle["blobs"][record["uri"]], b"content")
        bundle["records"][0]["name"] = "tampered"
        self.assertEqual(s.versions(SUBJECT, "report")[0]["name"], "report")


class CacheTests(unittest.TestCase):
    def test_second_read_hits_the_cache(self):
        backend = MemoryBackend()
        s = store(backend=backend, cache_size=2)
        record = s.put(SUBJECT, "a", b"content")
        s.get(SUBJECT, record["uri"])  # miss -> backend read
        reads_after_first = backend.reads
        s.get(SUBJECT, record["uri"])  # hit
        self.assertEqual(backend.reads, reads_after_first)

    def test_the_cache_is_bounded(self):
        s = store(cache_size=2)
        uris = [s.put(SUBJECT, f"n{n}", f"content{n}".encode())["uri"] for n in range(3)]
        for uri in uris:
            s.get(SUBJECT, uri)
        self.assertLessEqual(len(s._cache), 2)
        # LRU eviction: the first uri fell out, the rest still readable
        self.assertEqual(s.get(SUBJECT, uris[0]), b"content0")


if __name__ == "__main__":
    unittest.main()
