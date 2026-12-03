# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The artifact store engine (roadmap M2 slice 3; docs/architecture.md L3).

What the OS owns here is the PROTOCOL — `obj://` naming and refs
authorization live in OSAP. This engine is one swappable storage
provider (injected backend) with versioning, per-subject quotas, an
LRU cache, and the export/erase portability guarantee. Content is
addressed with the OSAP `obj://sha256:<digest>` format so handles can
go straight into the ContextFabric's `refs` authorization.
"""

from .rights import ArtifactRights, artifact_scope
from .store import ArtifactStore, MemoryBackend, object_uri, parse_object_uri

__all__ = [
    "ArtifactRights",
    "ArtifactStore",
    "MemoryBackend",
    "artifact_scope",
    "object_uri",
    "parse_object_uri",
]
