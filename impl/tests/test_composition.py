# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""M3 stack composition: scheduler + memory + artifacts + consent shell.

The roadmap's M3 loop — paging settles into memory, recall finds it
again, metering chains through the OSAP audit ledger, and erasure
destroys the data while the authorization trail survives:

    consent(shell) → step(scheduler) → artifact(store)
        → page-out settles as episode memory (L2)
        → resume → done → recall finds the settled context
        → user leaves: forget + erase, chain still verifies
"""

import unittest
from datetime import datetime, timezone

from osap import OsapError
from osap.audit import verify_chain
from osap.consent_flow import ConsentFlow
from osap.semantic import bag_of_words

from artifacts import ArtifactStore
from memory import ConsentGate, MemoryStore
from scheduler import InferenceScheduler, ModelRouter
from shell import ConsentShell, TaskDashboard

FIXED = lambda: datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SUBJECT = "user-alice"
AGENT = "agent://com.example.calendar/agent#9c"
BASE_MODEL = [{"id": "os-base", "tier": "base", "quality": 0.5}]

PAYLOAD = {
    "request_id": "creq_compose_0001",
    "task_id": "task_compose",
    "agent": "agent://com.example.orchestrator/main#1a2b",
    "audience": AGENT,
    "actions": ["propose"],
    "resources": ["calendar:primary"],
    "risk": "L2",
    "summary": "在日历中创建一个 tentative 事件",
    "intent_preview": {
        "what": "创建 1 个 tentative 事件", "data": ["日历空闲信息"],
        "cost": {"money": 0, "external_calls": 0}, "ttl": "PT10M", "irreversible": False,
    },
    "options": ["allow_once"],
}


class CompositionTests(unittest.TestCase):
    def build(self):
        scheduler = InferenceScheduler(
            clock=FIXED, router=ModelRouter(BASE_MODEL),
        )
        memory = MemoryStore(
            embed=bag_of_words, consent=ConsentGate(verifier=lambda *args: True), clock=FIXED,
        )
        artifacts = ArtifactStore(clock=FIXED)
        flow = ConsentFlow(user="user://local/alice", clock=FIXED)
        shell = ConsentShell(flow)
        dashboard = TaskDashboard(clock=FIXED)
        return scheduler, memory, artifacts, flow, shell, dashboard

    def test_the_paging_settles_into_memory_and_recall_finds_it(self):
        scheduler, memory, artifacts, flow, shell, dashboard = self.build()

        scheduler.register_task("task_compose", actor=AGENT,
                                trace_id="trace_compose", priority="interactive")
        dashboard.register("task_compose", subject=SUBJECT,
                           title="周末安排", agent="agent://com.example.orchestrator/main#1a2b")

        # 1. the L2 step goes through the consent surface first
        flow.request(dict(PAYLOAD))
        view = shell.render(PAYLOAD)
        self.assertIn("deny", view["options"])
        receipt = shell.decide(view, {"option": "allow_once"})  # the human allowed
        self.assertEqual(receipt["osap_receipt"], "0.1")

        # 2. the scheduler runs the consented step and meters through the host chain
        scheduler.submit("task_compose", "propose-meeting",
                         executor=lambda model, step: (40, 20, 15), estimate_tokens=60)
        result = scheduler.dispatch_next()
        self.assertEqual(result["model"], "os-base")
        self.assertEqual(result["reason"], "ladder:base")

        # 3. the step's output lands in the artifact store as an obj:// handle
        output = b"meeting proposal: tue 3pm"
        record = artifacts.put(SUBJECT, "proposal", output)
        self.assertTrue(record["uri"].startswith("obj://sha256:"))
        dashboard.report("task_compose", state="running", progress=60)

        # 4. the context pages out — the scheduler parks the task, the paged
        #    context settles into L2 memory as an episode (consent-gated)
        handle = scheduler.suspend("task_compose")
        self.assertTrue(handle.startswith("snap_task_compose_"))
        settled = memory.remember(SUBJECT, "episode",
                                  "paged context: proposal draft tue 3pm",
                                  agent=AGENT, consent_receipt_id="cr_first_use")
        dashboard.report("task_compose", state="suspended", progress=60)

        # 5. resume and finish
        scheduler.resume("task_compose")
        scheduler.submit("task_compose", "finalize",
                         executor=lambda model, step: (22, 11, 9))
        scheduler.run()
        dashboard.report("task_compose", state="done", progress=100)
        self.assertEqual(dashboard.view(SUBJECT)[0]["state"], "done")

        # 6. recall finds the settled context again
        hits = memory.recall(SUBJECT, "proposal draft context")
        self.assertTrue(hits[0]["content"].startswith("paged context"))

        # 7. the budget agrees with the audit chain — and the chain verifies
        self.assertEqual(scheduler.budget.task_used("task_compose"), 93)  # 60+33
        scheduler.budget.rebuild("trace_compose")
        self.assertEqual(scheduler.budget.task_used("task_compose"), 93)
        ledger = scheduler.budget._ledgers["trace_compose"]
        self.assertTrue(verify_chain({"trace_id": "trace_compose", "events": ledger.events}))
        metered = [e for e in ledger.events if e["action"] == "inference.metered"]
        self.assertEqual(len(metered), 2)  # both steps metered, counts only

        return memory, artifacts, scheduler, dashboard

    def test_erasure_destroys_the_data_but_not_the_trail(self):
        memory, artifacts, scheduler, dashboard = self.test_the_paging_settles_into_memory_and_recall_finds_it()

        # the user leaves: forget the memory, erase the artifacts
        settled_id = memory.recall(SUBJECT, "proposal draft context")[0]["id"]
        self.assertTrue(memory.forget(settled_id, subject=SUBJECT))
        self.assertEqual(memory.recall(SUBJECT, "proposal draft context"), [])
        self.assertGreater(artifacts.erase(SUBJECT), 0)
        self.assertEqual(artifacts.export(SUBJECT), {"records": [], "blobs": {}})

        # the authorization trail is records, not content — it survives
        ledger = scheduler.budget._ledgers["trace_compose"]
        self.assertTrue(verify_chain({"trace_id": "trace_compose", "events": ledger.events}))
        self.assertEqual(dashboard.view(SUBJECT)[0]["state"], "done")

    def test_disciplines_hold_when_the_stack_is_wired_together(self):
        scheduler, memory, artifacts, flow, shell, dashboard = self.build()
        scheduler.register_task("task_compose", actor=AGENT, trace_id="trace_compose")

        # consent still gates memory writes even with everything wired
        with self.assertRaises(OsapError) as caught:
            memory.remember(SUBJECT, "episode", "sneaky write without consent", agent=AGENT)
        self.assertEqual(caught.exception.code, "POLICY_CONSENT_REQUIRED")

        # the shell cannot skip the flow: an unrendered option is not a choice
        flow.request(dict(PAYLOAD))
        view = shell.render(PAYLOAD)
        with self.assertRaises(OsapError):
            shell.decide(view, {"option": "allow_forever"})

        # the artifact engine stays subject-partitioned under composition
        record = artifacts.put("user-bob", "theirs", b"bob data")
        with self.assertRaises(OsapError):
            artifacts.get(SUBJECT, record["uri"])


if __name__ == "__main__":
    unittest.main()
