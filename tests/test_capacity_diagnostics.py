"""Placement and public load use the same synthetic worker and provider evidence."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.conformance_fixture import deployment, write_meter
from tools.dispatcher import cli_views, client, dashboard, orders, peer, placement
from tools.dispatcher.store import Store


class CapacityDiagnostics(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root / "store")
        self.addCleanup(self.store.db.close)
        self.config, probes = deployment(self.root)
        self.probe = dict(probes["node-a"], cpus=8)
        self.job = self.config["jobs"]["sample"]
        self.node = self.config["nodes"]["node-a"]
        self.enterContext(patch.object(peer.platform, "node", return_value="node-a"))
        self.enterContext(patch.object(peer.platform, "system", return_value="Linux"))
        self.enterContext(patch.object(peer.LocalRoutes, "recorded", return_value=True))

    def sample(self, shares=None, *, remaining=75, **metrics):
        write_meter(self.config, slots=6, remaining=remaining)
        config = dict(self.config, node=self.node, shares={} if shares is None else {"pool-a": shares})
        routes = peer.LocalRoutes(config, self.root, "node-a")
        with patch.object(routes, "request", return_value=dict(self.probe, **metrics)):
            return routes.sample("node-a")

    def public(self, sample):
        return peer.snapshot(self.store, "node-a", dict(samples={"node-a": sample}), self.node)

    def rejected(self, sample):
        ranked, rejected = placement.rank(self.job, {"node-a": self.node}, {"node-a": sample},
                                          self.store.active(), [], self.store.clock())
        self.assertFalse(ranked)
        return rejected["node-a"]

    def test_largest_matching_default_wins_and_explicit_mib_is_exact(self):
        config = dict(default_mib=2048, memory_mib=dict(
            projects={"sample": 4096}, kinds={"build": 8192}, heavy=16384,
            capabilities={"compiler": 12288, "linker": 6144}))
        order = dict(task="test", kind="build", requires=["compiler", "linker"])
        job = orders.build(config, order, confined="sample")
        self.assertEqual(job["mib"], 12288)
        self.assertEqual(orders.build(config, dict(order, heavy=True), confined="sample")["mib"], 16384)
        self.assertEqual(orders.build(config, dict(order, heavy=True, mib=512), confined="sample")["mib"], 512)
        self.assertEqual(orders.build(config, dict(task="test"), confined="sample")["mib"], 4096)
        self.assertEqual(orders.build(config, dict(task="test", kind="build"), confined="sample")["mib"], 8192)
        self.assertEqual(orders.build(config, dict(task="compiler build"), confined="sample-b")["mib"], 2048)
        for bad in (False, 0, "4096", 2**21):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "memory_mib.projects"):
                orders.build(dict(memory_mib=dict(projects={"sample": bad})), order, confined="sample")

    def test_sender_floor_uses_only_matching_labels_and_is_independent_of_worker_policy(self):
        config = dict(memory_floor_mib=dict(projects={"sample": 2048}, kinds={"compile": 4096},
                                            capabilities={"compiler": 8192}, heavy=16384))
        self.assertEqual(orders.memory_floor_mib(config, dict(task="compile"), "sample"), 2048)
        for labels, expected in ((dict(task="compile"), 0), (dict(kind="compile"), 4096),
                                 (dict(requires=["compiler"], kind="compile"), 8192),
                                 (dict(requires=["compiler"], heavy=True), 16384)):
            order = dict(project="sample-b", **labels)
            with self.subTest(labels=labels):
                self.assertEqual(orders.memory_floor_mib(config, order), expected)
                self.assertEqual(orders.memory_floor_mib(config, dict(order, mib=256)), 0)
                self.assertEqual(orders.memory_mib(config, order, "sample-b"), 1024)
        bad_rules = [None, {"invalid": 4096}, {"kinds": []}, {"heavy": True},
                     {"projects": {"sample": "8192"}}, {"capabilities": {"compiler": 32}}]
        for bad in bad_rules:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "memory_floor_mib"):
                orders.memory_floor_mib(dict(memory_floor_mib=bad),
                                        dict(project="sample", requires=["compiler"], heavy=True))

    def test_probe_memory_is_granted_only_once_and_refreshed_without_double_counting(self):
        sample = self.sample(available_mib=1024)
        nodes, samples = {"node-a": self.node}, {"node-a": sample}
        first = self.store.submit(self.job)
        second = self.store.submit(dict(self.job, targets={"node-a": "other"}))
        self.assertIsNotNone(self.store.reserve(first, nodes, samples))
        row = self.public(sample)
        self.assertEqual((row["pending_mib"], row["spare_mib"]), (512, 448))
        self.assertIsNone(self.store.reserve(second, nodes, samples))
        self.assertIn("512 MiB granted since probe", str(self.store.get(second)["why"]))
        sample["at"] += 0.1
        self.assertEqual(self.public(sample)["spare_mib"], 960)
        self.assertIsNotNone(self.store.reserve(second, nodes, samples))

    def test_only_required_registration_excludes_pool_and_private_details_stay_local(self):
        sample = self.sample()
        harness = self.job["harness"]
        ready = self.public(sample)
        missing = self.public(dict(sample, capabilities={}))
        self.assertIn("capability unknown or unavailable", missing["pools"][0]["blocker"])
        sample["sync"][harness]["issues"] = ["conflict skill/private-name"]
        warning = self.public(sample)
        self.assertGreater(warning["pools"][0]["free"], 0)
        self.assertIn("registration conflict", warning["pools"][0]["registration_warning"])
        self.assertNotIn("private-name", json.dumps(warning))
        self.node["required_registrations"] = {harness: ["*"]}
        conflict = self.public(sample)
        self.assertIn("registration conflict", conflict["pools"][0]["blocker"])
        self.assertNotIn("private-name", json.dumps(conflict))
        self.node["sync"] = {"other": {}}
        report = self.public(sample)
        pool, = report["pools"]
        self.assertEqual(pool["free"], 0)
        self.assertIn("missing from node.sync", pool["blocker"])
        self.assertIn(pool["blocker"], self.rejected(sample))
        order = dict(harness=harness, model=self.job["model"])
        self.assertEqual(client.placement({"node-a": report, "node-b": ready}, order)["target"], "node-b")
        with self.assertRaisesRegex(ValueError, "missing from node.sync"):
            client.placement({"node-a": report}, order)

    def test_draining_is_a_subset_of_reservations_until_verified_exit(self):
        sample = self.sample({"node-a": 2})
        tasks = [self.store.submit(dict(self.job, targets={"node-a": f"work-{i}"})) for i in range(2)]
        a, b = [self.store.reserve(task, {"node-a": self.node}, {"node-a": sample}) for task in tasks]
        sample.update(sessions=[a["session"], b["session"], "local-terminal"])
        active = self.public(sample)
        self.assertEqual((active["active"], active["occupied"], active["draining"]), (2, 3, 0))
        self.store.cancel(tasks[0])
        self.store.finish(b, draining=True)
        report = self.public(sample)
        pool, = report["pools"]
        self.assertEqual((report["active"], report["occupied"], pool["reserved"], pool["free"]), (2, 3, 2, 0))
        self.assertEqual((pool["draining"], pool["cancelled_draining"]), (2, 1))
        self.assertEqual((report["draining"], report["cancelled_draining"]), (2, 1))
        summary = cli_views.render("load", dict(machines={"node-a": report}))
        self.assertIn("1 cancelled, 1 completed", summary)
        self.assertIn("DRAINING", summary)
        self.assertNotIn(a["session"], summary)
        web = dashboard.public_machine(report)
        self.assertEqual((web["draining"], web["pools"][0]["cancelled_draining"]), (2, 1))
        self.assertNotIn(a["session"], str(web))
        # Losing the probe is not proof of exit. Unknown capacity cannot be reused.
        sample.update(sessions=[])
        self.assertEqual(self.public(sample)["pools"][0]["free"], 0)
        self.store.retired(a)
        self.assertEqual(self.public(sample)["cancelled_draining"], 0)
        self.assertEqual(self.public(sample)["draining"], 1)
        self.store.release(b["run"])
        recovered = self.public(sample)
        self.assertEqual((recovered["active"], recovered["draining"], recovered["pools"][0]["free"]), (0, 0, 2))

    def test_public_draining_requires_consistent_counts_and_a_current_observation(self):
        sample = self.sample()
        report = self.public(sample)
        for count in (False, -1, 1, "private", {}, None):
            with self.subTest(count=count):
                row = dict(report, cancelled_draining=count, draining=count)
                row["pools"] = [dict(report["pools"][0], draining=count)]
                self.assertNotIn("draining", dashboard.public_machine(row))
                self.assertNotIn("draining", dashboard.public_machine(row)["pools"][0])
                self.assertNotIn("Awaiting exit", cli_views.render("load", dict(machines={"node-a": row})))
        row = dict(report, active=1, draining=1, cancelled_draining=1, stale_at=1)
        self.assertNotIn("Awaiting exit", cli_views.render("load", dict(machines={"node-a": row})))
        task = dict(state="cancelled", draining=True)
        self.assertIn("Slot held", cli_views.render("status", dict(task=task)))

    def test_busy_worker_share_is_distinct_from_provider_exhaustion(self):
        sample = self.sample({"node-a": 1, "node-b": 5})
        task = self.store.submit(self.job)
        attempt = self.store.reserve(task, {"node-a": self.node}, {"node-a": sample})
        self.assertIsNotNone(attempt)
        sample.update(load=5.25, sessions=[attempt["session"], "other"])
        report = self.public(sample)
        pool, = report["pools"]
        self.assertEqual((report["cpus"], report["max_load"], report["reserve_mib"]), (8, 4, 64))
        self.assertIn("5.25 must be below 4", report["blocker"])
        self.assertEqual((pool["provider_slots"], pool["worker_share"], pool["reserved"], pool["free"]),
                         (6, 1, 1, 0))
        self.assertIn("worker share full (1/1", pool["blocker"])
        self.assertNotIn("pool-a", json.dumps(report))
        self.assertNotIn("node-b", json.dumps(report))
        reasons = self.rejected(sample)
        self.assertIn(pool["blocker"], reasons)
        self.assertIn(report["blocker"], reasons)
        self.assertIn("session limit (2/2 worker slots occupied)", reasons)
        self.assertNotIn("exhausted", str(reasons))
        spent = self.sample(remaining=0)
        self.assertIn("pool exhausted", self.public(spent)["pools"][0]["blocker"])
        self.assertIn("pool exhausted", str(self.rejected(spent)))

    def test_zero_allocation_and_oversubscription_have_specific_reasons(self):
        for shares, expected in (({"node-b": 6}, "worker share is zero"),
                                 ({"node-a": 5, "node-b": 5}, "10 allocated, 6 measured"),
                                 ({"node-a": -1}, "invalid pool share")):
            sample = self.sample(shares)
            pool, = self.public(sample)["pools"]
            self.assertEqual(pool["free"], 0)
            self.assertIn(expected, pool["blocker"])
            self.assertIn(expected, str(self.rejected(sample)))
            with self.assertRaises(ValueError) as rejected:
                client.placement({"node-a": self.public(sample)}, self.job)
            self.assertIn(expected, str(rejected.exception))

    def test_default_routing_prefers_busy_share_to_known_zero_for_same_model(self):
        empty = self.public(self.sample({"node-b": 6}))
        sample = self.sample({"node-a": 1, "node-b": 5})
        self.store.reserve(self.store.submit(self.job), {"node-a": self.node}, {"node-a": sample})
        busy = self.public(sample)
        order = dict(harness=self.job["harness"], model=self.job["model"])
        self.assertEqual(client.placement({"node-b": empty, "node-a": busy}, order)["target"], "node-a")
        with self.assertRaisesRegex(ValueError, "worker share is zero"):
            client.placement({"node-b": empty}, order)
        spent = self.public(self.sample({"node-b": 6}, remaining=0))
        with self.assertRaisesRegex(ValueError, "worker share is zero"):
            client.placement({"node-b": spent}, order)

    def test_zero_and_unregistered_pools_never_force_a_downgrade_or_receive_an_automatic_order(self):
        report = self.public(self.sample({"node-b": 6}))
        blocked, = report["pools"]
        blocked["model"] = "sample-2"
        blocked["free"] = 0
        blocked.pop("blocker")  # Older peers may omit the detailed explanation.
        report["pools"].extend([dict(blocked, worker_share=1, capability_blocker="missing registration"),
                                dict(blocked, model="sample-1", worker_share=1, free=1)])
        order = dict(harness=self.job["harness"])
        with self.assertRaisesRegex(ValueError, "worker share is zero, missing registration"):
            client.placement({"node-a": report}, order)
        report["pools"].append(dict(blocked, worker_share=1, blocker="pool slots full"))
        self.assertEqual(client.placement({"node-a": report}, order)["model"], "sample-2")

    def test_missing_light_only_matches_admission(self):
        self.node.pop("light_only")
        self.job["heavy"] = True
        sample = self.sample()
        public = self.public(sample)
        self.assertIs(public["light_only"], True)
        self.assertIn("light work only", self.rejected(sample))
        with self.assertRaisesRegex(ValueError, "light work only"):
            client.placement({"node-a": public}, self.job)
        public.pop("light_only")
        with self.assertRaisesRegex(ValueError, "light work only"):
            client.placement({"node-a": public}, self.job)

    def test_dedicated_pool_slots_and_unknown_load(self):
        report = self.public(self.sample(load=None))
        self.assertIn("load unknown", report["blocker"])
        pool, = report["pools"]
        self.assertEqual((pool["provider_slots"], pool["reserved"], pool["free"]), (6, 0, 6))
        self.assertIsNone(pool.get("worker_share"))
        self.assertEqual(placement.pool_blocker(dict(free=6, harness=self.job["harness"]), 6),
                         "pool slots full (6/6 reserved)")
