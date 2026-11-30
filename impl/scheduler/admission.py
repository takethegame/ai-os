# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Concurrency quota admission — the local simulation of OSAP revision A.

Revision A (`docs/osap-revisions/A-capability-concurrency-quota.md`)
puts `max_in_flight`/`max_parallel` into the capability-token
constraint vocabulary; until it is upstreamed, the scheduler enforces
the same semantics from local policy. The enforcement point is the
same one the revision will use: the receiver, before execution.
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError


class InFlight:
    """Per-token in-flight and parallel counters (transient by design).

    The counts are runtime state and reset on restart — in-flight means
    in this process, right now (unlike `max_uses`, this is not a
    bookkeeping gap but the semantics of "concurrent").
    """

    def __init__(self) -> None:
        self._per_task: dict[tuple, int] = {}   # (token_id, task_id) -> n
        self._total: dict[str, int] = {}        # token_id -> n

    def acquire(
        self,
        *,
        token_id: str,
        task_id: str,
        max_in_flight: int | None = None,
        max_parallel: int | None = None,
    ) -> None:
        if max_in_flight is not None and self.in_flight(token_id, task_id) >= max_in_flight:
            raise OsapError(
                "POLICY_DENIED",
                "capability concurrency quota exhausted (max_in_flight)",
                details={"constraint": "max_in_flight", "token_id": token_id,
                         "task_id": task_id, "limit": max_in_flight},
            )
        if max_parallel is not None and self._total.get(token_id, 0) >= max_parallel:
            raise OsapError(
                "POLICY_DENIED",
                "capability concurrency quota exhausted (max_parallel)",
                details={"constraint": "max_parallel", "token_id": token_id,
                         "limit": max_parallel},
            )
        key = (token_id, task_id)
        self._per_task[key] = self._per_task.get(key, 0) + 1
        self._total[token_id] = self._total.get(token_id, 0) + 1

    def release(self, token_id: str, task_id: str) -> None:
        key = (token_id, task_id)
        count = self._per_task.get(key, 0)
        if count <= 1:
            self._per_task.pop(key, None)
        else:
            self._per_task[key] = count - 1
        total = self._total.get(token_id, 0)
        if total <= 1:
            self._total.pop(token_id, None)
        else:
            self._total[token_id] = total - 1

    def in_flight(self, token_id: str, task_id: str) -> int:
        return self._per_task.get((token_id, task_id), 0)
