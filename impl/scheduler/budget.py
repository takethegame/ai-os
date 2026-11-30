# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Budget: metering through the OSAP audit chain, derived aggregation.

Split of responsibilities (docs/inference-scheduling.md §6):

- the **check** is a pre-execution enforcement point: task caps and the
  daily cap reject with an explicit `RATE_LIMIT` carrying the reason and
  reset time — never a silent overrun;
- the **metering** is a post-hoc `inference.metered` event appended to
  the host OSAP AuditLedger — counts only, the schema whitelist rejects
  payload-derived text, and cloud routing carries the consent receipt;
- the **aggregation** (per-task, per-day) is derived data recomputed from
  the chain — `rebuild()` restores it by replay, so the chain never
  stores aggregate nodes (standard.md §10.5).
"""

from datetime import datetime, timedelta, timezone

from ._host import ensure_osap

ensure_osap()

from osap import OsapError
from osap.audit import AuditLedger, verify_chain

METERED_ACTION = "inference.metered"

#: The fields a metering event may carry — the whitelist mirror. Anything
#: else (prompt text, responses, payloads) is rejected by the event schema.
_WHITELIST = frozenset({
    "task_id", "actor", "action", "target", "decision",
    "model", "tokens_in", "tokens_out", "duration_ms",
    "cost", "consent_receipt_id",
})


class Budget:
    """Per-task caps, a daily cap, metering, and derived aggregation."""

    def __init__(self, *, ledger_factory=None, clock=None) -> None:
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable")
        self._factory = ledger_factory or (lambda trace_id: AuditLedger(trace_id=trace_id, clock=clock))
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._ledgers: dict[str, AuditLedger] = {}
        self._trace_of: dict[str, str] = {}
        self._actor_of: dict[str, str] = {}
        self._caps: dict[str, int] = {}
        self._daily_cap: int | None = None
        self._agg: dict[str, dict] = {}   # task_id -> derived counts
        self._daily: dict[str, int] = {}  # YYYY-MM-DD -> tokens (derived)

    def bind(self, task_id: str, *, actor: str, trace_id: str | None = None) -> None:
        if task_id in self._trace_of:
            raise ValueError(f"task already bound: {task_id!r}")
        self._trace_of[task_id] = trace_id or task_id
        self._actor_of[task_id] = actor

    def set_task_cap(self, task_id: str, cap_tokens: int) -> None:
        if not isinstance(cap_tokens, int) or isinstance(cap_tokens, bool) or cap_tokens < 0:
            raise ValueError("cap_tokens must be a non-negative integer")
        self._caps[task_id] = cap_tokens

    def set_daily_cap(self, tokens: int) -> None:
        if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens < 0:
            raise ValueError("tokens must be a non-negative integer")
        self._daily_cap = tokens

    # --- pre-execution enforcement -----------------------------------------

    def precheck(self, task_id: str, estimate_tokens: int = 0) -> None:
        if estimate_tokens and (not isinstance(estimate_tokens, int) or estimate_tokens < 0):
            raise ValueError("estimate_tokens must be a non-negative integer")
        self._check_task_cap(task_id, estimate_tokens)
        self._check_daily_cap(estimate_tokens)

    def _check_task_cap(self, task_id: str, estimate: int) -> None:
        cap = self._caps.get(task_id)
        if cap is None:
            return
        used = self.task_used(task_id)
        if used + estimate > cap:
            raise OsapError(
                "RATE_LIMIT",
                "task budget exhausted",
                details={"reason": "budget_exhausted", "task_id": task_id,
                         "used": used, "cap": cap},
            )

    def _check_daily_cap(self, estimate: int) -> None:
        if self._daily_cap is None:
            return
        day = self._today()
        used = self._daily.get(day, 0)
        if used + estimate > self._daily_cap:
            resets_at = (datetime.combine(
                datetime.fromisoformat(day) + timedelta(days=1),
                datetime.min.time(), tzinfo=timezone.utc,
            )).isoformat().replace("+00:00", "Z")
            raise OsapError(
                "RATE_LIMIT",
                "daily budget exhausted",
                details={"reason": "daily_budget_exhausted", "day": day,
                         "used": used, "cap": self._daily_cap, "resets_at": resets_at},
            )

    # --- post-hoc metering ---------------------------------------------------

    def meter(
        self,
        task_id: str,
        *,
        model: str,
        tokens_in: int,
        tokens_out: int,
        duration_ms: int,
        cost: dict | None = None,
        consent_receipt_id: str | None = None,
        **extra,
    ) -> dict:
        event = {
            "task_id": task_id,
            "actor": self._actor_of[task_id],
            "action": METERED_ACTION,
            "target": model,
            "decision": "allow",
            "model": model,
            "tokens_in": int(tokens_in),
            "tokens_out": int(tokens_out),
            "duration_ms": int(duration_ms),
        }
        if cost is not None:
            event["cost"] = dict(cost)
        if consent_receipt_id is not None:
            event["consent_receipt_id"] = consent_receipt_id
        unknown = (set(event) | set(extra)) - _WHITELIST
        if unknown:
            raise ValueError(f"metering event fields outside the whitelist: {sorted(unknown)}")

        ledger = self._ledger_for(task_id)
        record = ledger.append(event)
        agg = self._agg.setdefault(task_id, {"tokens": 0, "events": 0})
        agg["tokens"] += int(tokens_in) + int(tokens_out)
        agg["events"] += 1
        day = self._today()
        self._daily[day] = self._daily.get(day, 0) + int(tokens_in) + int(tokens_out)
        return record

    # --- derived data ----------------------------------------------------------

    def task_used(self, task_id: str) -> int:
        return self._agg.get(task_id, {}).get("tokens", 0)

    def day_used(self, day: str | None = None) -> int:
        return self._daily.get(day or self._today(), 0)

    def rebuild(self, trace_id: str) -> int:
        """Recompute the derived aggregation by replaying one trace's chain."""

        ledger = self._ledgers.get(trace_id)
        if ledger is None:
            raise ValueError(f"no ledger bound for trace: {trace_id!r}")
        verify_chain({"trace_id": trace_id, "events": ledger.events})
        for task_id, bound in self._trace_of.items():
            if bound == trace_id:
                self._agg[task_id] = {"tokens": 0, "events": 0}
        self._daily.clear()
        replayed = 0
        for event in ledger.events:
            if event.get("action") != METERED_ACTION:
                continue
            task_id = event["task_id"]
            agg = self._agg.setdefault(task_id, {"tokens": 0, "events": 0})
            agg["tokens"] += int(event["tokens_in"]) + int(event["tokens_out"])
            agg["events"] += 1
            self._daily[self._today()] = self._daily.get(self._today(), 0) + (
                int(event["tokens_in"]) + int(event["tokens_out"])
            )
            replayed += 1
        return replayed

    # --- internals ---------------------------------------------------------------

    def _ledger_for(self, task_id: str) -> AuditLedger:
        if task_id not in self._trace_of:
            raise ValueError(f"unknown task: {task_id!r}")
        trace_id = self._trace_of[task_id]
        if trace_id not in self._ledgers:
            self._ledgers[trace_id] = self._factory(trace_id)
        return self._ledgers[trace_id]

    def _today(self) -> str:
        return self._clock().date().isoformat()
