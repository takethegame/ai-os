# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Parameter templates: substitute scalars, then re-validate everything.

docs/triggers.md §6 — `{{field.path}}` placeholders are replaced with
stringified event scalars; no expressions, no pipes, no nesting. The
filled result is INPUT: it must pass the full OSAP validation and
policy gates at execution ("filled content is input, and input is
code"), which is the caller's job — this module only refuses to
produce content it should not (unresolved placeholders and non-scalar
substitutions are firing failures, never silent empty strings).
"""

import re

from ._host import ensure_osap

ensure_osap()

from osap import OsapError

_PLACEHOLDER = re.compile(r"\{\{([^{}]+)\}\}")


def _resolve(event: dict, path: str):
    if path.startswith("event.") and "event" not in event:
        path = path[len("event."):]
    node = event
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None, False
        node = node[part]
    return node, True


def placeholders(template: str) -> list[str]:
    return [m.group(1) for m in _PLACEHOLDER.finditer(template)]


def fill(template: str, event: dict) -> str:
    if not isinstance(template, str) or not template:
        raise OsapError("SCHEMA_INVALID", "the action template must be a non-empty string")

    def substitute(match: re.Match) -> str:
        value, present = _resolve(event, match.group(1).strip())
        if not present:
            # An unresolved placeholder is a firing failure, audited —
            # never a silent empty string (docs/triggers.md §6).
            raise OsapError(
                "SCHEMA_INVALID",
                "template placeholder did not resolve",
                details={"placeholder": match.group(1).strip()},
            )
        if isinstance(value, (dict, list)):
            raise OsapError("SCHEMA_INVALID", "only scalar values substitute into templates",
                            details={"placeholder": match.group(1).strip()})
        return str(value)

    return _PLACEHOLDER.sub(substitute, template)
