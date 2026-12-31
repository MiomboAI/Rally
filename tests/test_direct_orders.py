"""Orders cross real mailbox, store, worktree and recorder boundaries without starting agents."""
import base64
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.conformance_fixture import deployment, write_meter
from tools import rally_adapters
from tools.dispatcher import currency, intake, mailbox, packets, permit, record, reports, routes, scope, worker
from tools.dispatcher import change_set, coding, orders, worktree_git
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store


class DirectOrders(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root / "db")
        self.addCleanup(self.store.db.close)
        self.config, self.samples = deployment(self.root)
        write_meter(self.config, slots=6)
        self.harness = self.config.pop("jobs")["sample"]["harness"]
        self.config["nodes"]["node-a"]["slots"] = 6
        self.source = self.root / "source"
        self.source.mkdir()
        self.target = self.root / "worker"
        self.samples["node-a"]["projects_root"] = str(self.target / "projects")
        self.enterContext(patch.object(scope, "STATE", self.target / ".local/state/rally-lanes"))
        self.routes = routes.Routes(self.config)
        self.engine = Engine(self.store, self.routes, self.root)
        self.key = "a" * 32
        self.order = dict(action="submit", project="sample", target="node-a", harness=self.harness,
                          task="Read the private packet.\nReport the results.", kind="review", model="sample",
                          agents=6, fast=True, persistent=True, effort="ultra", scope="read-only")

    def submit(self):
        return intake.respond(self.store, self.config, "node-b", "", self.key, dict(at=time.time(), body=self.order))

    def test_six_independent_receipts_confined_inputs_and_private_returns(self):
        self.samples["node-a"]["available_mib"] = 8192  # Six 1024 MiB grants plus the system reserve.
        src = self.source / "evidence"
        src.mkdir()
        (src / "brief.txt").write_bytes(b"private input")
        (src / "READY").write_text(packets.digest(b"private input") + "  brief.txt\n")
        self.order.update(input_digest=packets.stage(self.source, self.key, src))
        receipt = self.submit()
        self.assertEqual(receipt, self.submit())
        checkouts = set()
        admissions = {}
        status = {}
        commands = []
        repo = self.target / "projects/sample/repo"
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.email=operator@example.com", "-c", "user.name=operator",
                        "commit", "--allow-empty", "-qm", "base"], cwd=repo, check=True)

        def request(name, op, args, **kwargs):
            if op == "probe":
                return dict(self.samples[name])
            if op == "exchange":
                self.assertEqual(name, "node-b")
                with patch("platform.node", return_value=name), patch("platform.system", return_value="Darwin"):
                    return mailbox.exchange(self.source, args)
            self.assertEqual(name, "node-a")
            if op == "verify-workspace":
                with patch.object(Path, "home", return_value=self.target), patch("platform.node", return_value=name), \
                        patch.object(permit, "verify_modes", return_value=args["settings"]):
                    checkouts.add(args["workspace"])
                    return worker.execute(op, args)
            if op == "import-input":
                return packets.install(args["run"], args["digest"], kwargs["data"])
            if op == "prepare":
                admissions[args["run"]] = args
                return dict(prepared=args["run"])
            if op == "status":
                return status[args["run"]]
            self.fail(op)

        def forward(argv, **kwargs):
            commands.append(shlex.split(argv[-1]))
            record.guard(self.config, self.store, argv[1:], self.routes)

        self.routes.request = request
        with patch.object(routes, "invoke", side_effect=forward):
            result = self.engine.cycle()
            self.assertEqual(result["errors"], {})
            self.assertEqual(len(checkouts), 6)
            self.assertEqual(len(commands), 6)
            for cmd in commands:
                run = cmd[cmd.index("--run-id") + 1]
                self.assertEqual((scope.STATE / "inputs" / run / "brief.txt").read_bytes(), b"private input")
                self.assertIn("model_reasoning_effort=ultra", cmd)
                self.assertIn("service_tier=fast", cmd)
                self.assertIn("history.persistence=save-all", cmd)
                self.assertIn("read-only", cmd)
                self.assertIn(self.order["task"], base64.b64decode(cmd[-1]).decode())
                evidence = permit.verification(admissions[run], cmd)
                changed = ["service_tier=default" if s == "service_tier=fast" else s for s in cmd]
                with self.assertRaises(ValueError):
                    permit.verification(admissions[run], changed)
                status[run] = dict(run=run, admitted=True, entered=True, exec_verified=True, verification=evidence,
                                   saved=dict(id=run, model="sample", effort="ultra"),
                                   unit=scope.unit(run), cgroup="/" + scope.unit(run), limits=scope.limits(1024),
                                   output=dict(content="NDI=", sha256=packets.digest(b"42")))
            first = next(iter(status))
            status[first]["exec_verified"] = False
            self.assertIn(first, self.engine.cycle()["errors"])
            status[first]["exec_verified"] = True
            self.assertFalse(self.engine.cycle()["errors"])
            for task in receipt["ids"]:
                visible = intake.view(self.store, task=task)["task"]
                self.assertTrue(visible["verification"]["settings"]["persistent"])
                self.assertEqual(visible["machine"], "node-a")
                self.assertNotIn("private", json.dumps(visible))
                message = dict(at=time.time(), body=dict(action="result", task=task))
                self.assertIn("error", intake.respond(self.store, self.config, "node-a", "", self.key, message))
                output = intake.respond(self.store, self.config, "node-b", "", self.key, message)
                self.assertEqual(output["result"]["content"], "NDI=")
            for entry in status.values():
                entry.update(ended=time.time(), code=0)
            self.assertFalse(self.engine.cycle()["errors"])
            self.assertTrue(all(self.store.get(t)["state"] == "succeeded" for t in receipt["ids"]))
            self.assertEqual(len(commands), 6)

    def test_coding_admission_through_recorder_and_live_capture(self):
        repo = self.target / "projects/sample/repo"
        repo.mkdir(parents=True)
        self.enterContext(patch.object(Path, "home", return_value=self.target))
        self.enterContext(patch.dict(os.environ, HOME=str(self.target)))
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        git = ["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Fixture"]
        subprocess.run([*git, "commit", "--allow-empty", "-qm", "base"], cwd=repo, check=True)
        base = subprocess.check_output([*git, "rev-parse", "HEAD"], cwd=repo).decode().strip()
        self.order.update(kind="coding", scope="worktree", capture_changes=True, repo="repo",
                          task="Add a small file.\nCommit it.", base_commit=base, agents=1)
        task = self.submit()["id"]
        queued, commands, status = {}, [], {}

        def request(name, op, args, **kwargs):
            if op == "probe":
                return dict(self.samples[name])
            self.assertEqual(name, "node-a")
            if op == "verify-workspace":
                self.assertEqual(args["base_commit"], base)
                self.assertTrue(args["capture_changes"])
                with patch("platform.node", return_value=name), patch.object(permit, "verify_modes"):
                    return worker.execute(op, args)
            if op == "prepare":
                queued.update(args)
                return dict(prepared=args["run"])
            if op == "status":
                return dict(status)
            self.fail(op)

        def forward(argv, **kwargs):
            commands.append(shlex.split(argv[-1]))
            record.guard(self.config, self.store, argv[1:], self.routes)

        self.routes.request = request
        self.enterContext(patch.object(routes, "invoke", side_effect=forward))
        report = self.engine.cycle()
        self.assertEqual(len(commands), 1, report)
        run = queued["run"]
        brief = base64.b64decode(commands[0][-1], validate=True).decode()
        self.assertIn("rally wait-revision " + run, brief)
        self.assertIn("question.json", brief)
        job = self.store.get(task)["job"]
        attempt = self.store.history(task)[-1]
        work = Path(queued["workspace"])
        private = worktree_git.PrivateGit(change_set.root(job, attempt), work)
        env = dict(worktree_git.clean(os.environ), **private.environment())
        (work / "result.txt").write_text("review me\n")
        subprocess.run([*git, "add", "result.txt"], cwd=work, env=env, check=True)
        subprocess.run([*git, "commit", "-qm", "private"], cwd=work, env=env, check=True)
        head = subprocess.check_output([*git, "rev-parse", "HEAD"], cwd=work, env=env).decode().strip()
        folder = change_set.exchange_path(job, attempt)
        folder.mkdir()
        (folder / "ready.json").write_text(json.dumps(dict(head=head, summary="Added result file")))
        status.update(run=run, admitted=True, entered=True, exec_verified=True,
                      verification=permit.verification(queued, commands[0]),
                      saved=dict(id=run, model="sample", effort="ultra"),
                      unit=scope.unit(run), cgroup="/" + scope.unit(run), limits=scope.limits(attempt["mib"]))
        self.assertFalse(self.engine.cycle()["errors"])
        body = dict(action="changes", task=task, generation=1)
        result = coding.respond(self.store, "node-a", "node-b", "", body)
        self.assertEqual(result["changes"]["head"], head)
        self.assertIn("+review me", result["changes"]["diff"])
        self.assertNotIn("review me", str(intake.view(self.store, task=task)))
        status.update(ended=time.time(), code=0)
        self.assertFalse(self.engine.cycle()["errors"])
        self.assertEqual(self.store.get(task)["state"], "succeeded")
        self.assertEqual(len(commands), 1)
        self.assertEqual(subprocess.check_output([*git, "rev-parse", "HEAD"], cwd=repo).decode().strip(), base)

    def test_unsupported_mode_parks_without_claim(self):
        self.order["agents"] = 1
        task = self.submit()["id"]
        def request(name, op, args, **kwargs):
            if op == "probe":
                return dict(self.samples[name])
            self.assertEqual(op, "verify-workspace")
            return dict(verified=False, reason="ordered persistence unavailable")
        self.routes.request = request
        report = self.engine.cycle()
        self.assertIn("ordered persistence", str(report["alerts"][task]))
        for _ in range(3):
            self.engine.cycle()
        view = intake.view(self.store, task=task)
        self.assertEqual(view["attempt_count"], 1)
        self.assertIn("ordered persistence", view["task"]["blocker"])
        self.assertGreater(view["task"]["retry_at"], time.time())
        self.assertEqual(self.store.get(task)["state"], "queued")
        self.assertFalse(self.store.rows("SELECT * FROM effect"))

    def test_persistent_requires_resume_support(self):
        catalog = dict(models=[dict(slug="sample", supported_reasoning_levels=[dict(effort="ultra"),
                             dict(effort="persistent")], additional_speed_tiers=["fast"])])
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, stdout=json.dumps(catalog)),
                subprocess.CompletedProcess([], 0, stdout="fast_mode stable true")]):
            with self.assertRaisesRegex(ValueError, "cannot resume"):
                rally_adapters.verify_support("fixture", self.order)

    def test_real_proof_selects_only_the_target_workers_declared_pools(self):
        path = Path(self.config["pool_cache"])
        cache = json.loads(path.read_text())
        self.config["default_harness"] = "pi"
        cache["pools"]["pool-b"] = dict(cache["pools"]["pool-a"], harness="pi",
                                        model="sample-b", provider="sample-provider")
        cache["best_models"] = {"pi": "sample-b", self.harness: "sample-2"}
        path.write_text(json.dumps(cache))
        job = orders.build(self.config, dict(project="sample", target="node-a", task="Disposable proof"))
        proof = orders.resolve(dict(job, proof=True), self.config, self.store.clock())
        self.assertEqual((proof["harness"], proof["model"]), (self.harness, "sample"))
        normal = orders.resolve(job, self.config, self.store.clock())
        self.assertEqual(normal["model"], "sample-b")
        self.config["nodes"]["node-a"]["pool"] = "missing"
        with self.assertRaisesRegex(ValueError, "no harness"):
            orders.resolve(dict(job, proof=True), self.config, self.store.clock())

    def test_current_default_is_pinned_even_when_better_pool_is_capped(self):
        path = Path(self.config["pool_cache"])
        cache = json.loads(path.read_text())
        cache["best_models"] = {self.harness: "sample-1.9"}
        cache["pools"]["pool-a"]["model"] = "sample-1.9"
        cache["pools"]["pool-b"] = dict(cache["pools"]["pool-a"], status="capped", model="sample-1.10")
        path.write_text(json.dumps(cache))
        task = intake.enqueue(self.store, self.config, dict(task="read", project="sample"))
        job = self.store.get(task)["job"]
        self.assertEqual((job["model"], job["effort"]), ("sample-1.10", "ultra"))
        del cache["pools"]["pool-b"]
        path.write_text(json.dumps(cache))
        self.engine.cycle()
        self.assertEqual(self.store.get(task)["job"]["model"], job["model"])
        self.assertFalse(self.store.history(task))

    def test_bad_packet_or_unverified_digest_cannot_be_staged(self):
        src = self.source / "inputs"
        src.mkdir()
        (src / "one").write_text("changed")
        (src / "READY").write_text("0" * 64 + "  one\n")
        with self.assertRaisesRegex(ValueError, "checksum"):
            packets.capture(src)
        (src / "redirect").symlink_to(src / "one")
        with self.assertRaisesRegex(ValueError, "links"):
            packets.capture(src)
        with self.assertRaisesRegex(ValueError, "corrupt"):
            packets.install("a"*32, "b"*64, b"{}")

    def test_report_ack_after_commit_with_lost_reply_and_overdue_alert(self):
        folder = self.source / "projects/rally/reports"
        folder.mkdir(parents=True)
        report = folder / "sample.md"
        report.write_text("private finding")
        os.utime(report, (1, 1))
        pending = reports.exchange(self.source, [])
        acks, issues = reports.register(self.store, "node-b", pending)
        self.assertTrue(issues)
        self.assertEqual(acks, reports.register(self.store, "node-b", pending)[0])
        self.assertEqual(len(self.store.rows("SELECT * FROM finding")), 1)
        self.assertFalse((folder / "sample.ack").exists())
        reports.exchange(self.source, acks)
        confirmed = reports.exchange(self.source, acks)
        self.assertEqual(reports.register(self.store, "node-b", confirmed), ([], []))
        self.assertTrue(self.store.rows("SELECT delivered FROM finding")[0]["delivered"])
        self.assertEqual(json.loads((folder / "sample.ack").read_text()), acks[0])
        self.assertEqual(report.read_text(), "private finding")

    def test_failed_upgrade_backs_off_without_admitting_stale_or_delaying_new_releases(self):
        old = dict(self.samples["node-a"], harness_versions={self.harness: "1.0.0"})
        samples = {"node-a": old}
        with patch.object(self.routes, "request", side_effect=RuntimeError("update failed")) as update, \
                patch.object(currency.time, "monotonic", return_value=0) as clock:
            for _ in range(3):
                result = currency.maintain(self.routes, samples)
                self.assertIn("60s", result["node-a"][self.harness])
                self.assertIn("stale", currency.rejection(self.harness, {}, old))
            update.assert_called_once()
            clock.return_value = 61
            self.assertIn("120s", currency.maintain(self.routes, samples)["node-a"][self.harness])
            old["harness_latest"] = {self.harness: "3.0.0"}
            self.assertIn("60s", currency.maintain(self.routes, samples)["node-a"][self.harness])
            self.assertEqual(update.call_count, 3)

    def test_stale_worker_updated_then_reprobed(self):
        sample = self.samples["node-a"]
        old = dict(sample, harness_versions={self.harness: "1.0.0"})
        self.assertIn("stale", currency.rejection(self.harness, {}, old))
        samples = {"node-a": old}
        with patch.object(self.routes, "request") as update, patch.object(self.routes, "sample", return_value=sample):
            result = currency.maintain(self.routes, samples)
            update.assert_called_once()
        self.assertEqual(result["node-a"][self.harness], "updated and reverified")
        self.assertIsNone(currency.rejection(self.harness, {}, samples["node-a"]))
