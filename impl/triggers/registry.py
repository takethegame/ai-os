# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The TriggerRegistry: pre-authorization with a capped blast radius.

docs/triggers.md — the design in executable form:

- creation is a consented act (fail closed without a verifying receipt)
  and REQUIRES the pre-authorized capability token's id — the caps
  (max_uses / max_in_flight) were minted from the consented form;
- firing is at-most-once per (trigger, event) — the two halves of the
  idempotency key; every firing or exhaustion is an OSAP audit event
  (trigger.fired / trigger.exhausted, counts only);
- failure converges: retries are capped with an exhausted terminal
  state, the circuit breaker pauses after consecutive failures, and a
  firing's own events can never re-enter evaluation (cascade depth 1);
- definitions are user assets, subject-partitioned: view/pause/revoke
  only for the owning subject; revocation cascades to the token via
  the injected callback.
"""

import secrets

from ._host import ensure_osap

ensure_osap()

from osap import OsapError
from osap.audit import AuditLedger

from osap.consent_flow import parse_duration

from .conditions import evaluate as _evaluate_condition
from .conditions import validate_condition
from .templates import fill as _fill_template


def _utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)

STATUSES = ("active", "paused", "revoked", "exhausted")

MAX_RETRIES = 3
BREAKER_LIMIT = 5


def _stamp(moment) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _topic_matches(topic: str, pattern: str) -> bool:
    if pattern.endswith("/*"):
        return topic.startswith(pattern[:-1])
    return topic == pattern


def _stamp(moment) -> str:
    return moment.isoformat().replace("+00:00", "Z")


class TriggerRegistry:
    def __init__(
        self,
        *,
        consent_verifier=None,
        on_revoke=None,
        ledger_factory=None,
        clock=None,
        max_retries: int = MAX_RETRIES,
        breaker_limit: int = BREAKER_LIMIT,
    ) -> None:
        if consent_verifier is not None and not callable(consent_verifier):
            raise ValueError("consent_verifier must be callable")
        if on_revoke is not None and not callable(on_revoke):
            raise ValueError("on_revoke must be callable (the token cascade)")
        self._consent_verifier = consent_verifier
        self._on_revoke = on_revoke
        self._ledger_factory = ledger_factory or (lambda trigger_id: AuditLedger(trace_id=trigger_id))
        self._clock = clock or _utc_now
        self._max_retries = max_retries
        self._breaker_limit = breaker_limit
        self._triggers: dict[str, dict] = {}
        self._ledgers: dict[str, AuditLedger] = {}
        self._fired: set = set()  # (trigger_id, event_id) — the idempotency key

    # --- creation and lifecycle ---------------------------------------------------

    def create(
        self,
        definition: dict,
        *,
        token_id: str,
        consent_receipt_id: str | None = None,
    ) -> dict:
        """Register a trigger bound to its pre-authorized token.

        The consent receipt must verify BEFORE the definition is
        accepted (fail closed); the definition's caps are data — the
        token's minting (by the CA, from the consented form) is where
        they become enforceable.
        """

        if not isinstance(definition, dict):
            raise OsapError("SCHEMA_INVALID", "the trigger definition must be an object")
        subject = definition.get("subject")
        topics = definition.get("topics")
        action = definition.get("action")
        limits = definition.get("limits") or {}
        if not isinstance(subject, str) or not subject:
            raise OsapError("SCHEMA_INVALID", "definition.subject is required")
        if not isinstance(topics, list) or not topics or not all(
            isinstance(t, str) and t.startswith("event://") for t in topics
        ):
            raise OsapError("SCHEMA_INVALID", "definition.topics must be event:// URIs")
        if not isinstance(action, dict) or not isinstance(action.get("template"), str):
            raise OsapError("SCHEMA_INVALID", "definition.action.template is required")
        if not isinstance(token_id, str) or not token_id:
            raise OsapError("SCHEMA_INVALID", "the pre-authorized token_id is required")
        validate_condition(definition["condition"]) if "condition" in definition else None
        if "condition" not in definition:
            raise OsapError("SCHEMA_INVALID", "definition.condition is required")

        if self._consent_verifier is None or not self._consent_verifier(
            consent_receipt_id, definition
        ):
            raise OsapError(
                "POLICY_CONSENT_REQUIRED",
                "creating a trigger requires a verified consent receipt (fail closed)",
                details={"subject": subject},
            )

        trigger_id = f"trigger://{subject}/t_{secrets.token_hex(8)}"
        ttl = limits.get("ttl")
        record = {
            "trigger_id": trigger_id,
            "subject": subject,
            "topics": list(topics),
            "condition": definition["condition"],
            "action": dict(action),
            "limits": {
                "max_uses": limits.get("max_uses"),
                "max_in_flight": limits.get("max_in_flight"),
                "ttl": ttl,
            },
            "token_id": token_id,
            # Kept for re-verification and restart-time re-issuance: the
            # pre-authorization is the receipt + the minted form, not the
            # process-bound token (docs/service-identity.md).
            "consent_receipt_id": consent_receipt_id,
            "status": "active",
            "failures": 0,
            "uses_left": limits.get("max_uses"),
            "expires_at": (
                _stamp(self._clock() + parse_duration(ttl)) if ttl else None
            ),
        }
        self._triggers[trigger_id] = record
        return dict(record)

    def pause(self, subject: str, trigger_id: str) -> dict:
        record = self._require(subject, trigger_id)
        if record["status"] == "paused":
            raise ValueError(f"trigger already paused: {trigger_id!r}")
        record["status"] = "paused"
        return dict(record)

    def resume(self, subject: str, trigger_id: str) -> dict:
        record = self._require(subject, trigger_id)
        if record["status"] != "paused":
            raise ValueError(f"trigger is not paused: {trigger_id!r}")
        record["status"] = "active"
        record["failures"] = 0  # resuming clears the breaker
        return dict(record)

    def revoke(self, subject: str, trigger_id: str, *, reason: str) -> dict:
        """Revoke the trigger; the pre-authorized token's revocation cascades."""

        record = self._require(subject, trigger_id)
        if not reason:
            raise OsapError("SCHEMA_INVALID", "a revocation needs a reason")
        record["status"] = "revoked"
        if self._on_revoke is not None:
            self._on_revoke(record["token_id"], reason)
        return dict(record)

    def view(self, subject: str) -> list[dict]:
        """One subject's triggers — the partition is the multi-user boundary."""

        return [dict(record) for record in self._triggers.values() if record["subject"] == subject]

    # --- firing ---------------------------------------------------------------------

    def handle_event(self, event: dict, *, execute) -> dict:
        """Match, evaluate, and fire; `execute(token_id, filled_action, attempt)` runs the step."""

        if not isinstance(event, dict) or not event.get("topic"):
            raise OsapError("SCHEMA_INVALID", "an event needs a topic")
        if (event.get("origin") or {}).get("trigger"):
            # Cascade depth 1: a firing's own events never re-enter evaluation.
            raise OsapError(
                "POLICY_DENIED",
                "events produced by a firing cannot trigger again (cascade ban)",
                details={"event_id": event.get("event_id")},
            )

        event_id = event.get("event_id")
        if not event_id:
            raise OsapError("SCHEMA_INVALID", "an event needs an event_id (the idempotency half)")

        fired, skipped = [], []
        for record in self._triggers.values():
            if record["status"] != "active":
                continue
            if not any(_topic_matches(event["topic"], pattern) for pattern in record["topics"]):
                continue
            if not _evaluate_condition(record["condition"], event, now=self._clock()):
                skipped.append(record["trigger_id"])
                continue
            key = (record["trigger_id"], event_id)
            if key in self._fired:
                continue  # at-most-once per (trigger, event)
            outcome = self._fire(record, event, event_id, execute)
            if outcome["status"] == "fired":
                self._fired.add(key)
            fired.append(outcome)
        return {"fired": fired, "skipped": skipped}

    def _fire(self, record: dict, event: dict, event_id: str, execute) -> dict:
        trigger_id = record["trigger_id"]

        if record["expires_at"] is not None:
            now = self._clock()
            expiry = record["expires_at"].replace("Z", "+00:00")
            from datetime import datetime
            if now >= datetime.fromisoformat(expiry):
                record["status"] = "exhausted"
                self._exhausted(record, event_id, "ttl_expired")
                return {"trigger_id": trigger_id, "status": "exhausted", "reason": "ttl_expired"}
        if record["uses_left"] is not None and record["uses_left"] <= 0:
            record["status"] = "exhausted"
            self._exhausted(record, event_id, "uses_exhausted")
            return {"trigger_id": trigger_id, "status": "exhausted", "reason": "uses_exhausted"}
        if record["failures"] >= self._breaker_limit:
            record["status"] = "paused"
            self._exhausted(record, event_id, "circuit_breaker")
            return {"trigger_id": trigger_id, "status": "paused", "reason": "circuit_breaker"}

        try:
            filled = _fill_template(record["action"]["template"], event)
        except OsapError:
            # A template that cannot resolve fails EVERY time — a
            # definition bug, so it is terminal, not retried.
            record["status"] = "exhausted"
            self._exhausted(record, event_id, "template_unresolved")
            return {"trigger_id": trigger_id, "status": "exhausted", "reason": "template_unresolved"}

        last_error = None
        for attempt in range(1, self._max_retries + 1):
            try:
                execute(record["token_id"], filled, attempt)
            except Exception as error:  # the step failed — retry, then converge
                last_error = error
                record["failures"] += 1
                continue
            record["failures"] = 0
            if record["uses_left"] is not None:
                record["uses_left"] -= 1
            self._audit(record, "trigger.fired", event_id, attempt=attempt)
            return {"trigger_id": trigger_id, "status": "fired", "attempt": attempt,
                    "action": filled}

        self._exhausted(record, event_id, "retries_exhausted")
        if record["failures"] >= self._breaker_limit:
            # The breaker check runs HERE (immediately after the failure),
            # not at the next fire's start — a broken trigger pauses itself.
            record["status"] = "paused"
            self._exhausted(record, event_id, "circuit_breaker")
        return {"trigger_id": trigger_id, "status": "exhausted",
                "reason": "retries_exhausted", "error": str(last_error)}

    # --- lifecycle (docs/service-identity.md option B) -------------------------------

    def active(self) -> list[dict]:
        """Every active trigger (the OS orchestrator's restart sweep)."""

        return [dict(record) for record in self._triggers.values() if record["status"] == "active"]

    def rebind(self, trigger_id: str, new_token_id: str, *, reason: str = "reissued") -> dict:
        """Point a trigger at its re-issued token (atomic swap + audit).

        Re-issuance itself is the CA's act (revoke the old cap, mint the
        new one); the registry only swaps the projection and records it.
        The pre-authorization — the receipt + the capped form — did not
        change, so the trigger keeps its identity, uses and expiry.
        """

        record = self._triggers.get(trigger_id)
        if record is None:
            raise OsapError("TRIGGER_NOT_FOUND", f"unknown trigger: {trigger_id!r}")
        if not isinstance(new_token_id, str) or not new_token_id:
            raise OsapError("SCHEMA_INVALID", "the re-issued token_id is required")
        old_token_id = record["token_id"]
        if old_token_id == new_token_id:
            return dict(record)  # idempotent: no second audit entry
        record["token_id"] = new_token_id
        self._audit(
            record, "capability.exercised", f"reissue:{new_token_id}",
            decision="allow",
            extensions={
                "capability": "cap://os/triggers",
                "operation": "reissue",
                "reissued_from": old_token_id,
                "reissued_to": new_token_id,
                "reason": reason,
            },
        )
        return dict(record)

    def retire(self, trigger_id: str, *, reason: str) -> dict:
        """Terminal state for a trigger whose authorization lapsed at restart."""

        record = self._triggers.get(trigger_id)
        if record is None:
            raise OsapError("TRIGGER_NOT_FOUND", f"unknown trigger: {trigger_id!r}")
        record["status"] = "exhausted"
        self._exhausted(record, f"retire:{trigger_id}", reason)
        return dict(record)

    # --- audit (the OSAP chain; counts only) ----------------------------------------

    def _ledger_for(self, trigger_id: str) -> AuditLedger:
        if trigger_id not in self._ledgers:
            self._ledgers[trigger_id] = self._ledger_factory(trigger_id)
        return self._ledgers[trigger_id]

    def _audit(self, record: dict, action: str, event_id: str, *, attempt: int | None = None,
               reason: str | None = None, decision: str | None = None,
               extensions: dict | None = None) -> dict:
        event = {
            "actor": "agent://system/triggers#0",
            "action": action,
            "target": record["trigger_id"],
            "decision": decision or ("allow" if action == "trigger.fired" else "deny"),
            "trigger_id": record["trigger_id"],
            "event_id": event_id,
        }
        if attempt is not None:
            event["attempt"] = attempt
        if reason is not None:
            event["reason"] = reason
        if extensions is not None:
            event["extensions"] = extensions
        return self._ledger_for(record["trigger_id"]).append(event)

    def _exhausted(self, record: dict, event_id: str, reason: str) -> dict:
        return self._audit(record, "trigger.exhausted", event_id, reason=reason)

    # --- internals ----------------------------------------------------------------------

    def _require(self, subject: str, trigger_id: str) -> dict:
        record = self._triggers.get(trigger_id)
        if record is None or record["subject"] != subject:
            raise OsapError(
                "POLICY_DENIED",
                "triggers are subject-partitioned; only the owner may act",
                details={"trigger_id": trigger_id, "subject": subject},
            )
        return record
