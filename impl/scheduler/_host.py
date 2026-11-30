# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Import bootstrap for the OSAP host (docs/inference-scheduling.md §5).

The scheduler is a service ON TOP of the OSAP 0.2 reference
implementation — its metering records go through the OSAP AuditLedger
so the chain semantics (single writer, hash links, the
`inference.metered` whitelist) are the host's, not ours.

Resolution order: the `OSAP_IMPL` environment variable, then the
sibling checkout `../open-system-agent-protocol/impl` relative to this
repository's root.
"""

import os
import sys
from pathlib import Path

_SIBLING = Path(__file__).resolve().parents[2].parent / "open-system-agent-protocol" / "impl"


def ensure_osap() -> None:
    if "osap" in sys.modules:
        return
    path = Path(os.environ.get("OSAP_IMPL", str(_SIBLING)))
    if not path.is_dir():
        raise ImportError(
            "the scheduler requires the OSAP 0.2 reference implementation as its host; "
            "check out takethegame/open-system-agent-protocol next to this repository "
            "or point OSAP_IMPL at its impl/ directory"
        )
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
