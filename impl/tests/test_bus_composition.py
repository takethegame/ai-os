# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""M3.5: the through-the-Bus slice — a trigger firing as an OSAP message.

The unit tests prove the trigger registry's behaviour; this slice
proves the WIRE. A firing constructs a normal `request` envelope,
carries the pre-authorized capability token, and passes the Bus's
§5.4 pre-routing binding gate before any side effect exists:

    event → TriggerRegistry → execute(token, action)
        → OSAP request (auth = the pre-authorized token)
        → Bus.auth_checker (stateless binding: subject/audience/task)
        → receiver re-checks validity and executes

The failure case is the point of the gate: a token whose subject is
not the envelope sender never reaches the receiver, so the registry's
retry loop cannot produce a side effect.
"""

import unittest
from datetime import datetime, timezone

# importing the triggers package first puts the OSAP host on sys.path
from triggers import TriggerRegistry, reissue_for_restart

from osap import Bus, OsapError, capability, envelope
from osap.audit import AuditLedger, verify_chain
from osap.clock import parse_timestamp
from osap.semantic import bag_of_words

from artifacts import ArtifactStore
from memory import CapabilityMemory, ConsentGate, MemoryStore

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SUBJECT = "user-alice"
AGENT = "agent://com.example.orchestrator/main#1a2b"
CALENDAR = "agent://com.example.calendar/agent#9c"
TASK_ID = "task_trigger_0001"
TS = "2026-11-30T12:00:00Z"

CONDITION = {"all": [{"field": "event.data.status", "op": "eq", "value": "changed"}]}
EVENT = {
    "topic": "event://calendar/changed", "event_id": "ev_1",
    "subject": SUBJECT, "data": {"status": "changed", "title": "standup"},
}


def token(**overrides) -> dict:
    base = {
        "osap_cap": "0.1",
        "cap_id": "cap_trigger_0001",
        "issuer": "user://local/alice",
        "subject": AGENT,
        "audience": CALENDAR,
        "task_id": TASK_ID,
        "root_task_id": TASK_ID,
        "actions": ["propose"],
        "resources": ["calendar:primary"],
        "constraints": {"max_uses": 2, "max_in_flight": 1, "max_depth": 1},
        "iat": 1796040000,
        "nbf": 1796040000,
        "exp": 1796043600,
        "parent_cap_id": "cap_parent_0001",
        "depth": 1,
        "proof": {"alg": "EdDSA", "kid": "user-key-1", "sig": "example"},
    }
    base.update(overrides)
    return base


def definition(**overrides) -> dict:
    base = {
        "subject": SUBJECT,
        "topics": ["event://calendar/*"],
        "condition": CONDITION,
        "action": {"template": "create event: {{event.data.title}}"},
        "limits": {"max_uses": 2, "max_in_flight": 1},
    }
    base.update(overrides)
    return base


class BusCompositionTests(unittest.TestCase):
    def build(self, *, token_overrides=None):
        self.token = token(**(token_overrides or {}))
        self.authority = capability.CapabilityAuthority()
        self.authority.issue(self.token)

        def checker(message, auth):
            if auth.get("cap_id") != self.token["cap_id"]:
                raise OsapError("CAPABILITY_UNKNOWN", "unknown cap_id")
            self.authority.check_binding(
                self.token, message, audience=(message.get("to") or {}).get("agent", "")
            )

        self.bus = Bus(auth_checker=checker)
        self.bus.handshake({"osap": "0.1"})
        self.registry = TriggerRegistry(consent_verifier=lambda *args: True, clock=FIXED)
        self.trigger = self.registry.create(
            definition(), token_id=self.token["cap_id"], consent_receipt_id="cr_1"
        )
        self.delivered = []
        self.sequence = 0

        def execute(token_id, action, attempt):
            self.sequence += 1
            message = {
                "osap": "0.1",
                "id": f"msg_trigger_{self.sequence}",
                "type": "request",
                "from": AGENT,
                "to": {"agent": CALENDAR},
                "task": {"id": TASK_ID, "root": TASK_ID, "mode": "supervisor"},
                "auth": {"cap_id": token_id, "token": "opaque-reference-token"},
                "deadline": "2026-11-30T12:05:00Z",
                "body": {
                    "schema": "osap.trigger-action/v1",
                    "data": {"action": action},
                },
                "ts": TS,
            }
            envelope.validate(message)
            self.bus.receive(message)  # §5.4 gate runs here, pre-dispatch
            # The receiver still owns the stateful checks (§5.4).
            self.authority.check_validity(
                self.token, now=parse_timestamp(message["ts"])
            )
            self.delivered.append(action)

        self.execute = execute

    def test_a_firing_rides_the_bus_and_the_audit_chain_verifies(self):
        self.build()
        result = self.registry.handle_event(EVENT, execute=self.execute)
        self.assertEqual(result["fired"][0]["status"], "fired")
        self.assertEqual(self.delivered, ["create event: standup"])
        self.assertEqual(self.bus.side_effects, 1)
        ledger = self.registry._ledger_for(self.trigger["trigger_id"])
        self.assertTrue(verify_chain({"trace_id": self.trigger["trigger_id"], "events": ledger.events}))
        self.assertEqual(ledger.events[-1]["action"], "trigger.fired")

    def test_a_binding_mismatch_never_reaches_the_receiver(self):
        # The token names a different sender than the envelope carries.
        self.build(token_overrides={"subject": "agent://com.example.ghost/main#1"})
        result = self.registry.handle_event(EVENT, execute=self.execute)
        self.assertEqual(result["fired"][0]["status"], "exhausted")
        self.assertEqual(result["fired"][0]["reason"], "retries_exhausted")
        self.assertIn("CAPABILITY_SUBJECT_MISMATCH", result["fired"][0]["error"])
        self.assertEqual(self.delivered, [])  # no side effect, even across retries
        self.assertEqual(self.bus.side_effects, 0)  # refused pre-dispatch

    def test_the_trigger_caps_are_enforced_through_the_wire(self):
        self.build()
        for event_id in ("ev_1", "ev_2"):
            self.registry.handle_event(
                dict(EVENT, event_id=event_id), execute=self.execute
            )
        third = self.registry.handle_event(
            dict(EVENT, event_id="ev_3"), execute=self.execute
        )
        self.assertEqual(third["fired"][0]["status"], "exhausted")
        self.assertEqual(third["fired"][0]["reason"], "uses_exhausted")
        self.assertEqual(len(self.delivered), 2)  # max_uses = 2
        self.assertEqual(self.bus.side_effects, 2)


if __name__ == "__main__":
    unittest.main()


MEMORY_AGENT = "agent://system/memory#1"


class MemoryWireTests(unittest.TestCase):
    """cap://os/memory rides the same gate — the capability-surface contract.

    The Bus gate is stateless (subject/audience/task); the memory service
    re-checks validity and consent before touching the store, which is
    the §5 split applied to an OS service.
    """

    def build(self, *, token_overrides=None):
        self.token = token(
            cap_id="cap_memory_0001",
            audience=MEMORY_AGENT,
            actions=["read", "write"],
            resources=["mem://user-alice/*"],
            **(token_overrides or {}),
        )
        self.authority = capability.CapabilityAuthority()
        self.authority.issue(self.token)

        def checker(message, auth):
            if auth.get("cap_id") != self.token["cap_id"]:
                raise OsapError("CAPABILITY_UNKNOWN", "unknown cap_id")
            self.authority.check_binding(
                self.token, message, audience=(message.get("to") or {}).get("agent", "")
            )

        self.bus = Bus(auth_checker=checker)
        self.bus.handshake({"osap": "0.1"})
        self.memory = MemoryStore(
            embed=bag_of_words,
            consent=ConsentGate(verifier=lambda *args: True),
            clock=FIXED,
        )
        self.ledger = AuditLedger(trace_id="trace_memory_wire", clock=FIXED)
        self.sequence = 0

    def call(self, action, data):
        self.sequence += 1
        message = {
            "osap": "0.1",
            "id": f"msg_memory_{self.sequence}",
            "type": "request",
            "from": AGENT,
            "to": {"agent": MEMORY_AGENT},
            "task": {"id": TASK_ID, "root": TASK_ID, "mode": "supervisor"},
            "auth": {"cap_id": self.token["cap_id"], "token": "opaque-reference-token"},
            "deadline": "2026-11-30T12:05:00Z",
            "body": {"schema": "osap.memory/v1", "data": {"action": action, **data}},
            "ts": TS,
        }
        envelope.validate(message)
        self.bus.receive(message)  # §5.4 binding gate
        # The service side owns the stateful checks (§5).
        self.authority.check_validity(self.token, now=parse_timestamp(message["ts"]))
        if action == "remember":
            record = self.memory.remember(
                data["subject"], data["scope"], data["content"],
                agent=AGENT, consent_receipt_id=data.get("consent_receipt_id"),
            )
            target = record["id"]
        else:
            found = self.memory.recall(data["subject"], data["query"])
            target = f"mem://{data['subject']}"
            record = found
        # capability-surface §0: capability.exercised + the local key in
        # target; detail in extensions, never the query text.
        self.ledger.append({
            "actor": AGENT,
            "action": "capability.exercised",
            "target": target,
            "decision": "allow",
            "extensions": {"capability": "cap://os/memory", "operation": action},
        })
        return record

    def test_remember_and_recall_ride_the_bus(self):
        self.build()
        record = self.call("remember", {
            "subject": SUBJECT, "scope": "preference", "content": "prefers morning meetings",
            "consent_receipt_id": "cr_mem_1",
        })
        self.assertTrue(record["id"].startswith(f"mem://{SUBJECT}/preference/"))
        found = self.call("recall", {"subject": SUBJECT, "query": "morning meetings"})
        self.assertEqual([item["content"] for item in found], ["prefers morning meetings"])
        self.assertEqual(self.bus.side_effects, 2)
        events = self.ledger.events
        self.assertEqual([e["action"] for e in events], ["capability.exercised"] * 2)
        self.assertEqual(events[0]["target"], record["id"])
        self.assertEqual(events[1]["target"], f"mem://{SUBJECT}")
        self.assertTrue(self.ledger.verify())

    def test_the_bus_gate_is_stateless_and_the_service_owns_validity(self):
        self.build(token_overrides={"exp": 1796040000})  # expires at TS
        with self.assertRaises(OsapError) as caught:
            self.call("remember", {
                "subject": SUBJECT, "scope": "preference", "content": "too late",
                "consent_receipt_id": "cr_mem_1",
            })
        self.assertEqual(caught.exception.code, "CAPABILITY_REVOKED")
        self.assertEqual(self.bus.side_effects, 1)  # the Bus routed it (binding was fine)
        self.assertEqual(self.memory.export(SUBJECT), [])  # the service refused before the write


RESTARTED = "agent://system/calendar#2"


class ReissueTests(unittest.TestCase):
    """Option B: the pre-authorization survives a restart; the token does not.

    A fresh instance means a fresh audience, so the CA re-issues the
    token from the same receipt and caps, and the registry swaps the
    reference. The old cap is revoked; the new token hangs off the old
    parent, so the cascade never reaches it.
    """

    def build(self, *, verify_receipt=None):
        self.token = token()
        self.authority = capability.CapabilityAuthority(clock=FIXED)
        self.authority.issue(self.token)
        self.registry = TriggerRegistry(consent_verifier=lambda *args: True, clock=FIXED)
        self.record = self.registry.create(
            definition(), token_id=self.token["cap_id"], consent_receipt_id="cr_1"
        )
        self.sign = lambda child: {
            "alg": "EdDSA", "kid": "user-key-1", "sig": f"reissued:{child['cap_id']}"
        }
        self.verify_receipt = verify_receipt
        return self.registry, self.authority

    def reissue(self):
        return reissue_for_restart(
            self.registry,
            self.authority,
            audience=RESTARTED,
            sign=self.sign,
            verify_receipt=self.verify_receipt,
            now=FIXED(),
            cap_id_factory=lambda: "cap_trigger_0002",
        )

    def test_the_trigger_now_fires_with_the_reissued_token(self):
        self.build()
        reissued = self.reissue()
        self.assertEqual(len(reissued), 1)
        self.assertEqual(reissued[0]["old_cap_id"], self.token["cap_id"])
        self.assertEqual(reissued[0]["new_cap_id"], "cap_trigger_0002")

        # The old cap is revoked; the new one verifies and binds.
        with self.assertRaises(OsapError) as caught:
            self.authority.check_validity(self.token, now=FIXED())
        self.assertEqual(caught.exception.code, "CAPABILITY_REVOKED")
        new = self.authority.issued["cap_trigger_0002"]
        self.authority.check_validity(new, now=FIXED())
        self.authority.check_binding(
            new, {"from": AGENT, "task": {"id": TASK_ID}}, audience=RESTARTED
        )

        calls = []
        result = self.registry.handle_event(
            EVENT, execute=lambda token_id, action, attempt: calls.append(token_id)
        )
        self.assertEqual(result["fired"][0]["status"], "fired")
        self.assertEqual(calls, ["cap_trigger_0002"])

        ledger = self.registry._ledger_for(self.record["trigger_id"])
        self.assertTrue(verify_chain({"trace_id": self.record["trigger_id"], "events": ledger.events}))
        actions = [event["action"] for event in ledger.events]
        self.assertEqual(actions, ["capability.exercised", "trigger.fired"])
        swap = ledger.events[0]
        self.assertEqual(swap["extensions"]["reissued_from"], self.token["cap_id"])
        self.assertEqual(swap["extensions"]["reissued_to"], "cap_trigger_0002")
        self.assertEqual(swap["extensions"]["operation"], "reissue")

    def test_reissue_never_extends_the_authorization_window(self):
        self.build()
        old_exp = self.token["exp"]
        self.reissue()
        self.assertEqual(self.authority.issued["cap_trigger_0002"]["exp"], old_exp)

    def test_an_already_bound_audience_is_left_alone(self):
        self.build()
        self.token["audience"] = RESTARTED  # hypothetical: same instance
        self.authority = capability.CapabilityAuthority(clock=FIXED)
        self.authority.issue(self.token)
        self.registry.rebind(self.record["trigger_id"], self.token["cap_id"])
        self.assertEqual(self.reissue(), [])
        self.assertFalse(self.authority.is_revoked(self.token))

    def test_a_lapsed_receipt_retires_the_trigger(self):
        self.build(verify_receipt=lambda receipt_id, record: False)
        self.assertEqual(self.reissue(), [])
        self.assertEqual(self.registry.view(SUBJECT)[0]["status"], "exhausted")
        ledger = self.registry._ledger_for(self.record["trigger_id"])
        self.assertEqual(ledger.events[-1]["reason"], "consent_lapsed")

    def test_rebind_is_idempotent(self):
        self.build()
        first = self.registry.rebind(self.record["trigger_id"], "cap_new")
        second = self.registry.rebind(self.record["trigger_id"], "cap_new")
        self.assertEqual(first["token_id"], "cap_new")
        self.assertEqual(second["token_id"], "cap_new")
        ledger = self.registry._ledger_for(self.record["trigger_id"])
        self.assertEqual(len(ledger.events), 1)  # one swap, one audit entry


ARTIFACTS_AGENT = "agent://system/artifacts#1"


class ArtifactWireTests(unittest.TestCase):
    """cap://os/artifacts on the wire — content-addressed and partitioned.

    The Bus gate checks the binding; the store owns quota and subject
    partitioning. Two failure classes make the split concrete: a bad
    binding never reaches the store, while a genuine quota refusal
    happens after the Bus has routed the request.
    """

    def build(self, *, quota_bytes=None):
        self.token = token(
            cap_id="cap_artifacts_0001",
            audience=ARTIFACTS_AGENT,
            actions=["read", "write"],
            resources=["obj://sha256:*"],
        )
        self.authority = capability.CapabilityAuthority(clock=FIXED)
        self.authority.issue(self.token)

        def checker(message, auth):
            if auth.get("cap_id") != self.token["cap_id"]:
                raise OsapError("CAPABILITY_UNKNOWN", "unknown cap_id")
            self.authority.check_binding(
                self.token, message, audience=(message.get("to") or {}).get("agent", "")
            )

        self.bus = Bus(auth_checker=checker)
        self.bus.handshake({"osap": "0.1"})
        self.store = ArtifactStore(clock=FIXED, quota_bytes=quota_bytes)
        self.ledger = AuditLedger(trace_id="trace_artifacts_wire", clock=FIXED)
        self.sequence = 0

    def call(self, action, data):
        self.sequence += 1
        message = {
            "osap": "0.1",
            "id": f"msg_artifacts_{self.sequence}",
            "type": "request",
            "from": AGENT,
            "to": {"agent": ARTIFACTS_AGENT},
            "task": {"id": TASK_ID, "root": TASK_ID, "mode": "supervisor"},
            "auth": {"cap_id": self.token["cap_id"], "token": "opaque-reference-token"},
            "deadline": "2026-11-30T12:05:00Z",
            "body": {"schema": "osap.artifacts/v1", "data": {"action": action, **data}},
            "ts": TS,
        }
        envelope.validate(message)
        self.bus.receive(message)  # §5.4 binding gate
        self.authority.check_validity(self.token, now=parse_timestamp(TS))

        if action == "put":
            result = self.store.put(
                data["subject"], data["name"], data["content"].encode("utf-8")
            )
            target = result["uri"]
        else:
            result = self.store.get(data["subject"], data["uri"])
            target = data["uri"]

        self.ledger.append({
            "actor": AGENT,
            "action": "capability.exercised",
            "target": target,
            "decision": "allow",
            "extensions": {"capability": "cap://os/artifacts", "operation": action},
        })
        return result

    def test_put_and_get_ride_the_bus(self):
        self.build()
        record = self.call("put", {
            "subject": SUBJECT, "name": "report.txt", "content": "quarterly report",
        })
        self.assertTrue(record["uri"].startswith("obj://sha256:"))
        content = self.call("get", {"subject": SUBJECT, "uri": record["uri"]})
        self.assertEqual(content, b"quarterly report")
        self.assertEqual(self.bus.side_effects, 2)
        events = self.ledger.events
        self.assertEqual([event["target"] for event in events], [record["uri"], record["uri"]])
        self.assertTrue(self.ledger.verify())

    def test_a_quota_refusal_is_the_stores_not_the_buss(self):
        self.build(quota_bytes=4)
        with self.assertRaises(OsapError) as caught:
            self.call("put", {
                "subject": SUBJECT, "name": "big.txt", "content": "too large",
            })
        self.assertEqual(caught.exception.code, "RATE_LIMIT")
        self.assertEqual(self.bus.side_effects, 1)  # routed: binding and validity were fine
        self.assertEqual(self.ledger.events, [])    # no successful exercise to audit


class ProfileWireTests(unittest.TestCase):
    """cap://os/memory/profile|observe — the L3 surface, self-report only.

    `observe` is a write by an agent about ITSELF: the service compares
    the reported agent with the envelope sender, so one app cannot
    poison another's profile through the wire. `profile` is the
    scheduler's read, subject-partitioned like L2.
    """

    def build(self):
        self.memory_agent = MEMORY_AGENT
        self.app_token = token(
            cap_id="cap_observe_0001",
            subject=CALENDAR,
            audience=self.memory_agent,
            actions=["write"],
            resources=[f"mem://{SUBJECT}/capability/*"],
        )
        self.scheduler_token = token(
            cap_id="cap_profile_0001",
            audience=self.memory_agent,
            actions=["read"],
            resources=[f"mem://{SUBJECT}/scheduling/*"],
        )
        self.tokens = {
            self.app_token["cap_id"]: self.app_token,
            self.scheduler_token["cap_id"]: self.scheduler_token,
        }
        self.authority = capability.CapabilityAuthority(clock=FIXED)
        for item in self.tokens.values():
            self.authority.issue(item)

        def checker(message, auth):
            item = self.tokens.get(auth.get("cap_id"))
            if item is None:
                raise OsapError("CAPABILITY_UNKNOWN", "unknown cap_id")
            self.authority.check_binding(
                item, message, audience=(message.get("to") or {}).get("agent", "")
            )

        self.bus = Bus(auth_checker=checker)
        self.bus.handshake({"osap": "0.1"})
        self.profiles = CapabilityMemory(clock=FIXED)
        self.ledger = AuditLedger(trace_id="trace_profiles_wire", clock=FIXED)
        self.sequence = 0

    def call(self, item, action, data):
        self.sequence += 1
        sender = item["subject"]
        message = {
            "osap": "0.1",
            "id": f"msg_profile_{self.sequence}",
            "type": "request",
            "from": sender,
            "to": {"agent": self.memory_agent},
            "task": {"id": TASK_ID, "root": TASK_ID, "mode": "supervisor"},
            "auth": {"cap_id": item["cap_id"], "token": "opaque-reference-token"},
            "deadline": "2026-11-30T12:05:00Z",
            "body": {"schema": "osap.memory/v1", "data": {"action": action, **data}},
            "ts": TS,
        }
        envelope.validate(message)
        self.bus.receive(message)
        self.authority.check_validity(item, now=parse_timestamp(TS))

        if action == "observe":
            if data["agent"] != sender:
                # Self-report only: the envelope sender IS the subject.
                raise OsapError(
                    "POLICY_DENIED", "an app may only observe its own runtime results"
                )
            self.profiles.observe(
                data["subject"], data["agent"],
                success=data["success"], latency_ms=data["latency_ms"],
            )
            result = {"observed": True}
            target = f"mem://{data['subject']}/capability/{data['agent']}"
        else:
            result = self.profiles.profile(data["subject"], data["agent"])
            target = f"mem://{data['subject']}/capability/{data['agent']}"

        self.ledger.append({
            "actor": sender,
            "action": "capability.exercised",
            "target": target,
            "decision": "allow",
            "extensions": {"capability": "cap://os/memory", "operation": action},
        })
        return result

    def test_a_self_report_becomes_a_readable_profile(self):
        self.build()
        self.call(self.app_token, "observe", {
            "subject": SUBJECT, "agent": CALENDAR, "success": True, "latency_ms": 100,
        })
        self.call(self.app_token, "observe", {
            "subject": SUBJECT, "agent": CALENDAR, "success": False, "latency_ms": 300,
        })
        profile = self.call(self.scheduler_token, "profile", {
            "subject": SUBJECT, "agent": CALENDAR,
        })
        self.assertEqual(profile["count"], 2)
        self.assertEqual(profile["success_rate"], 0.5)
        self.assertEqual(self.bus.side_effects, 3)
        self.assertEqual(len(self.ledger.events), 3)
        self.assertTrue(self.ledger.verify())

    def test_an_app_cannot_observe_another_agent(self):
        self.build()
        with self.assertRaises(OsapError) as caught:
            self.call(self.app_token, "observe", {
                "subject": SUBJECT, "agent": AGENT, "success": True, "latency_ms": 10,
            })
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertEqual(self.bus.side_effects, 1)  # routed: authority was fine
        self.assertIsNone(self.profiles.profile(SUBJECT, AGENT))  # nothing poisoned
        self.assertEqual(self.ledger.events, [])
