"""Exercise reservation through worker handoff and interactive proof accounting."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.test_desk_dispatch import PROFILE, ROUTE
from tools.dispatcher import real_proof, record, routes, scope, sync_local
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store
from tools.rally_adapters import dispatch_command


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store(self.root / "state")
        self.addCleanup(self.store.db.close)
        self.job = dict(PROFILE, proof=True, heavy=False, replayable=False)
        self.cache = self.root / "quota"
        self.config = dict(pool_cache=str(self.cache), nodes={"host-a": dict(ROUTE)},
                           jobs={"sample": self.job}, lane_record=["record"])
        self.config["release_cache"] = str(self.root / "releases.json")
        (self.root / "releases.json").write_text(json.dumps(dict(
            observed_at=time.time() - 1, versions={"codex": "2.0.0"})))
        self.adapter = routes.Routes(self.config)
        self.adapter.request = self.request
        self.engine = Engine(self.store, self.adapter, self.root)
        self.task = self.store.submit(dict(self.job, profile="sample"))
        self.now = time.time()
        self.write()
        self.attempt = None
        self.status = {}
        self.sends = 0

    def write(self, **changes):
        pool = dict(harness="codex", model=self.job["model"], slots=1,
                    auth_verified=True, model_verified=True, status="ok",
                    windows=[dict(pct_remaining=20, status="ok", resets_at=self.now + 300)])
        self.cache.write_text(json.dumps(dict(pools={"pool-a": pool | changes}, observed_at=self.now)))

    def request(self, name, op, args, **kwargs):
        self.assertEqual(name, "host-a")
        if op == "probe":
            return dict(worker=name, os="Linux", load=0, available_mib=8000,
                        sessions=[], harness_versions={"codex": "2.0.0"}, capabilities={"codex": True}, at=time.time())
        if op == "verify-workspace":
            self.assertEqual(args["branch"], self.job["branch"])
            return dict(verified=True, workspace=args["workspace"], branch=args["branch"], mounts=args["mounts"])
        if op == "prepare":
            self.attempt, = self.store.history(self.task)
            self.assertEqual(self.attempt["run"], args["run"])
            self.assertEqual(self.store.rows("SELECT state FROM effect"), [{"state": "pending"}])
            self.assertTrue(self.store.report()[0]["projection"])
            return {"prepared": args["run"]}
        if op == "status":
            return self.status
        self.fail(op)

    def send(self, argv, **kwargs):
        self.sends += 1
        self.assertEqual(argv[:2], ["record", "launch"])
        self.assertEqual(argv[-4:-1], ["--sidecar", "--", "guard"])
        command = shlex.split(argv[-1])
        run = self.store.history(self.task)[0]["run"]
        with self.assertRaises(ValueError):
            record.guard(self.config, self.store, [*argv[1:-1], "changed"], self.adapter)
        self.assertEqual(record.guard(self.config, self.store, argv[1:], self.adapter), run)
        with self.assertRaises(ValueError):
            record.guard(self.config, self.store, argv[1:], self.adapter)
        self.assertEqual(command[0], ROUTE["launcher"])
        self.assertIn(self.attempt["session"], command)
        self.assertIn("model_reasoning_effort=ultra", command)
        self.assertNotIn("features.fast_mode=false", command)
        self.assertIn("--no-daemon", command)
        self.assertIn(".rally-answer-" + run, command[-1])
        self.status = dict(run=run, admitted=True, entered=True, answer=42,
                           unit=scope.unit(run), cgroup="/" + scope.unit(run),
                           limits=scope.limits(self.job["mib"]))

    def test_clean_worker_two_seconds_ahead_survives_preparation_recheck(self):
        harness = self.job["harness"]
        view = {"skills": {"directory": "sample/skills", "entries": {}}}
        self.adapter.nodes["host-a"]["sync"] = {harness: view}
        probe_times = iter((self.now, self.now + 2))

        def worker(name, op, args, **kwargs):
            reply = self.request(name, op, args, **kwargs)
            if op == "probe":
                at = next(probe_times)
                report = dict(at=at, declaration=sync_local.fingerprint(view), issues=[], missing=[])
                reply.update(at=at, sync={harness: report})
            return reply

        with patch.object(self.adapter, "request", side_effect=worker), \
                patch.object(routes, "invoke", side_effect=self.send), \
                patch.object(time, "time", return_value=self.now):
            report = self.engine.cycle()
        self.assertFalse(report["errors"])
        self.assertEqual(self.sends, 1)
        self.assertEqual(self.store.get(self.task)["state"], "running")

    def test_single_live_answer_and_drain(self):
        with patch.object(routes, "invoke", side_effect=self.send):
            for _ in range(3):
                self.assertFalse(self.engine.cycle()["errors"])
            self.assertEqual(self.sends, 1)
            proof = real_proof.verify(self.store, self.task, self.root)
            self.assertFalse(proof["duplicate_accepted"])
            self.assertEqual(proof["accepted"], 1)
            self.assertTrue(Path(proof["evidence"]).exists())
            self.assertTrue(self.store.active())
            self.status.update(ended=time.time(), code=0)
            self.engine.cycle()
            self.assertFalse(self.store.active())

    def test_refuse_bad_receipt(self):
        with patch.object(routes, "invoke", side_effect=self.send):
            self.engine.cycle()
            for change in (dict(limits={"memory.max": 1}), dict(entered=False), dict(admitted=False),
                           dict(unit="wrong"), dict(cgroup="/other")):
                with patch.dict(self.status, change):
                    self.assertTrue(self.engine.cycle()["errors"])
                    self.assertEqual(self.store.get(self.task)["state"], "running")
            self.status.update(ended=time.time(), code=0, answer=None)
            self.engine.cycle()
            self.assertEqual(self.store.get(self.task)["state"], "failed")

    def test_old_verifier_cannot_claim_a_launch(self):
        def old(name, op, args, **kwargs):
            response = self.request(name, op, args, **kwargs)
            if op == "verify-workspace":
                response.pop("mounts")
            return response

        self.adapter.request = old
        with patch.object(routes, "invoke") as launch:
            self.assertTrue(self.engine.cycle()["errors"])
            launch.assert_not_called()
        self.assertFalse(self.store.rows("SELECT * FROM effect"))

    def test_degraded_admission_does_not_claim(self):
        sample = self.adapter.probe()
        self.write(status="capped")
        with patch.object(self.adapter, "probe", return_value=sample):
            self.assertTrue(self.engine.cycle()["errors"])
        self.assertFalse(self.store.rows("SELECT * FROM effect"))
        self.assertFalse(self.store.rows("SELECT * FROM projection"))

    def test_catalog_removal_cannot_revoke_an_order(self):
        self.config.pop("jobs")
        self.config["harnesses"] = []
        with patch.object(routes, "invoke", side_effect=self.send):
            self.assertFalse(self.engine.cycle()["errors"])
        self.assertEqual(self.sends, 1)

    def test_no_authority_in_cache_or_route(self):
        for changes in (dict(auth_verified=False), dict(model="other"), dict(harness="pi"),
                        dict(model_verified=False), dict(slots=0), dict(status="capped")):
            self.write(**changes)
            self.engine.cycle()
            self.assertFalse(self.store.history(self.task))
        self.write()
        for changes in (dict(launch_helper=[]), dict(launcher="/tmp/bin/other"), dict(worker_name="other")):
            with patch.dict(self.adapter.nodes["host-a"], changes):
                self.engine.cycle()
                self.assertFalse(self.store.history(self.task))

    def test_direct_modes_and_exact_model(self):
        for changes in (dict(effort="unsupported"), dict(fast="yes"),
                        dict(harness="claude-code", model="example")):
            with self.assertRaises(ValueError):
                dispatch_command(self.job | changes)
        args = dispatch_command(dict(self.job, effort="ultra", fast=True))
        self.assertIn("model_reasoning_effort=ultra", args)
        self.assertIn("features.fast_mode=true", args)
        self.assertIn("service_tier=fast", args)
        self.assertIn("max", dispatch_command(dict(self.job, harness="claude-code", model="claude-example")))

    def test_optional_adapter_needs_matching_provider(self):
        job = dict(self.job, harness="pi", provider="example", proof=False)
        with self.assertRaises(ValueError):
            routes.check_job(dict(job, provider=""))
        routes.check_job(job)
        self.write(harness="pi", provider="example")
        self.assertEqual(self.adapter.sample("host-a")["pool"]["provider"], "example")

    def test_forged_or_duplicate_claim_does_not_publish(self):
        attempt = self.store.reserve(self.task, self.adapter.nodes, self.adapter.probe())
        self.assertFalse(self.store.publish(attempt, "fixture", {}))
        self.assertTrue(self.store.claim(attempt, "launch/1"))
        self.assertTrue(self.store.publish(attempt, "fixture", {}))
        self.assertFalse(self.store.publish(attempt, "other", {}))

    def test_reject_unconfined_scope_cli_workload(self):
        for mode in ("watch", "inside"):
            with self.assertRaises(ValueError):
                scope.main([mode, "a" * 32, "128", "/tmp", "other"])

    def test_anomaly_reason_visible_without_disclosing_identity(self):
        cache = json.loads(self.cache.read_text())
        cache["pools"]["pool-b"] = cache["pools"]["pool-a"] | {"account": "sample-private-value"}
        self.cache.write_text(json.dumps(cache))
        self.engine.cycle()
        row = self.store.get(self.task)
        self.assertEqual(row["state"], "queued")
        self.assertIn("suspect meter", str(row["why"]))
        self.assertNotIn("sample-private-value", str(row["why"]))

    def test_duplicate_worker_and_desk_route_are_not_probed(self):
        with patch.dict(self.config, desk_name="host-a"):
            self.assertIn("error", self.adapter.sample("host-a"))
        with patch.dict(self.adapter.nodes, {"host-b": dict(ROUTE, worker_name="host-a")}):
            self.assertTrue(all("error" in row for row in self.adapter.probe().values()))

    def test_private_recorder_subprocess_is_exact_and_one_use(self):
        desk = self.root / "workspace/rally"
        desk.mkdir(parents=True)
        config = desk / "dispatcher.json"
        self.config.update(desk_name=os.uname().nodename, desk_root=str(desk), state=str(desk))
        node = self.adapter.nodes["host-a"]
        node["helper"] = [sys.executable, "-I", "-c", """
