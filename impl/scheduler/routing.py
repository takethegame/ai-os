# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Model routing with the ADR-0002 base ladder and ADR-0004 neutrality.

The ladder: start at `base` (the bundled model, resource zero), climb
to `local` and `cloud` only when the quality requirement demands it.
Within a tier the best measured quality wins with a deterministic
id tie-break — a user-installed model always outranks an equal-quality
OS model (no hidden self-preference). Every decision carries a reason
label: explainability is a MUST (ADR-0004).
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError

TIERS = ("base", "local", "cloud")

#: ADR-0002: the bundled base model is replaceable because everything
#: depends only on this contract — three interfaces with quality floors
#: whose numbers are fixed by public evals at implementation time.
BASE_CONTRACT = {
    "interfaces": ("intent-classification", "embedding", "restricted-generation"),
    "quality_floors": "eval-defined",
    "replaceable": True,
}


def _as_model(spec) -> dict:
    model = dict(spec)
    tier = model.get("tier")
    if tier not in TIERS:
        raise ValueError(f"model tier must be one of {TIERS}: {spec!r}")
    quality = model.get("quality")
    if not isinstance(quality, (int, float)) or isinstance(quality, bool) or not (
        0.0 <= quality <= 1.0
    ):
        raise ValueError(f"model quality must be a number in [0, 1]: {spec!r}")
    model["quality"] = float(quality)
    if not model.get("id"):
        raise ValueError(f"model id is required: {spec!r}")
    return model


class ModelRouter:
    """The ADR-0002 ladder with policy overrides and explained choices."""

    def __init__(self, models=None, *, policy: dict | None = None) -> None:
        self.models: dict[str, dict] = {}
        for spec in models or []:
            self.register(spec)
        self.policy = dict(policy or {})

    def register(self, spec: dict) -> None:
        model = _as_model(spec)
        self.models[model["id"]] = model

    def route(self, *, requirement: float | None = None, policy: dict | None = None) -> dict:
        """Pick a model; returns `{model, reason, degraded, candidates}`."""

        if requirement is not None and not (
            isinstance(requirement, (int, float)) and not isinstance(requirement, bool)
            and 0.0 <= requirement <= 1.0
        ):
            raise ValueError("requirement must be a number in [0, 1]")
        merged = {**self.policy, **(policy or {})}
        forbidden = set(merged.get("forbidden") or ())
        fixed = merged.get("fixed")
        cloud_allowed = merged.get("cloud_allowed", True)

        if fixed is not None:
            if fixed not in self.models:
                raise OsapError(
                    "POLICY_DENIED",
                    "policy fixes a model that is not registered",
                    details={"fixed": fixed},
                )
            return self._decision(self.models[fixed], "policy:fixed", merged)

        eligible = [
            m for m in self.models.values()
            if m["id"] not in forbidden
            and (cloud_allowed or m["tier"] != "cloud")
        ]
        if not eligible:
            raise OsapError(
                "POLICY_DENIED",
                "no model is available under the routing policy",
                details={"cloud_allowed": cloud_allowed, "forbidden": sorted(forbidden)},
            )

        met = [m for m in eligible if requirement is None or m["quality"] >= requirement]
        if met:
            # The ladder: the LOWEST tier that satisfies the requirement,
            # best quality within the tier, deterministic id tie-break
            # (ascending — equal quality is not an invitation to gamble).
            tier = min((m["tier"] for m in met), key=TIERS.index)
            best = min((m for m in met if m["tier"] == tier), key=lambda m: (-m["quality"], m["id"]))
            return self._decision(best, f"ladder:{tier}", merged)

        # Nothing meets the requirement. If only the cloud could, policy
        # degrades to the best local option — never a silent escape of the
        # data off the device.
        if not cloud_allowed and any(m["tier"] == "cloud" for m in self.models.values()):
            best = min(eligible, key=lambda m: (-m["quality"], m["id"]))
            return self._decision(best, "degraded:cloud_forbidden", merged, degraded=True)
        best = min(eligible, key=lambda m: (-m["quality"], m["id"]))
        return self._decision(best, "degraded:no-model-meets-requirement", merged, degraded=True)

    def _decision(self, model: dict, reason: str, policy: dict, *, degraded: bool = False) -> dict:
        return {
            "model": model["id"],
            "tier": model["tier"],
            "reason": reason,
            "degraded": degraded,
            "candidates": sorted(m["id"] for m in self.models.values()),
        }
