# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The artifact store: the storage engine above OSAP's object references.

The ADR-0004 answer for this layer (roadmap's litmus):

- **protocol** belongs to OSAP — the `obj://<alg>:<digest>` naming and
  the `refs` authorization (ContextFabric's refcounts, tombstones,
  hard-delete refusal) already exist there; this engine only stores
  what those handles point at;
- **reference implementation** is this store — one swappable provider
  with zero privilege: the backend seam (`write`/`read`/`delete`) is
  injected, so real deployments can put any storage behind it;
- **content** is the user's: per-subject partitioning, per-subject
  byte quotas enforced before writes (`RATE_LIMIT`), and the
  export/erase portability guarantee.

Engine features: content addressing with dedup (identical content is
stored once even across subjects — blobs are shared, records are
partitioned), version chains per (subject, name), an LRU read cache,
and tombstoning consistent with the OSAP semantics (forgetting hides
content; erasing is the user's hard guarantee, with shared blobs kept
until the last referencing subject lets go).
"""

import hashlib
from collections import OrderedDict

from ._host import ensure_osap

ensure_osap()

from osap import OsapError


def _stamp(moment) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def object_uri(digest_hex: str, *, algorithm: str = "sha256") -> str:
    return f"obj://{algorithm}:{digest_hex}"


def parse_object_uri(uri: str) -> tuple[str, str]:
    if not isinstance(uri, str) or not uri.startswith("obj://"):
        raise ValueError(f"not an obj:// uri: {uri!r}")
    algorithm, _, digest = uri[len("obj://"):].partition(":")
    if not algorithm or not digest:
        raise ValueError(f"obj:// uri must be <alg>:<digest>: {uri!r}")
    return algorithm, digest


class MemoryBackend:
    """The seam that makes storage plural: swap this, keep the protocol."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.reads = 0
        self.writes = 0

    def write(self, key: str, content: bytes) -> None:
        self.blobs[key] = bytes(content)
        self.writes += 1

    def read(self, key: str) -> bytes | None:
        self.reads += 1
        return self.blobs.get(key)

    def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


class ArtifactStore:
    def __init__(
        self,
        *,
        backend: MemoryBackend | None = None,
        clock=None,
        quota_bytes: int | None = None,
        cache_size: int = 8,
    ) -> None:
        if quota_bytes is not None and (
            not isinstance(quota_bytes, int) or isinstance(quota_bytes, bool) or quota_bytes < 0
        ):
            raise ValueError("quota_bytes must be a non-negative integer")
        if cache_size < 0:
            raise ValueError("cache_size must be non-negative")
        self.backend = backend or MemoryBackend()
        self._clock = clock or _now
        self._quota = quota_bytes
        # (subject, uri) -> the subject's partition record. Keyed by subject
        # as well as uri because identical bytes are deduplicated across
        # subjects: a shared blob must still have one record per holder.
        self._records: dict[tuple, dict] = {}
        self._versions: dict[tuple, list[dict]] = {} # (subject, name) -> [records]
        self._subject_bytes: dict[str, int] = {}
        self._digest_refs: dict[str, set] = {}       # digest -> subjects holding it
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._cache_size = cache_size

    # --- write -----------------------------------------------------------------

    def put(self, subject: str, name: str, content: bytes) -> dict:
        if not isinstance(subject, str) or not subject:
            raise ValueError("subject must be a non-empty string")
        if not isinstance(name, str) or not name:
            raise ValueError("name must be a non-empty string")
        if not isinstance(content, bytes) or not content:
            raise ValueError("content must be non-empty bytes")

        self._check_quota(subject, len(content))
        digest = hashlib.sha256(content).hexdigest()
        uri = object_uri(digest)

        # Content addressing: identical bytes are stored once, even when
        # two subjects hold them — records stay subject-partitioned.
        if digest not in self._digest_refs:
            self.backend.write(f"sha256:{digest}", content)
        self._digest_refs.setdefault(digest, set()).add(subject)

        used = self._subject_bytes.get(subject, 0)
        self._subject_bytes[subject] = used + len(content)

        history = self._versions.setdefault((subject, name), [])
        record = {
            "uri": uri,
            "name": name,
            "subject": subject,
            "version": len(history) + 1,
            "size": len(content),
            "digest": digest,
            "created_at": _stamp(self._clock()),
            "tombstone": False,
        }
        history.append(dict(record))
        self._records[(subject, uri)] = record
        return dict(record)

    def _check_quota(self, subject: str, incoming: int) -> None:
        if self._quota is None:
            return
        used = self._subject_bytes.get(subject, 0)
        if used + incoming > self._quota:
            raise OsapError(
                "RATE_LIMIT",
                "subject storage quota exhausted",
                details={"reason": "quota_exhausted", "subject": subject,
                         "used": used, "quota": self._quota, "incoming": incoming},
            )

    # --- read ---------------------------------------------------------------------

    def get(self, subject: str, uri: str) -> bytes:
        """Read through the LRU cache; subject-partitioned and tombstone-aware."""

        record = self._records.get((subject, uri))
        if record is None or record["subject"] != subject:
            raise OsapError(
                "POLICY_DENIED",
                "artifact not found in this subject's namespace",
                details={"uri": uri, "subject": subject},
            )
        if record["tombstone"]:
            raise OsapError(
                "POLICY_DENIED",
                "artifact is forgotten (tombstone)",
                details={"uri": uri},
            )
        if uri in self._cache:
            self._cache.move_to_end(uri)
            return self._cache[uri]
        algorithm, digest = parse_object_uri(uri)
        content = self.backend.read(f"{algorithm}:{digest}")
        if content is None:
            raise OsapError(
                "POLICY_DENIED",
                "the blob is missing from the backend",
                details={"uri": uri},
            )
        if self._cache_size:
            self._cache[uri] = content
            if len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return content

    # --- lifecycle -------------------------------------------------------------------

    def versions(self, subject: str, name: str) -> list[dict]:
        """Detached, live version chain for one name."""

        return [
            dict(record) for record in self._versions.get((subject, name), [])
            if not record["tombstone"]
        ]

    def forget(self, subject: str, name: str) -> int:
        """Tombstone every version of a name; blobs are kept while refs may exist."""

        history = self._versions.get((subject, name), [])
        moment = _stamp(self._clock())
        forgotten = 0
        touched = set()
        for record in history:
            if record["tombstone"]:
                continue
            record["tombstone"] = True
            record["forgotten_at"] = moment
            touched.add(record["uri"])
            forgotten += 1
        # Another name of the SAME subject may reference the same
        # content-addressed object; the partition record stays live while any
        # live version does, and only then is the object forgotten.
        for uri in touched:
            live = any(
                not other["tombstone"] and other["uri"] == uri
                for (owner, _name), records in self._versions.items()
                if owner == subject
                for other in records
            )
            partition = self._records.get((subject, uri))
            if partition is None:
                continue
            if live:
                partition["tombstone"] = False
                partition.pop("forgotten_at", None)
            else:
                partition["tombstone"] = True
                partition["forgotten_at"] = moment
                self._cache.pop(uri, None)
        return forgotten

    def erase(self, subject: str) -> int:
        """The ADR-0004 hard guarantee: drop the subject's records and blobs.

        Shared blobs (content-addressed dedup) survive until the LAST
        referencing subject erases.
        """

        erased = 0
        for key, record in list(self._records.items()):
            if record["subject"] != subject:
                continue
            uri = record["uri"]
            digest = record["digest"]
            refs = self._digest_refs.get(digest, set())
            refs.discard(subject)
            if not refs:
                self.backend.delete(f"sha256:{digest}")
                del self._digest_refs[digest]
            del self._records[key]
            self._cache.pop(uri, None)
            erased += 1
        self._subject_bytes.pop(subject, None)
        for key in [k for k in self._versions if k[0] == subject]:
            del self._versions[key]
        return erased

    # --- portability --------------------------------------------------------------------

    def export(self, subject: str) -> dict:
        """Everything the subject holds, detached — records and blobs."""

        records = [dict(r) for r in self._records.values()
                   if r["subject"] == subject and not r["tombstone"]]
        blobs = {r["uri"]: self.get(subject, r["uri"]) for r in records}
        return {"records": records, "blobs": blobs}

    def subject_used(self, subject: str) -> int:
        return self._subject_bytes.get(subject, 0)