import json, shlex, sys
line = shlex.split(sys.argv[1])
assert line[3] == "prepare"
print(json.dumps({"prepared": json.loads(line[4])["run"]}))
""".strip().replace("\n", "; ")]
        config.write_text(json.dumps(self.config))
        store = Store(desk / "dispatcher.sqlite")
        self.addCleanup(store.db.close)
        job = dict(self.job, profile="sample")
        task = store.submit(job)
        attempt = store.reserve(task, self.adapter.nodes, self.adapter.probe())
        admission = self.adapter.prepare(job, attempt, False, store)
        argv = record.command(node, job, attempt, False)
        request = record.sidecar(self.config, job, attempt, argv)
        script = Path(__file__).resolve().parents[1] / "tools/record_guard.py"

        def guard():
            return subprocess.run([sys.executable, "-I", script, "--config", config, *request[1:]],
                                  env=dict(os.environ, HOME=str(self.root)), timeout=10,
                                  capture_output=True).returncode

        self.assertNotEqual(guard(), 0)
        self.assertTrue(store.claim(attempt, "launch/1"))
        self.assertTrue(store.publish(attempt, routes.permit.digest(request), admission))
        self.assertEqual(guard(), 0)
        self.assertNotEqual(guard(), 0)
        self.assertTrue(store.report()[0]["recorded"])

    def test_reply_without_guard_keeps_send_pending(self):
        with patch.object(routes, "invoke", return_value=b"ok"):
            self.assertTrue(self.engine.cycle()["errors"])
        self.assertEqual(self.store.rows("SELECT state FROM effect"), [{"state": "pending"}])
        self.assertFalse(self.store.rows("SELECT * FROM forwarded"))
