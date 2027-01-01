"""A shadow signal can never lift the live load gate."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from tests.conformance_fixture import deployment
from tools.dispatcher import cli_views, peer, pressure
from tools.dispatcher.store import Store


class PressureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config, samples = deployment(self.root)
        self.node = config["nodes"]["node-a"]
        self.job = dict(config["jobs"]["sample"], target="node-a")
        self.sample = samples["node-a"]
        self.now = self.sample["at"]
        self.path = self.root / "worker.db"
        self.store = Store(self.path, clock=lambda: self.now)
        self.addCleanup(self.store.db.close)
        self.window = pressure.Window()

    def observe(self, load, seconds=15):
        self.now += seconds
        self.sample.update(load=load, at=self.now)
        value = self.window.observe("node-a", self.node, self.sample, self.now)
        self.sample["pressure_shadow"] = value
        return value

    def reserve(self, task):
        return self.store.reserve(task, {"node-a": self.node}, {"node-a": self.sample})

    def test_stall_memory_and_earlier_possible_grant(self):
        task = self.store.submit(self.job)
        self.observe(2, 0)
        self.observe(3)
        self.assertEqual(self.observe(4), dict(current="hold", sustained="clear", samples=3))
        self.assertIsNone(self.reserve(task))
        self.assertFalse(self.store.active())
        self.assertEqual(self.store.get(task)["why"]["shadow_at"], self.now)
        self.sample.update(cpu_pressure_pct=15, memory_pressure_pct=30)
        self.observe(1, 10)
        attempt = self.reserve(task)
        self.store.finish(attempt, failure="oom", evidence=dict(peak_bytes=2**28, memory_events=dict(oom_kill=1)))
        report = pressure.snapshot(SimpleNamespace(db=self.path))
        self.assertEqual(len(report), 1)
        data = pressure._public(report[0])
        for field, mean in dict(cpu=15, memory=30, delay=40, earlier=10).items():
            self.assertEqual(data[field], dict(mean=mean, n=1))
        self.assertEqual((data["peak_mib"], data["oom"], data["oom_observed"]), (256, 1, 1))
        self.assertNotIn("private", json.dumps(report))
        self.assertIn("1/1", pressure.render(dict(machines={"node-a": dict(workloads=report)})))

    def test_no_credit_with_another_blocker_or_reused_sample(self):
        self.observe(1, 0)
        self.observe(1, 0)
        self.assertEqual(self.observe(5)["sustained"], "unknown")
        self.assertEqual(self.observe(6)["sustained"], "clear")
        self.sample.update(available_mib=0)
        task = self.store.submit(self.job)
        self.assertIsNone(self.reserve(task))
        self.assertNotIn("shadow_at", self.store.get(task)["why"])
        self.assertEqual(self.observe(5)["sustained"], "hold")
        self.assertEqual(self.observe(6, 130)["sustained"], "unknown")
        self.assertIsNone(self.observe(float("nan")))

    def test_human_view_keeps_shadow_distinct_from_current_load_gate(self):
        self.observe(1, 0)
        self.observe(1)
        shadow = self.observe(5)
        row = dict(state="idle", slots=4, occupied=0, load=5, max_load=4, pressure_shadow=shadow,
                   cpu_pressure_pct=32, memory_pressure_pct=10)
        text = cli_views.render("load", {"machines": {"node-a": row}})
        for label in ("LOAD/LIMIT", "5.00/4", "CURRENT", "PROPOSED", "hold", "clear", "32", "10"):
            self.assertIn(label, text)
        for stale in (dict(stale_at=self.now), dict(unreachable=True), dict(pressure_shadow=None)):
            text = cli_views.render("load", {"machines": {"node-a": row | stale}})
            self.assertNotIn("PROPOSED", text)

    def test_reachable_receiver_with_timed_out_probe_is_not_spare_capacity(self):
        sample = {"error": "worker probe timed out: unreachable or asleep, no evidence", "unreachable": True}
        reply = peer.snapshot(self.store, "node-a", dict(samples={"node-a": sample}), self.node)
        self.assertEqual(reply["state"], "unknown")
        self.assertEqual(reply["spare_mib"], 0)
        self.assertIn("receiver reachable", reply["blocker"])

    def test_history_distinguishes_no_measurement_from_zero(self):
        task = self.store.submit(self.job)
        attempt = self.reserve(task)
        self.store.finish(attempt, evidence=dict(ended=self.now))
        report, = list(pressure.summarize(self.store.db))
        self.assertEqual(report["oom_observed"], 0)
        self.assertNotIn("peak_mib", report)
        self.assertNotIn("earlier", report)
        self.assertNotIn("memory", report)
        with self.assertRaises(ValueError):
            pressure._public(dict(report, oom=1))

    def test_invalid_counter_is_not_a_zero(self):
        for val in (False, -1, 0.5, 2**65, float("inf"), None):
            status = dict(ended=23, code=0, memory_events=dict(oom_kill=val), peak_bytes=val)
            self.assertEqual(pressure.exit_sample(status), dict(ended=23, code=0))
            self.assertIsNone(pressure.exit_sample(dict(status, ended=0)))
            self.assertIsNone(pressure.exit_sample(dict(status, code=True)))
