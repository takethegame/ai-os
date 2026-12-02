# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""Restart-time re-issuance for pre-authorized triggers (service-identity.md).

A capability token's `audience` carries an unpredictable instance id
(OSAP §4.2), so a service restart invalidates outstanding tokens. The
pre-authorization, however, is the consent receipt plus the capped
minting form — the token is its short-lived projection. Option B: the
OS's CA re-issues the projection for the new instance under the same
caps, and the registry swaps the reference atomically.

Invariants:

- re-issuance never extends `exp` (it refreshes the instance binding,
  not the authorization);
- the new token keeps the old token's parent lineage, so the old cap's
  revocation cascades over its children but never over the new token;
- revoke-then-issue, and no token is ever minted from a revoked parent;
- a lapsed receipt is terminal (`consent_lapsed`), not silently renewed.

The CA owns signing; `sign(token_without_proof) -> proof` is injected,
the same seam as the memory store's `embed`.
"""

import copy
import secrets
from datetime import datetime, timezone

from ._host import ensure_osap

ensure_osap()

from osap import OsapError, capability


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def reissue_for_restart(
    registry,
    authority: "capability.CapabilityAuthority",
    *,
    audience: str,
    sign,
    verify_receipt=None,
    now: datetime | None = None,
    cap_id_factory=None,
) -> list[dict]:
    """Re-issue every active trigger's token for `audience`.

    Returns one record per re-issued trigger:
    `{"trigger_id", "old_cap_id", "new_cap_id"}`. Triggers already bound
    to `audience` are left alone; triggers whose receipt no longer
    verifies, whose token expired, or whose parent was revoked are
    retired (fail closed) and do not appear in the result.
    """

    if not callable(sign):
        raise ValueError("sign must be callable (the CA's signing seam)")
    if verify_receipt is not None and not callable(verify_receipt):
        raise ValueError("verify_receipt must be callable when provided")
    moment = now or _utc_now()
    mint = cap_id_factory or (lambda: f"cap_{secrets.token_hex(16)}")

    reissued = []
    for record in registry.active():
        trigger_id = record["trigger_id"]
        old_cap_id = record["token_id"]
        old = authority.issued.get(old_cap_id)
        if old is None:
            raise OsapError(
                "CAPABILITY_UNKNOWN",
                f"the trigger's token is not in the CA's issuance log: {old_cap_id!r}",
            )
        if old["audience"] == audience:
            continue  # already valid for this instance

        if verify_receipt is not None and not verify_receipt(
            record.get("consent_receipt_id"), record
        ):
            registry.retire(trigger_id, reason="consent_lapsed")
            continue

        if moment.timestamp() >= old["exp"]:
            registry.retire(trigger_id, reason="token_expired")
            continue

        parent = old.get("parent_cap_id")
        if parent is not None and parent in authority.revoked:
            registry.retire(trigger_id, reason="parent_revoked")
            continue

        child = copy.deepcopy(old)
        child["cap_id"] = mint()
        child["audience"] = audience
        child["parent_cap_id"] = parent
        child["iat"] = int(moment.timestamp())
        child["nbf"] = int(moment.timestamp())
        # exp is unchanged: re-issuance refreshes the instance binding,
        # never the authorization window.
        child.pop("proof", None)
        child["proof"] = sign(child)
        capability.validate_token(child)

        # Revoke-then-issue. The new token hangs off the OLD PARENT, so
        # revoking the old cap cascades over its children — not over the
        # replacement.
        authority.revoke(old_cap_id)
        authority.issue(child)
        registry.rebind(trigger_id, child["cap_id"], reason="restart")
        reissued.append(
            {
                "trigger_id": trigger_id,
                "old_cap_id": old_cap_id,
                "new_cap_id": child["cap_id"],
            }
        )
    return reissued
