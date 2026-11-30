# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The L1 inference scheduler: admission → routing → metering (M1).

Wire discipline (docs/inference-scheduling.md §5): the scheduler is a
local service on top of the OSAP host; it introduces no new Bus message
types. Budget/`deadline` come from OSAP task trees, metering goes to
the host audit chain as `inference.metered`, aggregation lives in the
derived budget state.

Concurrency (§4): priority classes propagate down the task tree
(inheritance from the root), dispatch is weighted fair
(interactive 3 : normal 2 : batch 1) so a batch task always gets its
share, in-flight quotas gate admission, and `suspend`/`resume` parks
queued steps without any wire-level pause (cross-process pause is
expressed with the OSAP cancel + re-delegation, as designed).
"""

from collections import deque

from ._host import ensure_osap

ensure_osap()

from osap import OsapError

from .admission import InFlight
from .budget import Budget
from .routing import ModelRouter
from .waits import WaitGraph

PRIORITY_CLASSES = ("interactive", "normal", "batch")
_WEIGHTS = {"interactive": 3, "normal": 2, "batch": 1}
_CYCLE = ("interactive", "interactive", "interactive",
          "normal", "normal", "batch")


class InferenceScheduler:
    def __init__(self, *, ledger_factory=None, clock=None, router=None) -> None:
        self.router = router or ModelRouter()
        self.budget = Budget(ledger_factory=ledger_factory, clock=clock)
        self.inflight = InFlight()
        self.waits = WaitGraph()
        self._tasks: dict[str, dict] = {}
        self._queues: dict[str, deque] = {cls: deque() for cls in PRIORITY_CLASSES}
        self._rr_index = 0
        self._seq = 0

    # --- task registration -----------------------------------------------------

    def register_task(
        self,
        task_id: str,
        *,
        actor: str,
        trace_id: str | None = None,
        priority: str = "normal",
        parent: str | None = None,
    ) -> str:
        """Register a task; returns its resolved priority class.

        Priority inheritance: a child inherits the ROOT's class — an
        interactive task's delegation never falls into the batch queue
        (§4.5).
        """

        if task_id in self._tasks:
            raise ValueError(f"task already registered: {task_id!r}")
        if priority not in PRIORITY_CLASSES:
            raise ValueError(f"priority must be one of {PRIORITY_CLASSES}: {priority!r}")
        resolved = priority
        if parent is not None:
            if parent not in self._tasks:
                raise ValueError(f"parent task not registered: {parent!r}")
            resolved = self._tasks[parent]["class"]
        self._tasks[task_id] = {
            "actor": actor,
            "class": resolved,
            "requested": priority,
            "parent": parent,
            "suspended": False,
            "parked": [],
        }
        self.budget.bind(task_id, actor=actor, trace_id=trace_id)
        return resolved

    def set_task_cap(self, task_id: str, cap_tokens: int) -> None:
        self._require(task_id)
        self.budget.set_task_cap(task_id, cap_tokens)

    def set_daily_cap(self, tokens: int) -> None:
        self.budget.set_daily_cap(tokens)

    def add_wait(self, waiting: str, on: str) -> None:
        self._require(waiting)
        self._require(on)
        self.waits.add_wait(waiting, on)

    # --- preemption (scheduler-internal; no wire types) --------------------------

    def suspend(self, task_id: str) -> str:
        """Park the task's queued steps; returns a snapshot handle.

        The handle names the snapshot; its content belongs to the task
        (L0) or the memory subsystem (L2) — the scheduler never owns
        context (architecture.md §2.1).
        """

        task = self._require(task_id)
        if task["suspended"]:
            raise ValueError(f"task already suspended: {task_id!r}")
        task["suspended"] = True
        queue = self._queues[task["class"]]
        parked = [entry for entry in queue if entry["task_id"] == task_id]
        remaining = [entry for entry in queue if entry["task_id"] != task_id]
        task["parked"] = parked
        queue.clear()
        queue.extend(remaining)
        self._snapshots = getattr(self, "_snapshots", 0) + 1
        handle = f"snap_{task_id}_{self._snapshots}"
        return handle

    def resume(self, task_id: str) -> int:
        """Re-enqueue the parked steps; returns how many were parked."""

        task = self._require(task_id)
        if not task["suspended"]:
            raise ValueError(f"task is not suspended: {task_id!r}")
        task["suspended"] = False
        parked = task["parked"]
        task["parked"] = []
        queue = self._queues[task["class"]]
        queue.extend(parked)
        return len(parked)

    # --- submission and dispatch ---------------------------------------------------

    def submit(
        self,
        task_id: str,
        step,
        *,
        executor,
        token_id: str = "local",
        estimate_tokens: int = 0,
        requirement: float | None = None,
        policy: dict | None = None,
        max_in_flight: int | None = None,
        max_parallel: int | None = None,
    ) -> dict:
        """Enqueue one step; admission gates run at dispatch time."""

        task = self._require(task_id)
        if not callable(executor):
            raise ValueError("executor must be a callable (model_id, step) -> metering triple")
        if task["suspended"]:
            raise OsapError(
                "POLICY_DENIED",
                "task is suspended; resume it before submitting steps",
                details={"task_id": task_id},
            )
        self._seq += 1
        entry = {
            "seq": self._seq,
            "task_id": task_id,
            "step": step,
            "executor": executor,
            "token_id": token_id,
            "estimate_tokens": estimate_tokens,
            "requirement": requirement,
            "policy": policy or {},
            "max_in_flight": max_in_flight,
            "max_parallel": max_parallel,
        }
        self._queues[task["class"]].append(entry)
        return {"queued": True, "seq": entry["seq"], "class": task["class"]}

    def dispatch_next(self) -> dict | None:
        """Admit → route → execute → meter for the next queued step."""

        cls = self._pick_class()
        if cls is None:
            return None
        queue = self._queues[cls]
        entry = queue.popleft()
        task_id = entry["task_id"]

        self.budget.precheck(task_id, entry["estimate_tokens"])
        self.inflight.acquire(
            token_id=entry["token_id"], task_id=task_id,
            max_in_flight=entry["max_in_flight"], max_parallel=entry["max_parallel"],
        )
        try:
            route = self.router.route(requirement=entry["requirement"], policy=entry["policy"])
            tokens_in, tokens_out, duration_ms = entry["executor"](route["model"], entry["step"])
            record = self.budget.meter(
                task_id,
                model=route["model"],
                tokens_in=tokens_in, tokens_out=tokens_out, duration_ms=duration_ms,
            )
        finally:
            self.inflight.release(entry["token_id"], task_id)
        return {
            "task_id": task_id,
            "step": entry["step"],
            "model": route["model"],
            "reason": route["reason"],
            "degraded": route["degraded"],
            "audit_id": record["audit_id"],
        }

    def run(self) -> list[dict]:
        results = []
        while self.pending():
            results.append(self.dispatch_next())
        return results

    def pending(self) -> int:
        return sum(len(q) for q in self._queues.values())

    # --- internals ---------------------------------------------------------------

    def _require(self, task_id: str) -> dict:
        task = self._tasks.get(task_id)
        if task is None:
            raise ValueError(f"unknown task: {task_id!r}")
        return task

    def _pick_class(self) -> str | None:
        """Weighted round robin over the priority cycle (3:2:1)."""

        if not self.pending():
            return None
        for offset in range(len(_CYCLE)):
            index = (self._rr_index + offset) % len(_CYCLE)
            cls = _CYCLE[index]
            if self._queues[cls]:
                self._rr_index = (index + 1) % len(_CYCLE)
                return cls
        return None
