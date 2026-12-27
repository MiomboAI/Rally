"""Pool, currency and resource admission."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.test_desk_dispatch import PROFILE, ROUTE, TOOL
from tools.dispatcher import record, routes, sync
from tools.dispatcher.placement import availability, policy_rejections, rank
from tools.dispatcher.store import Store


def job(**changes):
    return dict(PROFILE, **changes)


class UnavailabilityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"
        self.node = dict(ROUTE, pools={PROFILE["harness"]: "pool-a", "other": "pool-b"})
        self.config = dict(pool_cache=str(self.cache), lane_record=["record"],
                           desk_name="coordinator", nodes={"host-a": self.node}, jobs={})
        self.adapter = routes.Routes(self.config)
        self.now = time.time()

    def sample(self, pools):
        self.cache.write_text(json.dumps(dict(observed_at=self.now, pools=pools)))
        reply = dict(worker="host-a", os="Linux", at=self.now, load=0,
                     available_mib=8000, sessions=[], capabilities={"codex": True}, sync={})
        with patch.object(routes.Routes, "request", return_value=reply):
            return self.adapter.sample("host-a")

    def test_absent_pool_is_unavailable_not_an_error(self):
        sample = self.sample({})
        self.assertNotIn("error", sample)
        self.assertEqual({entry["id"] for entry in sample["unavailable_pools"]},
                         {"pool-a", "pool-b"})
        reasons = policy_rejections(job(), "host-a", self.node, sample, self.now)
        pool_reasons = [r for r in reasons if r.startswith("pool")]
        self.assertEqual(len(pool_reasons), 1)
        self.assertTrue(availability(pool_reasons[0]))

    def test_suspect_evidence_still_errors(self):
        row = dict(status="ok", auth_verified=True, model_verified=True, slots=1,
                   harness=PROFILE["harness"], model="example", account="example",
                   windows=[dict(status="ok", pct_remaining=50, resets_at=self.now + 300)])
        sample = self.sample({"pool-a": row, "pool-b": dict(row)})
        self.assertIn("suspect", sample.get("error", ""))

    def test_probe_runtime_failure_degrades_per_node(self):
        with patch.object(routes.Routes, "request", side_effect=RuntimeError("helper failed")):
            sample = self.adapter.sample("host-a")
        self.assertEqual(sample, {"error": "worker probe failed: RuntimeError", "unreachable": True})

    def test_reconcile_runtime_failure_is_unknown_not_fatal(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(Path(root) / "state")
            self.addCleanup(store.db.close)
            node = dict(self.node, sync={"harness-a": {"skills": {}, "mcp": {}}})
            adapter = routes.Routes(dict(self.config, nodes={"host-a": node}))
            sample = dict(worker="host-a", os="Linux", at=time.time(),
                          sync={"harness-a": {"declaration": "x", "at": time.time(),
                                              "issues": [], "missing": ["skills"]}})
            with patch.object(sync, "reconcile_node", side_effect=RuntimeError("helper failed")):
                reports = sync.reconcile(store, adapter, {"host-a": sample})
            self.assertEqual(reports["host-a"], {"state": "unknown", "error": "RuntimeError"})


class NoDowngradeTests(unittest.TestCase):
    """Ordered model is exact: most recent or not at all, never a downgrade."""

    def setUp(self):
        self.node = dict(ROUTE, pool="pool-a")
        self.now = 100

    def sample(self, model, **changes):
        sample = dict(os="Linux", sessions=[], load=0, available_mib=8000, at=self.now,
                      capabilities={"codex": True}, sync={},
                      pool=dict(id="pool-a", verified=True, free=4, at=self.now,
                                harness=PROFILE["harness"], model=model, until=200),
                      pools={"pool-a": dict(id="pool-a", verified=True, free=4, at=self.now,
                                            harness=PROFILE["harness"], model=model, until=200)})
        sample.update(harness_latest={"codex": "2.0.0"}, harness_versions={"codex": "2.0.0"})
        return dict(sample, **changes)

    def test_weaker_pool_model_is_ineligible_not_a_downgrade(self):
        for ordered, attested in (("model-new", "model-old"),
                                  ("model-newer", "model-older")):
            reasons = policy_rejections(job(model=ordered), "host-a", self.node,
                                        self.sample(attested), self.now)
            pool_reasons = [r for r in reasons if r.startswith("pool")]
            self.assertEqual(len(pool_reasons), 1, reasons)
            self.assertIn("pool cannot serve ordered model " + ordered, pool_reasons[0])
            self.assertIn("attests " + attested, pool_reasons[0])
            self.assertTrue(availability(pool_reasons[0]))
            ranked, rejected = rank(job(model=ordered), {"host-a": self.node},
                                    {"host-a": self.sample(attested)}, [], [], self.now)
            self.assertEqual(ranked, [])
            self.assertTrue(any("no downgrade" in r for r in rejected["host-a"]))

    def test_exact_model_places_and_weaker_node_is_skipped(self):
        nodes = {"host-a": self.node, "host-b": dict(ROUTE, pool="pool-b")}
        samples = {"host-a": self.sample("model-old"),
                   "host-b": dict(self.sample("model-new"),
                                  pool=dict(id="pool-b", verified=True, free=4, at=self.now,
                                            harness=PROFILE["harness"],
                                            model="model-new", until=200),
                                  pools={"pool-b": dict(id="pool-b", verified=True, free=4,
                                                        at=self.now, harness=PROFILE["harness"],
                                                        model="model-new", until=200)})}
        ranked, rejected = rank(job(model="model-new", targets={"host-a": "/w", "host-b": "/w"}),
                                nodes, samples, [], [], self.now)
        self.assertEqual(ranked, ["host-b"], rejected)

    def test_stale_or_unknown_harness_is_ineligible(self):
        node = dict(self.node, harness_versions={PROFILE["harness"]: "2.0.0"})
        stale = policy_rejections(job(), "host-a", node,
                                  self.sample("example",
                                              harness_versions={PROFILE["harness"]: "tool 1.9.9"}),
                                  self.now)
        self.assertTrue(any(r.startswith("harness stale") and availability(r) for r in stale), stale)
        unknown = policy_rejections(job(), "host-a", node, self.sample("example", harness_versions={}), self.now)
        self.assertTrue(any(r.startswith("harness version unknown") for r in unknown), unknown)
        current = policy_rejections(job(), "host-a", node,
                                    self.sample("example",
                                                harness_versions={PROFILE["harness"]: "tool 2.0.0"}),
                                    self.now)
        self.assertFalse([r for r in current if r.startswith("harness")], current)


class PlacementMemoryTests(unittest.TestCase):
    def test_measured_availability_is_not_double_counted(self):
        node = dict(ROUTE, pool="pool-a")
        sample = dict(os="Linux", sessions=[], load=0, available_mib=1200, at=100,
                      harness_latest={"codex": "2.0.0"}, harness_versions={"codex": "2.0.0"},
                      capabilities={"codex": True}, sync={},
                      pool=dict(id="pool-a", verified=True, free=4, at=100,
                                harness=PROFILE["harness"], model="example", until=200))
        active = [dict(machine="host-a", session="busy", mib=4096, pool="pool-a",
                       workspace="/elsewhere")]
        ranked, rejected = rank(job(mib=1024), {"host-a": node}, {"host-a": sample},
                                active, [], 100)
        self.assertEqual(ranked, ["host-a"], rejected)
        sample["available_mib"] = 1000
        ranked, rejected = rank(job(mib=1024), {"host-a": node}, {"host-a": sample},
                                active, [], 100)
        self.assertEqual(ranked, [])
        self.assertIn("insufficient memory (1000 MiB available, 1024 MiB requested, "
                      "64 MiB reserved for the system)", rejected["host-a"])


class SidecarTests(unittest.TestCase):
    def test_sidecar_carries_model_pool_effort_without_guessed_checkpoint(self):
        config = dict(lane_record=["record"], nodes={"host-a": ROUTE})
        attempt = dict(machine="host-a", generation=1, session="sample", pool="pool-a")
        command = record.sidecar(config, job(effort="medium"), attempt, ["run"])
        pairs = dict(zip(command, command[1:]))
        self.assertEqual(pairs["--model"], "example")
        self.assertEqual(pairs["--pool"], "pool-a")
        self.assertEqual(pairs["--effort"], "medium")
        self.assertNotIn("--checkpoint", command)
        command = record.sidecar(config, job(), dict(attempt, pool=""), ["run"])
        self.assertNotIn("--pool", command)
        self.assertNotIn("--effort", command)


if __name__ == "__main__":
    unittest.main()
