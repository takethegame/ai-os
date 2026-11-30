# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The distribution channel: the last M2 slice (roadmap #5).

ADR-0004 litmus for this layer:

- **protocol** = the OSAP manifest format and its signature discipline
  (manifest.schema.json, provenance/signature) — this channel does not
  invent either;
- **reference implementation** = this channel — one of MANY: two
  channels share no state, a user picks theirs, and the whole catalog
  is exportable so migration away is always possible (no App Store
  lock-in; the skill market's vitality lives at the channel layer);
- **content** = the vendors' manifests, gated by signature
  verification that FAILS CLOSED: with no verifier injected, publish
  is denied — an unsigned or unverifiable manifest never enters the
  channel (same discipline as the OSAP registry's index_manifest).

Revocation is pull-based and channel-recorded: a revoked app's
manifest fetch is denied, and the journal is append-only.
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError
from osap.registry import MANIFEST_SCHEMA
from osap import schema


def _version_key(version: str) -> tuple:
    """Numeric-aware version ordering: '3.10.0' > '3.9.9'."""

    parts = []
    for piece in str(version).split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append((0, int(digits)) if digits else (1, piece))
    return tuple(parts)


class Channel:
    def __init__(self, *, name: str, verifier=None, clock=None) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("channel name must be a non-empty string")
        if verifier is not None and not callable(verifier):
            raise ValueError("verifier must be callable")
        self.name = name
        self.verifier = verifier
        self._clock = clock
        self.catalog: dict[str, dict] = {}
        self.journal: list[dict] = []  # append-only publish/revoke history

    def _stamp(self) -> str:
        if self._clock is not None:
            return self._clock().isoformat().replace("+00:00", "Z")
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    def publish(self, manifest: dict) -> dict:
        """Verify-then-record; an unverifiable manifest never enters the channel."""

        schema.validate(MANIFEST_SCHEMA, manifest)
        if self.verifier is None or not self.verifier(manifest):
            raise OsapError(
                "AUTH_DENIED",
                "the manifest signature did not verify (fail closed)",
                details={"app": manifest.get("app"), "channel": self.name},
            )
        app = manifest["app"]
        previous = self.catalog.get(app)
        if previous is not None and _version_key(manifest["version"]) < _version_key(previous["version"]):
            raise OsapError(
                "POLICY_DENIED",
                "a downgrade cannot be published over an existing version",
                details={"app": app, "published": previous["version"], "incoming": manifest["version"]},
            )
        self.catalog[app] = dict(manifest)
        self.journal.append({"action": "published", "app": app,
                             "version": manifest["version"], "ts": self._stamp()})
        return dict(manifest)

    def fetch(self, app: str) -> dict:
        manifest = self.catalog.get(app)
        if manifest is None:
            raise OsapError(
                "POLICY_DENIED",
                "the app is not published on this channel",
                details={"app": app, "channel": self.name},
            )
        revocations = [e for e in self.journal if e["action"] == "revoked" and e["app"] == app]
        if revocations:
            raise OsapError(
                "POLICY_DENIED",
                "the app is revoked on this channel",
                details={"app": app, "reason": revocations[-1]["reason"]},
            )
        return dict(manifest)

    def latest(self, app: str) -> str:
        self.fetch(app)  # unknown or revoked apps have no fetchable latest
        return self.catalog[app]["version"]

    def check_update(self, app: str, installed_version: str) -> dict:
        latest = self.latest(app)
        return {
            "app": app,
            "installed": installed_version,
            "latest": latest,
            "update_available": _version_key(latest) > _version_key(installed_version),
        }

    def revoke(self, app: str, *, reason: str) -> dict:
        if not reason:
            raise OsapError("SCHEMA_INVALID", "a revocation needs a reason")
        if app not in self.catalog:
            raise OsapError("POLICY_DENIED", "unknown app",
                            details={"app": app, "channel": self.name})
        entry = {"action": "revoked", "app": app, "reason": reason, "ts": self._stamp()}
        self.journal.append(entry)
        return dict(entry)

    def export(self) -> dict:
        """The anti-lock-in guarantee: the whole catalog, detached."""

        return {
            "channel": self.name,
            "catalog": {app: dict(m) for app, m in self.catalog.items()},
            "journal": [dict(e) for e in self.journal],
        }
