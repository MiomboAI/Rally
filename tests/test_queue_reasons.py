"""Stable preview and task diagnostics, including older workers and interrupted reads."""
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tools.dispatcher import cli_views, orders, preflight, queue_reasons


class QueueReasons(unittest.TestCase):
    setUp = test_queue_management.QueueManagement.setUp
    send = test_queue_management.QueueManagement.send
    query = test_queue_management.QueueManagement.query
    sample_at = test_queue_management.QueueManagement.sample_at
    store = test_queue_management.QueueManagement.store

    def test_preview_reports_actual_selection_without_reserving(self):
        preview = dict(self.auto, action="preflight")
        result = self.send(preview)
        self.assertEqual((result["target"], result["selection"]), ("node-a", "name"))
        self.assertEqual(result["workers"]["node-a"]["availability"], "ready")
        self.assertEqual(result["workers"]["node-a"]["reason_codes"], [])
        self.sample_at("node-a").update(sessions=["one", "two"], available_mib=256, load=6)
        self.sample_at("node-b")["load"] = 5
        result = self.send(preview)
        self.assertEqual((result["target"], result["selection"]), ("node-c", "ready"))
        self.assertIn("next choice is waiting", cli_views.render("preflight", result))
        worker = result["workers"]["node-a"]
        self.assertEqual(worker["availability"], "busy")
        self.assertCountEqual(worker["reason_codes"], ["memory", "load", "session_limit"])
        pinned = self.send(dict(preview, target="node-a"))
        self.assertFalse(pinned["ready"])
        self.assertEqual((pinned["target"], pinned["selection"]), ("node-a", "pinned"))
        self.assertEqual(set(pinned["workers"]), {"node-a"})
        self.assertFalse(list(self.home.iterdir()))
        self.assertFalse(any(self.store(name).queue() for name in self.nodes))

    def test_unknown_and_incompatible_are_distinct(self):
        self.sample_at("node-a")["at"] = 0
        self.sample_at("node-b")["available_mib"] = None
        original = self.network.call

        def offline(name, message):
            if name == "node-c":
                raise OSError("private transport diagnostic")
            return original(name, message)

        with patch.object(self.network, "call", side_effect=offline):
            rows = self.send(dict(self.auto, action="preflight"))["workers"]
        for name, reason in (("node-a", "probe"), ("node-b", "probe"), ("node-c", "offline")):
            self.assertEqual(rows[name]["availability"], "unknown")
            self.assertEqual(rows[name]["reason_codes"], [reason])
        self.repository.side_effect = ValueError("multiple canonical clones, specify --repo")
        preview = self.send(dict(self.auto, action="preflight", mib=4096))
        self.assertIsNone(preview["selection"])
        self.assertIsNone(preview["target"])
        self.assertEqual(preview["workers"]["node-c"]["availability"], "incompatible")
        self.assertEqual(preview["workers"]["node-c"]["reason_codes"], ["project_ambiguous", "memory_limit"])

    def test_selection_explains_actual_first_difference(self):
        pool = dict(harness=self.harness, model="sample", free=1)
        row = dict(state="idle", pools=[pool], occupied=0, slots=4, queued=0, load=0, spare_mib=2048)
        unavailable = dict(pools=[dict(pool, free=0)])
        for winner, runner_up, selection in (
                ({}, dict(pools=[]), "only_match"),
                (dict(spare_mib=0), unavailable, "provider"),
                (unavailable, dict(unavailable, spare_mib=0), "capacity"),
                (dict(cpu_pct=1), dict(cpu_pct=90), "headroom"),
                ({}, dict(queued=1), "queue_depth"),
                ({}, dict(occupied=1), "sessions"),
                ({}, dict(load=2), "load")):
            with self.subTest(selection=selection):
                rows = {"node-b": dict(row, **winner), "node-a": dict(row, **runner_up)}
                result = preflight.assess(rows, self.auto)
                self.assertEqual((result["target"], result["selection"]), ("node-b", selection))

    def test_missing_provider_measurement_is_not_a_model_rejection(self):
        row = dict(state="idle", pools=[], occupied=0, slots=4, queued=0, load=0, spare_mib=2048,
                   blocker="provider meter file missing")
        result = preflight.assess({"node-a": row}, self.auto)["workers"]["node-a"]
        self.assertEqual(result["availability"], "unknown")
        self.assertEqual(result["reason_codes"], ["provider_unknown"])
        row.update(pools=[dict(harness=self.harness, model="sample-other", free=1)], blocker=None)
        result = preflight.assess({"node-a": row}, self.auto)["workers"]["node-a"]
        self.assertEqual(result["availability"], "incompatible")
        self.assertEqual(result["reason_codes"], ["model"])

    def test_receipt_and_live_status_distinguish_per_worker_limits(self):
        self.sample_at("node-a").update(sessions=["one", "two"], available_mib=256, load=6)
        receipt = self.send(self.body)
        task = receipt["id"]
        live = self.query("status", task=task)["task"]
        for row in (receipt, live, self.query("list")["tasks"][0]):
            self.assertEqual(row["state"], "queued")
            self.assertCountEqual(row["reason_codes"], ["session_limit", "memory", "load"])
            self.assertNotIn("retry_at", row)
        self.assertEqual(self.send(), receipt)
        self.assertEqual(self.query("cancel", task=task)["state"], "cancelled")
        self.assertNotIn("reason_codes", self.query("status", task=task)["task"])

    def test_status_for_preparation_backoff_carries_real_retry_time(self):
        task = self.send(self.body)["id"]
        store = self.store("node-a")
        nodes = {"node-a": self.config["node"]}
        samples = {"node-a": self.sample_at("node-a")}
        self.assertTrue(store.plan(task, orders.destinations(store.get(task)["job"], nodes, samples)))
        attempt = store.reserve(task, nodes, samples)
        self.assertTrue(store.finish(attempt, failure="preparation"))
        status = self.query("status", task=task)
        self.assertEqual(status["task"]["reason_codes"], ["preparation"])
        self.assertEqual(status["task"]["retry_at"], store.get(task)["due"])
        self.assertIn("Retry after", cli_views.render("status", status))

    def test_older_worker_status_is_normalized_without_touching_its_record(self):
        old = dict(id="b" * 32, state="queued", created=100, target="node-a", blocker="no eligible worker",
                   rejected={"node-a": ["pool unavailable: pool exhausted", "pool slots full (2/2 reserved)"],
                             "node-b": ["one-minute load 5 must be below 4"]})
        with patch.object(self.network, "gather", return_value={"node-a": dict(task=old, tasks=[old])}):
            self.assertEqual(self.query("status", task=old["id"])["task"]["reason_codes"], ["provider_limit"])
            self.assertEqual(self.query("list")["tasks"][0]["reason_codes"], ["provider_limit"])
        self.assertNotIn("reason_codes", old)

    def test_provider_and_worker_limits_stay_separate(self):
        pool = dict(harness=self.harness, model="sample", free=0)
        row = dict(state="busy", pools=[pool], occupied=0, slots=4, queued=0, load=0, spare_mib=2048)
        for text, code, state in (
                ("pool exhausted", "provider_limit", "busy"),
                ("session limit (4/4 worker slots occupied)", "session_limit", "busy"),
                ("dedicated local limit reached (1/1 reserved)", "session_limit", "busy"),
                (self.harness + " provider signed out in worker runtime", "provider_unavailable", "incompatible"),
                (self.harness + " active login or quota not verified, check rally collect", "provider_unknown", "unknown"),
                ("pool window expired", "provider_unknown", "unknown"),
                ("unknown private failure", "unknown", "unknown")):
            with self.subTest(code=code), patch.dict(pool, blocker=text):
                details = preflight.assess({"node-a": row}, self.auto)["workers"]["node-a"]
                self.assertEqual((details["reason_codes"], details["availability"]), ([code], state))
                self.assertEqual(queue_reasons.progress(dict(state="queued", blocker=text))["reason_codes"], [code])
        self.assertEqual(queue_reasons.progress(dict(state="held", blocker="worker outcome uncertain"))
                         ["reason_codes"], ["verification"])
