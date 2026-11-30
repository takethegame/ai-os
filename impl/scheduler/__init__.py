# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The L1 inference scheduler (docs/inference-scheduling.md, M1).

A local service on top of the OSAP 0.2 reference implementation: model
routing on the ADR-0002 ladder, budget metering through the OSAP audit
chain (`inference.metered`), and the §4 concurrency disciplines
(quota-as-authorization simulated locally pending revision A,
priority inheritance, weighted fair dispatch, DAG-checked waits,
scheduler-internal preemption).
"""

from .admission import InFlight
from .budget import Budget
from .routing import BASE_CONTRACT, TIERS, ModelRouter
from .scheduler import PRIORITY_CLASSES, InferenceScheduler
from .waits import WaitGraph

__all__ = [
    "BASE_CONTRACT",
    "Budget",
    "InFlight",
    "InferenceScheduler",
    "ModelRouter",
    "PRIORITY_CLASSES",
    "TIERS",
    "WaitGraph",
]
