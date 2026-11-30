# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the L2 substrate (ADR-0003; docs/memory-subsystem.md)."""

import unittest
from datetime import datetime, timezone

from osap import OsapError
from osap.semantic import bag_of_words

from scheduler import PRIORITY_CLASSES  # noqa: F401  (host sanity)
from memory import ConsentGate, MemoryStore, make_mem_id, parse_mem_id

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
ALLOW = lambda receipt_id, subject, agent, scope: True
SUBJECT = "user-alice"
AGENT = "agent://com.example.calendar/agent#9c"


def store(**kwargs) -> MemoryStore:
    defaults = {"embed": bag_of_words, "consent": ConsentGate(verifier=ALLOW), "clock": FIXED}
    defaults.update(kwargs)
    return MemoryStore(**defaults)


class IdTests(unittest.TestCase):
    def test_round_trip(self):
        uri = make_mem_id("user-alice", "preference")
        self.assertEqual(parse_mem_id(uri), ("user-alice", "preference", uri.split("/")[-1]))

    def test_unknown_scope_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_mem_id("mem://user-alice/favorites/mem_x")

    def test_malformed_ids_are_rejected(self):
        for bad in ("mem://user-alice/preference", "mem:///preference/mem_x", "obj://x", "mem://a/b/c/d"):
            with self.assertRaises(ValueError):
                parse_mem_id(bad)


class ConsentTests(unittest.TestCase):
    def test_remember_without_a_receipt_fails_closed(self):
        s = store(consent=ConsentGate(verifier=None))
        with self.assertRaises(OsapError) as caught:
            s.remember(SUBJECT, "preference", "我不吃辣", agent=AGENT)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_REQUIRED")

    def test_a_bad_receipt_fails_closed(self):
        gate = ConsentGate(verifier=lambda *args: False)
        s = store(consent=gate)
        with self.assertRaises(OsapError) as caught:
            s.remember(SUBJECT, "preference", "我不吃辣", agent=AGENT, consent_receipt_id="cr_bad")
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_REQUIRED")

    def test_preference_always_asks_but_a_valid_receipt_passes(self):
        s = store()
        first = s.remember(SUBJECT, "preference", "我不吃辣", agent=AGENT, consent_receipt_id="cr_1")
        self.assertFalse(first["tombstone"])
        # "always" means every write needs a receipt — even after a grant:
        with self.assertRaises(OsapError):
            s.remember(SUBJECT, "preference", "我也不吃香菜", agent=AGENT)

    def test_first_use_covers_later_writes_for_the_same_scope(self):
        s = store()
        s.remember(SUBJECT, "fact", "会议在周二", agent=AGENT, consent_receipt_id="cr_1")
        second = s.remember(SUBJECT, "fact", "房间在 3 层", agent=AGENT)  # no receipt: 默记
        self.assertTrue(second["id"].startswith("mem://user-alice/fact/"))


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.s = store()
        self.s.remember(SUBJECT, "preference", "vegetarian no spicy food", agent=AGENT,
                        consent_receipt_id="cr_1")
        self.s.remember(SUBJECT, "fact", "standup meeting every tuesday", agent=AGENT,
                        consent_receipt_id="cr_1")

    def test_recall_ranks_the_semantically_close_first(self):
        hits = self.s.recall(SUBJECT, "vegetarian food preference")
        self.assertEqual(hits[0]["content"], "vegetarian no spicy food")
        self.assertGreater(hits[0]["similarity"], 0)

    def test_recall_is_deterministic(self):
        first = self.s.recall(SUBJECT, "vegetarian food", limit=2)
        second = self.s.recall(SUBJECT, "vegetarian food", limit=2)
        self.assertEqual(first, second)

    def test_filters_come_before_ranking(self):
        # The fact record shares no tokens with this query: a zero
        # similarity is not returned at all — and the scope filter
        # restricts the search to the preference scope regardless.
        self.assertEqual(self.s.recall(SUBJECT, "meeting tuesday", scope="preference"), [])
        hits = self.s.recall(SUBJECT, "meeting tuesday")
        self.assertEqual([h["content"] for h in hits], ["standup meeting every tuesday"])

    def test_semantic_similarity_cannot_bypass_the_subject_partition(self):
        self.s.remember("user-bob", "preference", "vegetarian food lover", agent=AGENT,
                        consent_receipt_id="cr_1")
        hits = self.s.recall(SUBJECT, "vegetarian food")
        self.assertEqual({h["subject"] for h in hits}, {SUBJECT})


class ForgetTests(unittest.TestCase):
    def setUp(self):
        self.s = store()
        record = self.s.remember(SUBJECT, "preference", "vegetarian no spicy food", agent=AGENT,
                                 consent_receipt_id="cr_1")
        self.uri = record["id"]

    def test_forget_tombstones_and_deletes_the_derived_vector(self):
        self.assertTrue(self.s.forget(self.uri, subject=SUBJECT))
        self.assertEqual(self.s.recall(SUBJECT, "vegetarian food"), [])
        record = self.s.export(SUBJECT)
        self.assertEqual(record, [])  # tombstoned memories are not exported either

    def test_forget_is_idempotent(self):
        self.assertTrue(self.s.forget(self.uri, subject=SUBJECT))
        self.assertFalse(self.s.forget(self.uri, subject=SUBJECT))

    def test_cross_subject_forget_is_denied(self):
        with self.assertRaises(OsapError) as caught:
            self.s.forget(self.uri, subject="user-bob")
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(len(self.s.export(SUBJECT)), 1)  # untouched

    def test_the_id_is_never_reusable_after_forget(self):
        self.s.forget(self.uri, subject=SUBJECT)
        record = self.s.remember(SUBJECT, "preference", "again", agent=AGENT,
                                 consent_receipt_id="cr_1")
        self.assertNotEqual(record["id"], self.uri)  # fresh id, not a revival


class PortabilityTests(unittest.TestCase):
    def test_export_is_the_full_detached_asset(self):
        s = store()
        first = s.remember(SUBJECT, "preference", "vegetarian", agent=AGENT, consent_receipt_id="c1")
        s.remember(SUBJECT, "fact", "meeting tuesday", agent=AGENT, consent_receipt_id="c1")
        bundle = s.export(SUBJECT)
        self.assertEqual(len(bundle), 2)
        bundle[0]["content"] = "tampered"
        fresh = s.export(SUBJECT)
        self.assertEqual({r["content"] for r in fresh}, {"vegetarian", "meeting tuesday"})
        self.assertEqual(first["created_at"], "2026-11-30T12:00:00Z")

    def test_export_of_another_subject_returns_nothing_of_yours(self):
        s = store()
        s.remember(SUBJECT, "preference", "vegetarian", agent=AGENT, consent_receipt_id="c1")
        self.assertEqual(s.export("user-bob"), [])


class OperationalScopeTests(unittest.TestCase):
    def test_remember_rejects_l3_operational_scopes(self):
        s = store()
        with self.assertRaises(ValueError):
            s.remember(SUBJECT, "scheduling", "profile data", agent=AGENT)


if __name__ == "__main__":
    unittest.main()
