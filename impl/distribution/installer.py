# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Install / update / uninstall over a distribution channel (M4).

The channel answers "what is published?"; the installer answers "what
is on this device?". The two are deliberately separate: a channel is
one of many and owns no protocol privilege (ADR-0004), so installation
is where the client re-checks what it is about to trust.

Discipline, all fail closed:

- the manifest is re-validated and its signature re-verified at install
  time — the channel's publish check protects the channel, not the
  device (distribution.md §4: a compromised channel can only DoS);
- the manifest's `app` must be the app the user asked for;
- install/update/uninstall are USER actions (L3, capability-surface
  §1): the only authority is a PCS-signed consent receipt whose action
  covers the operation, whose resources contain `app://<bundle-id>`,
  and whose audience is this service, with a proof the injected
  verifier accepts, an unexpired `constraints.expires_at`, and an
  unconsumed `constraints.max_uses`;
- update is monotone: the channel already refuses to publish a
  downgrade, and the installer refuses to install one even if a
  malicious channel serves it;
- audit is zero-wire: `capability.exercised` with the operation and
  version in `extensions`, `target` = `app://<bundle-id>`.

The installed manifest is exposed for the RFS: indexing it is the
registry's job (§6 federation), not the channel's and not this
installer's.
"""

import copy

from ._host import ensure_osap

ensure_osap()

from osap import OsapError, schema
from osap.clock import parse_timestamp
from osap.registry import MANIFEST_SCHEMA

from .channel import _version_key


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


class Installer:
    def __init__(
        self,
        channel,
        *,
        receipt_verifier=None,
        manifest_verifier=None,
        service: str = "agent://system/distribution#0",
        clock=None,
        ledger=None,
    ) -> None:
        if receipt_verifier is not None and not callable(receipt_verifier):
            raise ValueError("receipt_verifier must be callable")
        if manifest_verifier is not None and not callable(manifest_verifier):
            raise ValueError("manifest_verifier must be callable")
        if not isinstance(service, str) or not service.startswith("agent://"):
            raise ValueError("service must be an agent:// identity")
        self.channel = channel
        self.receipt_verifier = receipt_verifier
        self.manifest_verifier = manifest_verifier
        self.service = service
        self._clock = clock or _now
        self.ledger = ledger
        self._apps: dict[str, dict] = {}
        self._uses: dict[str, int] = {}

    # --- the gate --------------------------------------------------------------

    def _authorize(self, receipt, *, action: str, app: str) -> dict:
        resource = app  # the app URI is the consent resource
        if receipt is None:
            raise OsapError(
                "POLICY_CONSENT_REQUIRED",
                f"{action} is a user action and needs a consent receipt",
                details={"action": action, "app": app},
            )

        schema.validate("consent-receipt.schema.json", receipt)
        if self.receipt_verifier is None:
            raise OsapError(
                "AUTH_DENIED",
                "no consent verifier is configured (fail closed)",
                details={"reason": "no_verifier", "action": action},
            )
        self.receipt_verifier(receipt)  # raises on a forged/revoked/expired key

        if receipt["decision"] != "grant":
            raise OsapError(
                "POLICY_DENIED",
                "the consent decision is not a grant",
                details={"receipt_id": receipt["receipt_id"]},
            )
        if action not in receipt["actions"]:
            raise OsapError(
                "POLICY_CONSENT_SCOPE_MISMATCH",
                f"the receipt does not cover {action!r}",
                details={"receipt_actions": list(receipt["actions"]), "action": action},
            )
        if resource not in receipt["resources"]:
            raise OsapError(
                "POLICY_CONSENT_SCOPE_MISMATCH",
                "the receipt does not cover this app",
                details={"receipt_resources": list(receipt["resources"]), "required": resource},
            )
        if receipt["audience"] != self.service:
            raise OsapError(
                "POLICY_CONSENT_SCOPE_MISMATCH",
                "the receipt was granted to a different service",
                details={"receipt_audience": receipt["audience"], "service": self.service},
            )

        constraints = receipt.get("constraints") or {}
        expires_at = constraints.get("expires_at")
        if expires_at and parse_timestamp(expires_at) <= self._clock():
            raise OsapError(
                "POLICY_CONSENT_EXPIRED",
                "the consent receipt has expired",
                details={"receipt_id": receipt["receipt_id"], "expires_at": expires_at},
            )

        max_uses = constraints.get("max_uses")
        used = self._uses.get(receipt["receipt_id"], 0)
        if max_uses is not None and used >= max_uses:
            raise OsapError(
                "POLICY_DENIED",
                "the consent receipt has no uses left",
                details={
                    "receipt_id": receipt["receipt_id"],
                    "reason": "consent_exhausted",
                    "max_uses": max_uses,
                },
            )
        self._uses[receipt["receipt_id"]] = used + 1
        return receipt

    def _verify(self, manifest: dict, app: str) -> dict:
        """Client-side re-check: schema, app identity, signature (fail closed)."""

        schema.validate(MANIFEST_SCHEMA, manifest)
        if manifest.get("app") != app:
            raise OsapError(
                "POLICY_DENIED",
                "the channel returned a manifest for a different app",
                details={"requested": app, "served": manifest.get("app")},
            )
        if self.manifest_verifier is None or not self.manifest_verifier(manifest):
            raise OsapError(
                "AUTH_DENIED",
                "the manifest signature did not verify at install time (fail closed)",
                details={"app": app, "channel": getattr(self.channel, "name", None)},
            )
        return manifest

    # --- the lifecycle ---------------------------------------------------------

    def install(self, app: str, *, receipt) -> dict:
        self._authorize(receipt, action="install", app=app)
        if app in self._apps:
            raise OsapError(
                "POLICY_DENIED",
                "the app is already installed; use update",
                details={"app": app, "version": self._apps[app]["version"]},
            )
        manifest = self._verify(self.channel.fetch(app), app)
        record = {
            "app": app,
            "version": manifest["version"],
            "manifest": manifest,
            "channel": getattr(self.channel, "name", None),
            "installed_at": self._stamp(),
        }
        self._apps[app] = record
        self._audit("install", app, manifest["version"], receipt)
        return self._detach(record)

    def update(self, app: str, *, receipt) -> dict:
        self._authorize(receipt, action="update", app=app)
        current = self._apps.get(app)
        if current is None:
            raise OsapError(
                "POLICY_DENIED",
                "the app is not installed",
                details={"app": app},
            )
        manifest = self._verify(self.channel.fetch(app), app)
        if _version_key(manifest["version"]) <= _version_key(current["version"]):
            raise OsapError(
                "POLICY_DENIED",
                "an update must be a newer version",
                details={
                    "app": app,
                    "installed": current["version"],
                    "offered": manifest["version"],
                },
            )
        updated = dict(current)
        updated["version"] = manifest["version"]
        updated["manifest"] = manifest
        updated["updated_at"] = self._stamp()
        self._apps[app] = updated
        self._audit("update", app, manifest["version"], receipt)
        return self._detach(updated)

    def uninstall(self, app: str, *, receipt) -> dict:
        self._authorize(receipt, action="uninstall", app=app)
        record = self._apps.get(app)
        if record is None:
            raise OsapError(
                "POLICY_DENIED",
                "the app is not installed",
                details={"app": app},
            )
        del self._apps[app]
        self._audit("uninstall", app, record["version"], receipt)
        return {"app": app, "version": record["version"], "uninstalled": True}

    # --- state -----------------------------------------------------------------

    def installed(self) -> list[dict]:
        return [self._detach(record) for record in self._apps.values()]

    def view(self, app: str) -> dict | None:
        record = self._apps.get(app)
        return self._detach(record) if record is not None else None

    def check_update(self, app: str) -> dict:
        record = self._apps.get(app)
        if record is None:
            raise OsapError("POLICY_DENIED", "the app is not installed", details={"app": app})
        return self.channel.check_update(app, record["version"])

    # --- helpers ---------------------------------------------------------------

    def _stamp(self) -> str:
        return self._clock().isoformat().replace("+00:00", "Z")

    @staticmethod
    def _detach(record: dict) -> dict:
        return copy.deepcopy(record)

    def _audit(self, operation: str, app: str, version: str, receipt: dict) -> None:
        if self.ledger is None:
            return
        self.ledger.append(
            {
                "actor": self.service,
                "action": "capability.exercised",
                "target": app,
                "decision": "allow",
                "extensions": {
                    "capability": "cap://os/distribution",
                    "operation": operation,
                    "version": version,
                    "receipt_id": receipt["receipt_id"],
                },
            }
        )
