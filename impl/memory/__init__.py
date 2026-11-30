# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The memory subsystem (ADR-0001 + ADR-0003; docs/memory-subsystem.md).

L2 substrate (`MemoryStore`): consent-gated remember, subject-
partitioned recall with filter-before-ranking, tombstoning forget with
derived-vector deletion, and the export portability guarantee.
L3 operational profiles (`CapabilityMemory`): the OS's runtime
knowledge about app capabilities — subject-partitioned, outlier-
clamped, user-clearable, never a hidden ranking signal.

`embed` is injected everywhere (ADR-0002 base contract); no model is
bundled. The store is one swappable L2 provider with zero privilege.
"""

from .profiles import CapabilityMemory
from .store import (
    ALL_SCOPES,
    L2_USER_SCOPES,
    L3_OPERATIONAL_SCOPES,
    ConsentGate,
    MemoryStore,
    make_mem_id,
    parse_mem_id,
)

__all__ = [
    "ALL_SCOPES",
    "CapabilityMemory",
    "ConsentGate",
    "L2_USER_SCOPES",
    "L3_OPERATIONAL_SCOPES",
    "MemoryStore",
    "make_mem_id",
    "parse_mem_id",
]
