"""Live conformance must cover each node and fail closed on missing evidence."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.conformance_fixture import deployment, write_meter
from tools.dispatcher import conformance, inventory, routes, scope, supervision
from tools.dispatcher.store import Store


class ConformanceTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.desk = self.home / "workspace" / "rally"
        self.root = self.desk / ".dispatcher"
        self.root.mkdir(parents=True)
        self.store = Store(self.root / "dispatcher.sqlite")
        stack.callback(self.store.db.close)
        (self.root / "watchdog.json").write_text("true")
        service = stack.enter_context(supervision.owner(self.root))
        service.sleep(0.001)
        self.config, self.samples = deployment(self.root)
        self.job = self.config["jobs"]["sample"]
        self.node = self.config["nodes"]["node-a"]
        self.desktop = self.config["nodes"]["node-b"]
        self.sample = self.samples["node-a"]
        self.pool = self.sample["pool"]
        self.discovery = self.sample["sync"][self.job["harness"]]

    def report(self):
        writes = self.store.db.total_changes
        with patch.object(routes.Routes, "probe", return_value=self.samples) as probe, \
                patch.object(routes.Routes, "request", side_effect=AssertionError("unexpected worker call")):
            result = conformance.audit(self.config, self.store, self.root)
        probe.assert_called_once_with(inventory=True)
        self.assertEqual(result["total"], len(result["checks"]))
        self.assertEqual(result["passed"], sum(item["passed"] for item in result["checks"]))
        self.assertEqual(writes, self.store.db.total_changes)
        self.assertNotIn(self.job["purpose"], json.dumps(result))
        return [item for item in result["checks"] if not item["passed"]]

    def test_cli_checks_the_live_meter_and_reports_cap_as_unavailable(self):
        entry = Path(__file__).resolve().parents[1] / "tools" / "dispatch.py"
        private = self.desk / "dispatcher.json"
        self.config.update(desk_name=os.uname().nodename, state=str(self.root), desk_root=str(self.desk))
        private.write_text(json.dumps(self.config))
        for remaining in (50, 0):
            write_meter(self.config, remaining=remaining)
            result = subprocess.run([sys.executable, "-I", entry, "--config", private, "conformance"],
                                    env=dict(os.environ, HOME=str(self.home)), capture_output=True,
                                    text=True, timeout=10)
            # A capped pool is honest unavailability, not a conformance
            # failure of an otherwise valid profile.
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            report = json.loads(result.stdout)
            self.assertEqual(report["passed"], report["total"])
            self.assertEqual(bool(report["unavailable"]), remaining == 0)
            if remaining == 0:
                self.assertEqual(report["unavailable"][0]["subject"], "node/node-a")
            self.assertEqual(self.store.queue(), [])

    def test_request_service_requires_fresh_matching_exchange(self):
        first = dict(worker="node-a", at=time.time(), received=0)
        (self.root / "requests.json").write_text(json.dumps({"node-a": first}))
        self.desktop["requests"] = True
        self.assertEqual([r["check"] for r in self.report()], ["request exchange"])
        for change in [{}, dict(worker="node-a"), dict(at=0), dict(error="timeout"), dict(received=None)]:
            sample = dict(worker="node-b", at=time.time(), received=0)
            sample.update(change)
            (self.root / "latest.json").write_text(json.dumps(dict(requests={"node-b": sample, "node-a": dict(worker="node-a", at=time.time(), received=0)})))
            self.assertEqual([r["check"] for r in self.report()], ["request exchange"] if change else [])
        # Live relay health in requests.json wins over a stale snapshot.
        (self.root / "latest.json").write_text(json.dumps(
            dict(requests={"node-b": dict(worker="node-b", at=0, received=0)})))
        (self.root / "requests.json").write_text(json.dumps(
            {"node-a": first, "node-b": dict(worker="node-b", at=time.time(), received=0)}))
        self.assertEqual([r["check"] for r in self.report()], [])

    def test_home_regression_detected_even_when_all_dispatch_checks_pass(self):
        home = self.home / "worker"
        (home / "projects").mkdir(parents=True)
        for expected in ([], ["home layout"]):
            self.sample["home"] = inventory.home(home, {})
            self.assertEqual([r["check"] for r in self.report()], expected)
            if not expected:
                (home / "loose.py").touch()
                (home / "work").mkdir()
                (home / "misplaced-clone/.git").mkdir(parents=True)
        self.assertEqual(self.report()[0]["strays"], 3)

    def test_incomplete_or_stale_inventory_and_mismatched_policy_fail(self):
        for field in ("home", "projects"):
            for update in (dict(at=0), dict(declaration="old"), dict(errors=["incomplete"])):
                with self.subTest(field=field, update=update), patch.dict(self.sample[field], update):
                    self.assertEqual(len(self.report()), 1)
            with patch.dict(self.sample, {field: None}):
                self.assertEqual(len(self.report()), 1)
        for update in (dict(repositories=[dict(path="a", linked=2)]), dict(misplaced=["sample"])):
            with patch.dict(self.sample["projects"], update):
                self.assertEqual(self.report()[0]["check"], "project inventory")

    def test_expected_target_requires_registration_even_on_empty_scan(self):
        task = self.store.submit(self.job)
        self.assertTrue(self.store.reserve(task, self.config["nodes"], self.samples))
        with patch.dict(self.sample["projects"], repositories=[], worktrees=[]):
            failure, = self.report()
            self.assertEqual(failure["check"], "project inventory")
            self.assertEqual(failure["unregistered_targets"], 1)

    def test_valid_desktop_and_busy_worker(self):
        self.sample["sessions"] = ["one", "two"]
        self.assertEqual(self.report(), [])

    def test_desktop_requires_protection_evidence_and_no_launcher(self):
        for key in ("launcher", "launch_helper"):
            with patch.dict(self.desktop, {key: "/example/guard"}):
                self.assertEqual([r["check"] for r in self.report()], ["role and limits"])
        self.samples["node-b"].pop("session_policy")
        self.assertEqual([r["check"] for r in self.report()], ["current probe"])

    def test_hidden_root_clone_and_missing_marker_cannot_score_a_pass(self):
        projects = self.sample["projects"]
        projects["worktrees"][0]["invalid_marker"] = True
        failure, = self.report()
        self.assertEqual(failure["review"], 1)
        projects["worktrees"][0].update(invalid_marker=False, repository="sample")
        projects["repositories"][0]["path"] = "sample"
        self.assertEqual([r["check"] for r in self.report()], ["project inventory"])

    def test_worker_skew_does_not_relax_desk_clocks(self):
        now = time.time()
        self.store.clock = lambda: now
        ahead = now + 2
        self.sample["at"] = self.discovery["at"] = ahead
        self.assertEqual(self.report(), [])
        with patch.dict(self.pool, at=ahead):
            self.assertEqual([item["check"] for item in self.report()], ["policy and provider access"])
        path = self.root / "dispatcher.pid"
        metadata = json.loads(path.read_text())
        path.write_text(json.dumps(dict(metadata, last_cycle=ahead)))
        self.assertEqual([item["check"] for item in self.report()], ["service enabled, running and cycled"])

    def test_probe_and_registration_currency(self):
        for target, changes in (
            (self.sample, dict(at=0)), (self.sample, dict(worker="node-b")),
            (self.sample, dict(sessions=None)), (self.sample, dict(capabilities={})),
            (self.sample, dict(error="unavailable")), (self.discovery, dict(at=time.time() + 180)),
            (self.discovery, dict(missing=["mcp"])), (self.discovery, dict(issues=["conflict"])),
            (self.discovery, dict(declaration="other")), (self.node, dict(sync={})),
        ):
            with self.subTest(changes=changes), patch.dict(target, changes):
                self.assertTrue(self.report())

    def test_route_and_provider_rejections(self):
        for target, changes in (
            (self.node, dict(launch_helper=[])), (self.node, dict(launcher="rally-run")),
            (self.config, dict(pool_cache=None)), (self.config, dict(lane_record=None)),
            (self.node, dict(deny=["coding"])), (self.sample, dict(harness_versions={})),
            (self.pool, dict(verified=1)), (self.pool, dict(at=1)),
            (self.pool, dict(id="pool-b")),
        ):
            with self.subTest(changes=changes), patch.dict(target, changes):
                self.assertTrue(self.report())

    def test_capped_pool_is_unavailable_not_a_failure(self):
        for changes in (dict(free=0), dict(until=1)):
            with self.subTest(changes=changes), patch.dict(self.pool, changes):
                self.assertEqual(self.report(), [])
        # The same pool gone from evidence entirely, with the absence
        # recorded as unavailability, also passes and stays visible.
        self.sample.pop("pool")
        self.sample["pools"] = {}
        self.sample["unavailable_pools"] = [dict(
            id="pool-a", reason="pool absent from meter evidence (capped or removed)",
            declared_for=self.job["harness"])]
        self.assertEqual(self.report(), [])
        # Unavailability for a different harness does not excuse this profile.
        self.sample["unavailable_pools"][0]["declared_for"] = "other-harness"
        self.assertTrue(self.report())

    def test_wrong_model_pool_is_unavailable_not_a_failure(self):
        # Ordered model is exact: a pool attesting a weaker model makes
        # the node ineligible (honest unavailability), never a profile
        # failure and never a reason to downgrade the profile.
        with patch.dict(self.pool, model="other"):
            self.assertEqual(self.report(), [])

    def test_distinct_workers_and_probe_only_limit(self):
        for changes in (dict(role="worker"), dict(light_only=False), dict(slots=2)):
            with self.subTest(changes=changes), patch.dict(self.desktop, changes):
                self.assertTrue(self.report())
        self.samples.pop("node-b")
        self.assertIn("node/node-b", {item["subject"] for item in self.report()})

    def test_stale_completed_cycle_is_ineligible(self):
        path = self.root / "dispatcher.pid"
        metadata = json.loads(path.read_text())
        metadata.update(since=time.time() - 600, last_cycle=time.time() - 300)
        path.write_text(json.dumps(metadata))
        self.assertTrue(self.report())
        self.config["interval"] = 120
        self.assertEqual(self.report(), [])

    def test_empty_deployment_and_disabled_service(self):
        self.config.update(nodes={}, jobs={})
        self.samples.clear()
        (self.root / "watchdog.json").write_text("false")
        self.assertGreaterEqual(len(self.report()), 2)

    def test_task_history_requires_correlated_scope_and_launch(self):
        task = self.store.submit(self.job)
        attempt = self.store.reserve(task, {"node-a": self.node}, self.samples)
        run = attempt["run"]
        self.assertTrue(self.store.claim(attempt, "launch/1"))
        self.assertTrue(self.store.publish(attempt, "fixture", {}))
        self.store.db.execute("INSERT INTO forwarded VALUES(?,?)", (run, time.time()))
        self.assertTrue(self.store.acknowledge(attempt, "launch/1", run))
        evidence = dict(run=run, limits=scope.limits(self.job["mib"]), code=0, ended=time.time(),
                        admitted=True, entered=True, cgroup=scope.unit(run), unit=scope.unit(run))
        self.assertTrue(self.store.finish(attempt, evidence=evidence, result={"run": run}))
        self.assertEqual(self.report(), [])
        self.store.db.execute("UPDATE attempt SET evidence='{}'")
        self.assertTrue(self.report())

    def test_real_proof_can_complete_while_scope_remains_live(self):
        task = self.store.submit(dict(self.job, proof=True))
        attempt = self.store.reserve(task, {"node-a": self.node}, self.samples)
        run = attempt["run"]
        self.assertTrue(self.store.claim(attempt, "launch/1"))
        self.assertTrue(self.store.publish(attempt, "fixture", {}))
        self.store.db.execute("INSERT INTO forwarded VALUES(?,?)", (run, time.time()))
        self.assertTrue(self.store.acknowledge(attempt, "launch/1", run))
        evidence = dict(run=run, limits=scope.limits(self.job["mib"]), answer=42,
                        admitted=True, entered=True, cgroup=scope.unit(run), unit=scope.unit(run))
        self.assertTrue(self.store.finish(attempt, evidence=evidence, draining=True,
                                          result={"run": run, "answer": 42}))
        self.assertEqual(self.report(), [])
        self.store.release(run)
        self.assertEqual(self.report(), [])
        self.store.db.execute("UPDATE attempt SET evidence=?", (json.dumps(dict(evidence, answer=None)),))
        self.assertTrue(self.report())

    def test_unmanaged_registrations_and_secondary_provider_identity(self):
        self.node.pop("sync")
        self.sample.pop("sync")
        self.assertEqual(self.report(), [])
        self.job.update(harness="pi", provider="example")
        self.config["harnesses"] = ["pi"]
        self.node["capabilities"] = {"pi": "pi"}
        self.sample["capabilities"] = {"pi": True}
        self.sample.update(harness_versions={"pi": "2.0.0"}, harness_latest={"pi": "2.0.0"})
        self.pool.update(harness="pi", provider=None)
        self.assertTrue(self.report())
        self.pool.update(provider="example")
        self.assertEqual(self.report(), [])

    def test_cancelled_live_reservation_is_consistent(self):
        task = self.store.submit(self.job)
        self.assertIsNotNone(self.store.reserve(task, {"node-a": self.node}, self.samples))
        self.assertTrue(self.store.cancel(task))
        self.assertEqual(self.report(), [])
        self.store.db.execute("UPDATE task SET generation=2")
        self.assertTrue(self.report())


if __name__ == "__main__":
    unittest.main()
