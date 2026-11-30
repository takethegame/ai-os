# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Cross-task wait edges: the one place a deadlock can still form.

OSAP task trees are trees — delegation and handoff only create
parent-child edges, so circular wait is structurally impossible inside
a task (docs/inference-scheduling.md §4.3). The only cycle risk is an
explicit wait edge between tasks; the wait graph therefore MUST stay a
DAG, and adding an edge that would close a cycle is `POLICY_DENIED`.
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError


class WaitGraph:
    def __init__(self) -> None:
        self._edges: dict[str, set[str]] = {}

    def add_wait(self, waiting: str, on: str) -> None:
        """`waiting` suspends until `on` finishes; reject cycles at edge time."""

        if waiting == on:
            raise OsapError(
                "POLICY_DENIED",
                "a task cannot wait on itself",
                details={"waiting": waiting},
            )
        if self._reaches(on, waiting):
            raise OsapError(
                "POLICY_DENIED",
                "wait edge would close a cycle (deadlock)",
                details={"waiting": waiting, "on": on},
            )
        self._edges.setdefault(waiting, set()).add(on)

    def waiters_on(self, task_id: str) -> set[str]:
        """Tasks waiting ON `task_id` (reverse lookup)."""

        return {waiting for waiting, ons in self._edges.items() if task_id in ons}

    def _reaches(self, start: str, goal: str) -> bool:
        stack, seen = [start], set()
        while stack:
            node = stack.pop()
            if node == goal:
                return True
            if node in seen:
                continue
            seen.add(node)
            stack.extend(self._edges.get(node, ()))
        return False
