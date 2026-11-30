# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Load the OSAP host's example documents (manifests, chains, requests).

A plain top-level module (impl/ is not a package); resolves the host
repo with the same rules as the per-package bootstraps.
"""

import json
import os
from pathlib import Path

_SIBLING = Path(__file__).resolve().parents[1].parent / "open-system-agent-protocol" / "examples"


def _examples_dir() -> Path:
    default = Path(__file__).resolve().parent.parent / "open-system-agent-protocol" / "examples"
    override = os.environ.get("OSAP_IMPL")
    if override:
        candidate = Path(override).parent / "examples"
        if candidate.is_dir():
            return candidate
    return default if default.is_dir() else _SIBLING


def load_manifest() -> dict:
    return json.loads((_examples_dir() / "manifest.json").read_text(encoding="utf-8"))
