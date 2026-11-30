# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""L3 operational profiles: what the OS knows about app capabilities.

ADR-0001 scope: runtime profiles of each app's capabilities (measured
success rates, latency, failure patterns) — the OS's own knowledge,
never user content. Subject-partitioned (ADR-0003): one user's usage
never feeds another user's profile. Updates are weighted with outlier
suppression so a single manipulated observation cannot dominate
(memory-subsystem §3 防投毒). Ranking-neutrality note (ADR-0004):
profiles may only inform scheduling and explainable ranking; they are
never published to the RFS and never act as a hidden signal.
"""

from ._host import ensure_osap

ensure_osap()

#: EWMA weight for latency updates.
ALPHA = 0.2

#: A single observation may move the EWMA by at most this multiple of
#: the current average — the outlier clamp (操纵抑制).
OUTLIER_FACTOR = 10.0


class CapabilityMemory:
    def __init__(self, clock=None) -> None:
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable")
        self._clock = clock
        self._profiles: dict[tuple, dict] = {}  # (subject, agent) -> stats

    def observe(self, subject: str, agent: str, *, success: bool, latency_ms: int) -> None:
        if not isinstance(success, bool):
            raise ValueError("success must be a boolean")
        if not isinstance(latency_ms, int) or isinstance(latency_ms, bool) or latency_ms < 0:
            raise ValueError("latency_ms must be a non-negative integer")
        key = (subject, agent)
        stats = self._profiles.setdefault(
            key, {"count": 0, "successes": 0, "latency_ewma": 0.0}
        )
        ewma = stats["latency_ewma"]
        if stats["count"] and ewma > 0:
            latency_ms = min(latency_ms, int(OUTLIER_FACTOR * ewma))  # clamp outliers
        stats["count"] += 1
        stats["successes"] += 1 if success else 0
        stats["latency_ewma"] = (
            float(latency_ms) if stats["count"] == 1
            else ALPHA * latency_ms + (1 - ALPHA) * ewma
        )

    def profile(self, subject: str, agent: str) -> dict | None:
        """The detached profile; `success_rate` and `latency_ewma` rounded."""

        stats = self._profiles.get((subject, agent))
        if stats is None or stats["count"] == 0:
            return None
        return {
            "count": stats["count"],
            "success_rate": round(stats["successes"] / stats["count"], 4),
            "latency_ewma": round(stats["latency_ewma"], 1),
        }

    def reset(self, *, subject: str | None = None, agent: str | None = None) -> int:
        """The user's view-and-clear guarantee; returns how many profiles died."""

        if subject is None and agent is None:
            victims = list(self._profiles)
        else:
            victims = [
                key for key in self._profiles
                if (subject is None or key[0] == subject)
                and (agent is None or key[1] == agent)
            ]
        for key in victims:
            del self._profiles[key]
        return len(victims)
