# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The task dashboard and the notification center — shell presentation only.

Both consume protocol state and render it; neither is a trust root:

- `TaskDashboard` renders task state and progress per SUBJECT (the
  multi-user partition of the OSAP subject model — one user's board
  never shows another user's tasks);
- `NotificationCenter` rides the OSAP EventBroker, so subscription
  authorization, at-most-once delivery, and topic filters stay the
  broker's guarantees; the shell only routes events into per-subject
  inboxes and renders them.
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError


class TaskDashboard:
    def __init__(self, *, clock=None) -> None:
        self._clock = clock
        self._tasks: dict[str, dict] = {}

    def register(self, task_id: str, *, subject: str, title: str, agent: str) -> dict:
        if task_id in self._tasks:
            raise ValueError(f"task already on the board: {task_id!r}")
        record = {
            "task_id": task_id,
            "subject": subject,
            "title": title,
            "agent": agent,
            "state": "pending",
            "progress": 0,
            "updated_at": self._now(),
        }
        self._tasks[task_id] = record
        return dict(record)

    def report(self, task_id: str, *, state: str, progress: int | None = None) -> dict:
        """Consume a progress report (the shape the OSAP status route carries)."""

        record = self._tasks.get(task_id)
        if record is None:
            raise OsapError(
                "POLICY_DENIED",
                "progress for a task not on this board",
                details={"task_id": task_id},
            )
        if state not in ("pending", "running", "suspended", "done", "failed", "cancelled"):
            raise OsapError("SCHEMA_INVALID", f"unknown task state: {state!r}")
        if progress is not None:
            if not isinstance(progress, int) or isinstance(progress, bool) or not (
                0 <= progress <= 100
            ):
                raise OsapError("SCHEMA_INVALID", "progress must be an integer in [0, 100]")
            record["progress"] = progress
        record["state"] = state
        record["updated_at"] = self._now()
        return dict(record)

    def view(self, subject: str) -> list[dict]:
        """One subject's board — the partition is the multi-user boundary."""

        return [
            {k: v for k, v in record.items() if k != "subject"}
            for record in self._tasks.values()
            if record["subject"] == subject
        ]

    def _now(self) -> str:
        if self._clock is not None:
            return self._clock().isoformat().replace("+00:00", "Z")
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class NotificationCenter:
    def __init__(self, broker) -> None:
        self.broker = broker
        self._inboxes: dict[str, list] = {}   # subject -> notifications
        self._seen: set = set()               # belt-and-suspenders on the broker's dedup

    def listen(self, subject: str, agent: str, *, topics: list) -> None:
        """Subscribe the subject's agent through the broker's authorization."""

        self.broker.subscribe(agent, topics=topics)
        self._inboxes.setdefault(subject, [])

    def deliver(self, subject: str, event: dict) -> bool:
        """Route an event into one subject's inbox; at-most-once per subject."""

        event_id = event.get("event_id") or event.get("id")
        key = (subject, event_id)
        if key in self._seen:
            return False
        self._seen.add(key)
        self._inboxes.setdefault(subject, []).append(dict(event))
        return True

    def view(self, subject: str) -> list[dict]:
        return [dict(item) for item in self._inboxes.get(subject, [])]
