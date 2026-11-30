# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Unit tests for the restricted condition subset (docs/triggers.md §4)."""

import unittest
from datetime import datetime, timedelta, timezone

# importing the triggers package first puts the OSAP host on sys.path
from triggers import evaluate, validate_condition

from osap import OsapError

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
EVENT = {
    "topic": "event://calendar/changed",
    "event_id": "ev_1",
    "ts": "2026-11-30T11:58:00Z",
    "data": {"status": "changed", "count": 3, "tags": ["work"], "title": "standup"},
}


class ValidationTests(unittest.TestCase):
    def test_a_well_formed_condition_passes(self):
        validate_condition({"all": [{"field": "event.data.count", "op": "gte", "value": 1}]})

    def test_shape_violations_are_schema_invalid(self):
        for bad in (
            {"any": []},
            {"all": []},
            {"all": [{"field": "a", "op": "hack", "value": 1}]},
            {"all": [{"field": "a", "op": "eq"}]},
            {"all": [{"field": "", "op": "eq", "value": 1}]},
            {"all": [{"field": "a", "op": "eq", "value": 1}, {"field": "b"}]},
        ):
            with self.assertRaises(OsapError) as caught:
                validate_condition(bad)
            self.assertEqual(caught.exception.code, "SCHEMA_INVALID")

    def test_the_caps_are_enforced_at_definition(self):
        big = {"all": [{"field": "a", "op": "eq", "value": n} for n in range(9)]}
        with self.assertRaises(OsapError):
            validate_condition(big)  # 9 clauses > 8


class EvaluationTests(unittest.TestCase):
    def test_comparison_operators(self):
        checks = [
            ({"field": "event.data.count", "op": "gte", "value": 3}, True),
            ({"field": "event.data.count", "op": "gt", "value": 3}, False),
            ({"field": "event.data.status", "op": "eq", "value": "changed"}, True),
            ({"field": "event.data.status", "op": "ne", "value": "deleted"}, True),
            ({"field": "event.data.title", "op": "contains", "value": "stand"}, True),
            ({"field": "event.data.tags", "op": "contains", "value": "work"}, True),
            ({"field": "event.data.status", "op": "in", "value": ["changed", "new"]}, True),
            ({"field": "event.data.count", "op": "lte", "value": 3}, True),
        ]
        for clause, expected in checks:
            self.assertEqual(evaluate({"all": [clause]}, EVENT, now=NOW), expected, clause)

    def test_within_checks_the_time_window(self):
        inside = {"field": "event.ts", "op": "within", "value": "PT5M"}
        outside = {"field": "event.ts", "op": "within", "value": "PT1M"}
        self.assertTrue(evaluate({"all": [inside]}, EVENT, now=NOW))
        self.assertFalse(evaluate({"all": [outside]}, EVENT, now=NOW))

    def test_a_missing_field_means_not_matched_never_an_error(self):
        clause = {"field": "event.data.ghost", "op": "eq", "value": 1}
        self.assertFalse(evaluate({"all": [clause]}, EVENT, now=NOW))

    def test_incomparable_types_do_not_raise(self):
        clause = {"field": "event.data.title", "op": "gte", "value": 5}
        self.assertFalse(evaluate({"all": [clause]}, EVENT, now=NOW))

    def test_conjunction_is_strict(self):
        condition = {"all": [
            {"field": "event.data.status", "op": "eq", "value": "changed"},
            {"field": "event.data.count", "op": "gte", "value": 99},
        ]}
        self.assertFalse(evaluate(condition, EVENT, now=NOW))


if __name__ == "__main__":
    unittest.main()
