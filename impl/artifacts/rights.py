# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""User data rights over the artifact store (capability-surface §1).

`forget`, `erase`, and `export` are the USER's rights, not an agent
capability. The capability surface says it plainly: a user's direct
action in the Shell does not travel the capability path — it uses the
OSAP ConsentFlow's user-side primitives, and no agent token is minted
for it. An agent acting for the user must hold the user's authorization.

This gate is that seam. It accepts exactly one form of authority: a
PCS-signed consent receipt whose

- `user` is the subject whose data is touched,
- `decision` is `grant`,
- `actions` cover the operation,
- `resources` contain the subject's artifact scope, and
- `audience` is this service,

with a proof the injected verifier accepts, an unexpired
`constraints.expires_at`, and a `constraints.max_uses` budget that has
not run out. A capability token is not accepted anywhere — there is no
code path from an agent token to these methods.

The store stays a pure engine; this module is the authorization layer
above it. Audit is zero-wire: `capability.exercised` with the operation
in `extensions`, the same action the other OS services use.
"""

from ._host import ensure_osap

ensure_osap()

from osap import OsapError, schema
from osap.clock import parse_timestamp

#: The consent resource that names a subject's artifact namespace.
SCOPE_PREFIX = "artifacts:"

#: The receipt operations this gate understands.
OPERATIONS = ("forget", "erase", "export")


def artifact_scope(subject: str) -> str:
    """The consent resource for a subject's artifacts.

    Resource strings are opaque labels in OSAP (like `calendar:primary`);
    this one names "everything this subject holds in the artifact store".
    """

    if not isinstance(subject, str) or not subject:
        raise ValueError("subject must be a non-empty string")
    return f"{SCOPE_PREFIX}{subject}"


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


class ArtifactRights:
    """Consent-gated forget / erase / export (user actions, fail closed).

    `verifier(receipt) -> receipt` is injected: `ConsentFlow.verify_receipt`
    in the single-process path, `KeyRegistry.require_receipt` when the PCS
    key lives in a registry. It must raise on an invalid proof; with no
    verifier every receipt fails closed.
    """

    def __init__(
        self,
        store,
        *,
        verifier=None,
        service: str = "agent://system/artifacts#0",
        clock=None,
        ledger=None,
    ) -> None:
        if verifier is not None and not callable(verifier):
            raise ValueError("verifier must be callable")
        if not isinstance(service, str) or not service.startswith("agent://"):
            raise ValueError("service must be an agent:// identity")
        self.store = store
        self.verifier = verifier
        self.service = service
        self._clock = clock or _now
        self.ledger = ledger
        self._uses: dict[str, int] = {}

    # --- the gate --------------------------------------------------------------

    def _authorize(self, receipt, *, subject: str, action: str) -> dict:
        if action not in OPERATIONS:
            raise ValueError(f"unknown artifact right: {action!r}")
        if receipt is None:
            raise OsapError(
                "POLICY_CONSENT_REQUIRED",
                f"artifact {action} is a user right and needs a consent receipt",
                details={"subject": subject, "action": action},
            )

        schema.validate("consent-receipt.schema.json", receipt)
        if self.verifier is None:
            raise OsapError(
                "AUTH_DENIED",
                "no consent verifier is configured (fail closed)",
                details={"reason": "no_verifier", "action": action},
            )
        self.verifier(receipt)  # raises on a forged/revoked/expired key

        if receipt["decision"] != "grant":
            raise OsapError(
                "POLICY_DENIED",
                "the consent decision is not a grant",
                details={"receipt_id": receipt["receipt_id"]},
            )
        if receipt["user"] != subject:
            raise OsapError(
                "POLICY_CONSENT_SCOPE_MISMATCH",
                "the receipt belongs to a different subject",
                details={"receipt_user": receipt["user"], "subject": subject},
            )
        if action not in receipt["actions"]:
            raise OsapError(
                "POLICY_CONSENT_SCOPE_MISMATCH",
                f"the receipt does not cover {action!r}",
                details={"receipt_actions": list(receipt["actions"]), "action": action},
            )
        if artifact_scope(subject) not in receipt["resources"]:
            raise OsapError(
                "POLICY_CONSENT_SCOPE_MISMATCH",
                "the receipt does not cover the subject's artifacts",
                details={
                    "receipt_resources": list(receipt["resources"]),
                    "required": artifact_scope(subject),
                },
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

    # --- the rights ------------------------------------------------------------

    def forget(self, subject: str, name: str, *, receipt) -> int:
        """Tombstone every version of `name` (the user asks to forget it)."""

        self._authorize(receipt, subject=subject, action="forget")
        forgotten = self.store.forget(subject, name)
        self._audit(subject, "forget", receipt, suffix=f"/{name}")
        return forgotten

    def erase(self, subject: str, *, receipt) -> int:
        """Drop the subject's records and blobs (the hard guarantee)."""

        self._authorize(receipt, subject=subject, action="erase")
        erased = self.store.erase(subject)
        self._audit(subject, "erase", receipt)
        return erased

    def export(self, subject: str, *, receipt) -> dict:
        """Export the subject's records and blobs (portability)."""

        self._authorize(receipt, subject=subject, action="export")
        bundle = self.store.export(subject)
        self._audit(subject, "export", receipt)
        return bundle

    # --- audit (the OSAP chain; no new event type) -----------------------------

    def _audit(self, subject: str, action: str, receipt: dict, *, suffix: str = "") -> None:
        if self.ledger is None:
            return
        self.ledger.append(
            {
                "actor": self.service,
                "action": "capability.exercised",
                "target": f"{artifact_scope(subject)}{suffix}",
                "decision": "allow",
                "extensions": {
                    "capability": "cap://os/artifacts",
                    "operation": action,
                    "receipt_id": receipt["receipt_id"],
                },
            }
        )
