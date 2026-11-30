# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The consent shell: the AI OS's UAC surface (architecture.md §2.3).

The trust anchor of the system is the consent dialog — the moment a
user approves an L3 action is the moment they exercise the OS's
highest authority. The shell is the PRESENTATION of the OSAP consent
protocol, and ADR-0004 applies: the shell has zero protocol-outside
privilege.

Reference-shell commitments (all testable, all rendering-only):

1. every decision element is shown — risk, actions, resources,
   summary, the intent preview (what/data/cost/ttl/irreversible), the
   offered options, and the expiry;
2. deny is ALWAYS available, even when the requester did not list it —
   refusal is a system right, not an option someone grants;
3. no default choice — nothing is pre-selected, and a choice for an
   option that was not rendered is rejected (no back-room options);
4. the shell never fabricates authorization: an allow decision goes
   through the OSAP ConsentFlow's grant (PCS-signed, pending
   activation); without the flow there is no receipt, and a forged one
   fails verification.
"""

import copy

from ._host import ensure_osap

ensure_osap()

from osap import OsapError
from osap.consent_flow import DENY_OPTION

#: What the human must always see before deciding (§10.2's decision elements).
REQUIRED_VIEW_FIELDS = (
    "request_id", "agent", "audience", "risk", "actions", "resources",
    "summary", "preview", "options", "expires_at",
)


class ConsentShell:
    def __init__(self, flow, *, clock=None) -> None:
        self.flow = flow
        self._clock = clock or flow._clock

    def render(self, payload: dict) -> dict:
        """Turn a consent request (payload or §10.2 envelope) into a view.

        The view adds the reference-shell commitments; it hides nothing
        the protocol carries and adds nothing the protocol would have to
        trust.
        """

        data = payload.get("body", {}).get("data") if isinstance(payload, dict) and "body" in payload else payload
        request_id = data["request_id"]
        record = self.flow._require_pending(request_id)
        preview = data.get("intent_preview") or {}
        options = list(data.get("options") or [])
        if DENY_OPTION not in options:
            options.append(DENY_OPTION)  # refusal is always available
        view = {
            "request_id": request_id,
            "agent": data["agent"],
            "audience": data.get("audience"),
            "risk": data["risk"],
            "actions": list(data.get("actions") or []),
            "resources": list(data.get("resources") or []),
            "summary": data["summary"],
            "preview": {
                "what": preview.get("what"),
                "data": list(preview.get("data") or []),
                "cost": dict(preview.get("cost") or {}),
                "ttl": preview.get("ttl"),
                "irreversible": bool(preview.get("irreversible")),
            },
            "options": options,
            "expires_at": record["expires_at"].isoformat().replace("+00:00", "Z"),
            "commitments": {"no_default_choice": True, "deny_always_available": True},
        }
        return copy.deepcopy(view)

    def decide(self, view: dict, choice: dict) -> dict:
        """Feed the human's decision to the OSAP flow — never around it.

        `choice` = {"option": ...} (+ optional "reason" for deny). The
        shell reserves the cap id (bookkeeping, not authorization) and
        delegates to `flow.grant`/`flow.deny`, which do the signing and
        the audit records.
        """

        if not isinstance(choice, dict) or "option" not in choice:
            raise OsapError("SCHEMA_INVALID", "a decision needs an option")
        option = choice["option"]
        if option not in view.get("options", []):
            # A choice the human was never shown is not a choice.
            raise OsapError(
                "SCHEMA_INVALID",
                "the chosen option was not offered in the rendered view",
                details={"offered": view.get("options", []), "chosen": option},
            )
        request_id = view["request_id"]
        if option == DENY_OPTION:
            return self.flow.deny(request_id, reason=choice.get("reason") or "user_denied")
        if request_id not in self.flow.requests:
            raise OsapError("POLICY_DENIED", "unknown consent request",
                            details={"request_id": request_id})
        if self.flow.requests[request_id]["cap_id"] is None:
            self.flow.reserve_cap_id(request_id)
        return self.flow.grant(request_id, option=option)
