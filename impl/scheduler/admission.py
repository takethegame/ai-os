# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Concurrency quota admission — OSAP revision A, receiver side.

Revision A (`docs/osap-revisions/A-capability-concurrency-quota.md`)
is upstreamed (OSAP commit b61ea2c): `max_in_flight`/`max_parallel`
are now token-constraint vocabulary, with attenuation monotone (child
≤ parent) and a child that invents a quota refused at issuance. This
module is the RECEIVER-side enforcement the revision assigns to this
checkpoint: per-token in-flight/parallel counting before execution,
`POLICY_DENIED` naming the exact constraint. The counts are transient
by design — "in flight" means in this process, right now.
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError


class InFlight:
    """Per-token in-flight and parallel counters (transient by design).

    The counts are runtime state and reset on restart — in-flight means
    in this process, right now (unlike `max_uses`, this is not a
    bookkeeping gap but the semantics of "concurrent").

    Granularity note: revision A words max_in_flight as "per sender per
    task"; the counting key is (token_id, task_id) because a capability
    token is bound to its holder — one sender holding several tokens is
    several authorizations, and the quota granularity is the issuance
    granularity. A deployment that wants sender-level caps mints one
    token per sender.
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
