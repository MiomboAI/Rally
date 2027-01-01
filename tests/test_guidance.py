"""The same worker observation has one safe meaning on each public read path."""
import json
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tools.dispatcher import (cli_views, dashboard, dashboard_demo, dashboard_dispatch, queue_reasons,
                              resources, waiting, workspace)


class Guidance(unittest.TestCase):
    setUp = test_queue_management.QueueManagement.setUp
    send = test_queue_management.QueueManagement.send
    query = test_queue_management.QueueManagement.query
    sample_at = test_queue_management.QueueManagement.sample_at
    store = test_queue_management.QueueManagement.store

    def test_one_decision_from_preview_through_status_on_mixed_versions(self):
        self.repository.side_effect = ValueError(workspace.LINK_ONLY)
        preview = self.send(dict(self.body, action="preflight"))
        worker = preview["workers"]["node-a"]
        guidance = worker["guidance"]
        self.assertEqual(guidance, dict(version=1, state="needs_action", actor="sender",
                         action="check_project", reason="project_link",
                         next="Check the current project and repository on the sending device."))
        self.assertEqual(dashboard_dispatch._worker(worker, False)["guidance"], guidance)
        self.assertIn(guidance["next"], cli_views.render("preflight", preview))
        self.assertFalse(list(self.home.iterdir()))
        self.assertFalse(self.store("node-a").queue())
        receipt = self.send(self.body)
        key = receipt["id"]
        stored = self.store("node-a").get(key)
        self.assertEqual(stored["generation"], 0)
        self.assertEqual(stored["why"]["reason_codes"], ["project_link"])
        self.assertNotIn("retry_at", receipt)
        self.assertTrue(self.store("node-a").park(key, workspace.LINK_ONLY, checkout=True, revision=0))
        stored = self.store("node-a").get(key)
        self.assertEqual(stored["why"]["blocked_since"], receipt["blocked_since"])
        task = self.query("status", task=key)["task"]
        public = dashboard.public_task(task)
        old = {k: v for k, v in task.items() if k not in ("guidance", "reason_codes")}
        for row in (receipt, task, self.query("list")["tasks"][0], public, dashboard.public_task(old)):
            self.assertEqual(row["guidance"], guidance)
        for field in ("blocked_since", "checked_at", "retry_at"):
            self.assertEqual(public[field], stored["why"][field])
        for text in (cli_views.render("status", dict(task=old)), cli_views.render("list", dict(tasks=[old])),
                     cli_views.progress(dict(task=old))):
            self.assertIn(guidance["next"], text)
        with patch.object(waiting.mesh, "Mesh", return_value=self.network), patch.object(
                waiting, "_poll", return_value=dict(destination="node-a", task=old)):
            code, result = waiting.wait({}, key, timeout=.1, interval=1, peer_wait=1)
        self.assertEqual(code, 124)
        self.assertEqual(result["last_known"]["guidance"], guidance)
        self.assertNotIn("guidance", old)
        self.assertEqual(stored, self.store("node-a").get(key))

    def test_unknown_is_not_success_or_a_spending_decision(self):
        for reason, state, actor in (
                ("project_ambiguous", "needs_action", "sender"), ("model", "needs_action", "worker_owner"),
                ("provider_unavailable", "needs_action", "worker_owner"), ("provider_unknown", "checking", "rally"),
                ("probe", "checking", "rally"), ("offline", "checking", "rally"), ("load", "waiting", "rally"),
                ("memory", "waiting", "rally"), ("provider_limit", "waiting", "rally"),
                ("session_limit", "waiting", "rally"), ("preparation", "waiting", "rally")):
            with self.subTest(reason=reason):
                hint = queue_reasons.guidance(dict(state="queued", reason_codes=[reason]))
                self.assertEqual((hint["state"], hint["actor"], hint["reason"]), (state, actor, reason))
        for raw in (["private", ["private"]], "private", [None], ["load"] * 65):
            task = dict(state="queued", reason_codes=raw, guidance=dict(next="private", state="ready"))
            public = dashboard.public_task(task)
            self.assertEqual(public["guidance"]["state"], "checking")
            self.assertNotIn("private", json.dumps(public))
        for state, guidance in (("cancelled", "cancelled"), ("succeeded", "complete"), ("failed", "failed"),
                                ("held", "needs_action"), ("running", "running")):
            row = dict(state=state, reason_codes=["project_link"], guidance=dict(next="private"))
            self.assertEqual(dashboard.public_task(row)["guidance"]["state"], guidance)
        for phase in ("starting", "verification pending"):
            row = dict(state="running", phase=phase)
            self.assertEqual(queue_reasons.guidance(row)["action"], "verify_run")

    def test_expiry_and_multiple_independent_reasons(self):
        row = dict(state="queued", reason_codes=["provider_limit", "memory"], provider_wait=dict(
            cause="weekly_quota", observed_at=90, valid_until=110, reset_at=120))
        self.assertEqual(queue_reasons.guidance(row, now=100)["state"], "waiting")
        for at in (110, 120, 130):
            self.assertEqual(queue_reasons.guidance(row, now=at)["state"], "checking")
        row.update(provider_wait=dict(cause="missing"), reason_codes=["provider_unknown"])
        self.assertEqual(queue_reasons.guidance(row)["actor"], "worker_owner")
        row.update(reason_codes=["memory", "probe", "project_link"])
        self.assertEqual(queue_reasons.guidance(row)["reason"], "project_link")
        row.update(reason_codes=["load", "probe"])
        self.assertEqual(queue_reasons.guidance(row)["state"], "checking")

    def test_idle_can_be_load_blocked_even_with_fresh_slots_and_ram(self):
        self.sample_at("node-a").update(load=6)
        load = self.query("load")
        row = load["machines"]["node-a"]
        self.assertEqual(row["state"], "idle")
        self.assertEqual(row["host_gate"], dict(state="blocked", reason_codes=["load"]))
        self.assertEqual(dashboard.public_machine(row)["host_gate"], row["host_gate"])
        self.assertIn("blocked (load)", cli_views.render("load", load))
        fresh = dict(row, load=0, probe_until=time.time()+60)
        self.assertEqual(resources.host_gate(fresh)["state"], "open")
        self.assertEqual(resources.host_gate(dict(fresh, load=row["max_load"], occupied=row["slots"], spare_mib=63)),
                         dict(state="blocked", reason_codes=["load", "session_limit", "memory"]))
        for change in (dict(probe_until=0), dict(available_mib=None), dict(load=True), dict(slots=False),
                       dict(load=float("inf")), dict(unreachable=True), dict(stale_at=1), dict(occupied=-1)):
            self.assertEqual(resources.host_gate(dict(fresh, **change))["state"], "checking")
        self.assertEqual(resources.host_gate(dict(role="initiator-only"))["state"], "initiator-only")

    @unittest.skipUnless(shutil.which("node"), "JavaScript runtime unavailable")
    def test_dashboard_filters_and_timeline(self):
        rows = dashboard_demo.sample(True)
        task = dict(state="queued", id="a" * 32, target="worker", project="sample", created=10,
                    blocked_since=20, checked_at=30, retry_at=45, blocker=workspace.LINK_ONLY)
        rows["tasks"].append(dashboard.public_task(task))
        script = Path(__file__).with_name("dashboard_guidance.cjs")
        subprocess.run(["node", script], input=json.dumps(rows), text=True, check=True, timeout=15)
