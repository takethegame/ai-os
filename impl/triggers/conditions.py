# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The restricted condition subset: a conjunction of data, never code.

docs/triggers.md §4 — nine comparison operators over dotted field
paths, at most 8 clauses / 2 KiB, no functions, no recursion, no
arithmetic. The injection surface collapses to event data that is
compared, never evaluated: a malformed clause is rejected at
definition time (SCHEMA_INVALID), and a missing field at evaluation
time simply means "did not match".
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError

MAX_CLAUSES = 8
MAX_BYTES = 2048

OPERATORS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "in", "contains", "within"})


def validate_condition(condition: dict) -> None:
    """Shape-check at definition time; anything else is data at evaluation time."""

    if not isinstance(condition, dict) or set(condition) != {"all"}:
        raise OsapError("SCHEMA_INVALID", "a condition is exactly {\"all\": [...]}")
    clauses = condition["all"]
    if not isinstance(clauses, list) or not clauses:
        raise OsapError("SCHEMA_INVALID", "the conjunction must be a non-empty list")
    if len(clauses) > MAX_CLAUSES:
        raise OsapError("SCHEMA_INVALID", f"at most {MAX_CLAUSES} clauses", details={"limit": MAX_CLAUSES})
    if len(repr(condition).encode()) > MAX_BYTES:
        raise OsapError("SCHEMA_INVALID", f"the condition exceeds {MAX_BYTES} bytes")
    for clause in clauses:
        if not isinstance(clause, dict) or set(clause) != {"field", "op", "value"}:
            raise OsapError("SCHEMA_INVALID", f"a clause is exactly {{field, op, value}}: {clause!r}")
        if not isinstance(clause["field"], str) or not clause["field"]:
            raise OsapError("SCHEMA_INVALID", "clause.field must be a non-empty dotted path")
        if clause["op"] not in OPERATORS:
            raise OsapError("SCHEMA_INVALID", f"unknown operator: {clause['op']!r}",
                            details={"allowed": sorted(OPERATORS)})


def _resolve(event: dict, path: str):
    # Definitions conventionally write paths as "event.data.x"; when the
    # event object is passed bare (no "event" wrapper), strip the prefix.
    if path.startswith("event.") and "event" not in event:
        path = path[len("event."):]
    node = event
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None, False
        node = node[part]
    return node, True


def _within(event_value, window: str, *, now) -> bool:
    from datetime import datetime, timedelta, timezone
    try:
        # ISO-8601 durations in the calendar sense: PT#M / PT#H / PT#S
        seconds = 0.0
        number = ""
        for ch in window[2:] if window.startswith("PT") else "":
            if ch.isdigit() or ch == ".":
                number += ch
            elif ch in ("H", "M", "S") and number:
                seconds += float(number) * {"H": 3600, "M": 60, "S": 1}[ch]
                number = ""
            else:
                return False
        if not seconds:
            return False
        then = datetime.fromisoformat(str(event_value).replace("Z", "+00:00"))
        if now is None:
            from datetime import datetime as dt
            now = dt.now(timezone.utc)
        return now - then <= timedelta(seconds=seconds)
    except (ValueError, TypeError):
        return False


def _ordered(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not (
        isinstance(a, bool) or isinstance(b, bool)
    ):
        return True
    return isinstance(a, str) and isinstance(b, str)


def evaluate(condition: dict, event: dict, *, now=None) -> bool:
    """Evaluate the conjunction; a missing field means the clause is false.

    Data problems never raise — a trigger that cannot decide simply did
    not match. Only shape problems (checked at definition) can be errors.
    """

    for clause in condition["all"]:
        value, present = _resolve(event, clause["field"])
        expected = clause["value"]
        op = clause["op"]
        if op == "within":
            if not present or not _within(value, expected, now=now):
                return False
            continue
        if not present:
            return False
        if op == "eq" and value != expected:
            return False
        if op == "ne" and value == expected:
            return False
        if op in ("gt", "gte", "lt", "lte"):
            if not _ordered(value, expected):
                return False
            if op == "gt" and not value > expected:
                return False
            if op == "gte" and not value >= expected:
                return False
            if op == "lt" and not value < expected:
                return False
            if op == "lte" and not value <= expected:
                return False
        if op == "in":
            if not isinstance(expected, list) or value not in expected:
                return False
        if op == "contains":
            if isinstance(value, str):
                if not isinstance(expected, str) or expected not in value:
                    return False
            elif isinstance(value, list):
                if expected not in value:
                    return False
            else:
                return False
    return True
