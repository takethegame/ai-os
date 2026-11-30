# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The memory subsystem: L2 substrate + L3 operational profiles.

Four-tier model (ADR-0001 + ADR-0003, docs/memory-subsystem.md §0):

- L2 (this module's MemoryStore) is the cross-app user memory — the
  user's asset. The protocol is unified here while storage stays
  plural: this store is one swappable provider with zero privilege,
  invoked through OSAP capabilities. Writes are consent-gated (fail
  closed), recall is subject-partitioned with filter-before-ranking
  (semantic similarity never bypasses a filter), forget is a tombstone
  plus derived-vector deletion, and export is the portability
  guarantee.
- L3 (CapabilityMemory here; Budget in the scheduler package) holds
  the OS's own operational knowledge — capability runtime profiles —
  never user content.

The embed callable is injected (ADR-0002 base contract's embedding
interface in production; no model is bundled).
"""

import secrets

from ._host import ensure_osap

ensure_osap()

from osap import OsapError

#: L2 — cross-app user memory scopes (protocol-defined, provider-plural).
L2_USER_SCOPES = ("preference", "fact", "episode", "artifact-summary")

#: L3 — the OS's own operational scopes (ADR-0001); written by OS
#: services, never through remember().
L3_OPERATIONAL_SCOPES = ("scheduling", "capability")

ALL_SCOPES = L2_USER_SCOPES + L3_OPERATIONAL_SCOPES

#: ADR-0003 / memory-subsystem §2: explicit preferences always ask;
#: task-fact classes remember after the first consent ("可关" by
#: flipping the rule to "always").
DEFAULT_CONSENT_POLICY = {
    "preference": "always",
    "fact": "first_use",
    "episode": "first_use",
    "artifact-summary": "first_use",
}


def parse_mem_id(uri: str) -> tuple[str, str, str]:
    """`mem://<subject>/<scope>/<id>` → (subject, scope, id)."""

    if not isinstance(uri, str) or not uri.startswith("mem://"):
        raise ValueError(f"not a mem:// id: {uri!r}")
    parts = uri[len("mem://"):].split("/")
    if len(parts) != 3 or not all(parts):
        raise ValueError(f"mem:// id must be <subject>/<scope>/<id>: {uri!r}")
    subject, scope, memory_id = parts
    if scope not in ALL_SCOPES:
        raise ValueError(f"unknown memory scope: {scope!r}")
    return subject, scope, memory_id


def make_mem_id(subject: str, scope: str) -> str:
    return f"mem://{subject}/{scope}/mem_{secrets.token_hex(8)}"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def _stamp(moment) -> str:
    return moment.isoformat().replace("+00:00", "Z")


class ConsentGate:
    """Consent for memory writes — fail closed (memory-subsystem §2).

    `verifier(receipt_id, subject, agent, scope) -> bool` is injected
    (production: the OSAP PCS verification); with no verifier, every
    receipt fails — the same discipline as the OSAP EventBroker's
    authorize hook.
    """

    def __init__(self, *, verifier=None, policy: dict | None = None) -> None:
        if verifier is not None and not callable(verifier):
            raise ValueError("verifier must be callable")
        for scope in policy or {}:
            if scope not in ALL_SCOPES:
                raise ValueError(f"unknown scope in consent policy: {scope!r}")
        self.verifier = verifier
        self.policy = {**DEFAULT_CONSENT_POLICY, **(policy or {})}
        self._granted: set[tuple] = set()

    def check(self, *, subject: str, agent: str, scope: str, receipt_id: str | None) -> None:
        rule = self.policy.get(scope, "always")
        if rule == "never":
            return  # deployment switched consent off for this scope
        if rule == "first_use" and (subject, agent, scope) in self._granted:
            return  # first consent covers later writes ("首次同意后默记")
        if not receipt_id:
            raise OsapError(
                "POLICY_CONSENT_REQUIRED",
                "memory write requires a consent receipt",
                details={"subject": subject, "agent": agent, "scope": scope},
            )
        if self.verifier is None or not self.verifier(receipt_id, subject, agent, scope):
            raise OsapError(
                "POLICY_CONSENT_REQUIRED",
                "the consent receipt did not verify (fail closed)",
                details={"subject": subject, "agent": agent, "scope": scope},
            )
        self._granted.add((subject, agent, scope))


class MemoryStore:
    """The L2 substrate: remember / recall / forget / export."""

    def __init__(self, *, embed, consent: ConsentGate | None = None, clock=None) -> None:
        if not callable(embed):
            raise ValueError("embed must be a callable (ADR-0002 base contract)")
        self.embed = embed
        self.consent = consent or ConsentGate()
        self._clock = clock or _now
        self._records: dict[str, dict] = {}   # uri -> record (tombstones kept for id safety)
        self._vectors: dict[str, list] = {}   # uri -> derived vector (deleted on forget)

    def remember(
        self,
        subject: str,
        scope: str,
        content: str,
        *,
        agent: str,
        consent_receipt_id: str | None = None,
    ) -> dict:
        if scope not in L2_USER_SCOPES:
            raise ValueError(
                f"remember() takes L2 user scopes {L2_USER_SCOPES}; "
                f"operational scopes {L3_OPERATIONAL_SCOPES} are written by OS services"
            )
        if not isinstance(content, str) or not content:
            raise ValueError("content must be a non-empty string")
        self.consent.check(
            subject=subject, agent=agent, scope=scope, receipt_id=consent_receipt_id
        )
        uri = make_mem_id(subject, scope)
        record = {
            "id": uri,
            "subject": subject,
            "scope": scope,
            "content": content,
            "agent": agent,
            "consent_receipt_id": consent_receipt_id,
            "created_at": _stamp(self._clock()),
            "tombstone": False,
        }
        self._records[uri] = record
        self._vectors[uri] = list(self.embed(content))
        return dict(record)

    def recall(self, subject: str, query: str, *, scope: str | None = None, limit: int = 5) -> list[dict]:
        """Hybrid-ranked recall; the query vector is used once and discarded."""

        if scope is not None and scope not in L2_USER_SCOPES:
            raise ValueError(f"recall takes L2 user scopes: {scope!r}")
        if not isinstance(query, str) or not query:
            raise ValueError("query must be a non-empty string")
        query_vector = self.embed(query)  # local, ephemeral — never stored

        hits = []
        for uri, record in self._records.items():
            if record["tombstone"] or record["subject"] != subject:
                continue
            if scope is not None and record["scope"] != scope:
                continue
            similarity = _cosine(query_vector, self._vectors.get(uri, []))
            if similarity <= 0:
                continue
            hit = dict(record)
            hit["similarity"] = round(similarity, 4)
            hits.append(hit)
        hits.sort(key=lambda h: (-h["similarity"], h["id"]))
        return hits[: max(int(limit), 0)]

    def forget(self, uri: str, *, subject: str) -> bool:
        """Tombstone + delete the derived vector. Idempotent; returns whether it deleted."""

        record = self._records.get(uri)
        if record is None or record["tombstone"]:
            return False
        if record["subject"] != subject:
            raise OsapError(
                "POLICY_DENIED",
                "memory can only be forgotten by its own subject",
                details={"id": uri, "subject": subject},
            )
        record["tombstone"] = True
        record["forgotten_at"] = _stamp(self._clock())
        self._vectors.pop(uri, None)  # the derived embedding dies with the content
        return True

    def export(self, subject: str) -> list[dict]:
        """The ADR-0004 portability guarantee: everything, detached, nothing hidden."""

        return [
            dict(record) for record in self._records.values()
            if record["subject"] == subject and not record["tombstone"]
        ]


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)
