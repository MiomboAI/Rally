"""Post-launch mode evidence in private fixtures. No live harnesses."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tests.conformance_fixture import deployment
from tools import rally_adapters
from tools.dispatcher import intake, orders, permit, scope
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store


SETTINGS = dict(harness="codex", model="sample", effort="ultra", persistent=True, fast=True)


class SessionIndexTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.home / "projects/sample/worktrees/example"
        self.work.mkdir(parents=True)
        (self.work / ".git").touch()
        self.request = dict(settings=SETTINGS, workspace=str(self.work))
        self.index = self.home / ".codex"
        self.rollout = self.index / "sessions/record.jsonl"
        self.rollout.parent.mkdir(parents=True)
        self.rollout.write_bytes(b"record")
        self.db = sqlite3.connect(self.index / "state_10.sqlite", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE threads(id, cwd, source, created_at_ms, updated_at_ms,
                        archived, model, reasoning_effort, rollout_path)""")
        self.db.execute("""INSERT INTO threads VALUES('example-thread',?,'cli',12000,13500,0,
                        'sample','ultra',?)""", (str(self.work), str(self.rollout)))

    def saved(self, since=11.99, **kwargs):
        return rally_adapters.saved_thread(self.home, self.request | kwargs, since)

    def test_one_current_interactive_thread_with_nonempty_session_data(self):
        self.assertEqual(self.saved(), dict(id="example-thread", model="sample", effort="ultra"))
        self.assertIsNone(self.saved(12.01))
        self.assertEqual(self.saved(13, resume_id="example-thread")["id"], "example-thread")
        self.assertIsNone(self.saved(13.51, resume_id="example-thread"))
        self.assertIsNone(self.saved(13, resume_id="other"))
        self.assertIsNone(self.saved(settings=dict(SETTINGS, effort="high")))
        self.assertIsNone(self.saved(settings=dict(SETTINGS, model="other")))
        self.rollout.write_bytes(b"")
        self.assertIsNone(self.saved())

    def test_stale_redirected_archived_and_ambiguous_records_are_not_evidence(self):
        link = self.rollout.with_name("link.jsonl")
        link.symlink_to(self.rollout)
        for field, value in (("archived", 1), ("source", "other"), ("cwd", "other"),
                             ("rollout_path", str(link))):
            with self.subTest(field=field):
                self.db.execute(f"UPDATE threads SET {field}=?", (value,))
                self.assertIsNone(self.saved())
                self.db.execute(f"UPDATE threads SET {field}=?", (dict(
                    archived=0, source="cli", cwd=str(self.work), rollout_path=str(self.rollout))[field],))
        self.db.execute("INSERT INTO threads SELECT * FROM threads")
        self.assertIsNone(self.saved())
        self.db.execute("DELETE FROM threads WHERE rowid=2")
        (self.index / "state_11.sqlite").touch()
        self.assertIsNone(self.saved())

    def test_fast_capability_readback_must_match(self):
        model = dict(slug="sample", supported_reasoning_levels=[dict(effort="ultra")],
                     additional_speed_tiers=["fast"])
        for value in ("true", "false"):
            with patch.object(subprocess, "run", side_effect=[
                    Mock(stdout=json.dumps(dict(models=[model]))), Mock(stdout="SESSION_ID"),
                    Mock(stdout="fast_mode stable " + value)]) as probe:
                if value == "true":
                    rally_adapters.verify_support("example", SETTINGS)
                else:
                    with self.assertRaisesRegex(ValueError, "fast mode differs"):
                        rally_adapters.verify_support("example", SETTINGS)
                self.assertIn("service_tier=fast", probe.call_args.args[0])
                self.assertIn("features.fast_mode=true", probe.call_args.args[0])

    def test_unspecified_harness_must_support_the_requested_modes(self):
        from tools.dispatcher import orders
        self.assertEqual(orders.compatible_harnesses(dict(persistent=True, fast=True)), {"codex"})
        with self.assertRaisesRegex(ValueError, "persistence cannot be verified"):
            orders.validate(dict(task="review", harness="claude-code", persistent=True))

    def test_unsupported_persistence_refused_before_launch(self):
        for harness in ("pi", "claude-code"):
            with self.assertRaisesRegex(ValueError, "persistence cannot be verified"):
                rally_adapters.dispatch_command(dict(harness=harness, model="sample", persistent=True))


class ExecutionTests(unittest.TestCase):
    def test_receipt_must_match_actual_sandbox_scope(self):
        request = dict(settings=SETTINGS, version="example", scope="read-only", input_digest=None)
        argv = ["--scope", "worktree", "--", *rally_adapters.dispatch_command(SETTINGS), "--", "private"]
        with self.assertRaisesRegex(ValueError, "confinement differs"):
            permit.verification(request, argv)

    @unittest.skipUnless(sys.platform.startswith("linux"), "uses child process metadata on Linux")
    def test_exec_evidence_requires_the_exact_final_child_arguments(self):
        run = "a" * 32
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        cg = root / scope.unit(run)
        cg.mkdir()
        for k, v in scope.limits(512).items():
            (cg / k).write_text(str(v))
        self.enterContext(patch.object(scope, "group", return_value=cg))
        self.enterContext(patch.object(scope, "metrics", return_value={}))
        for changed in (True, False):
            directory = root / str(changed)
            directory.mkdir()
            script = "import os,sys; args=sys.argv[4:]; "
            if changed:
                script += "args[-1]='changed'; "
            script += "os.execv(args[0], args)"
            argv = [sys.executable, "-I", "-c", script, "--scope", "worktree", "--",
                    sys.executable, "-I", "-c", "import time; time.sleep(0.2)", "--", "private"]
            self.assertEqual(scope.inside(directory, run, 512, argv), 0)
            receipt = directory / "execution.json"
            if changed:
                self.assertFalse(receipt.exists())
            else:
                self.assertEqual(json.loads(receipt.read_text()), dict(run=run, exec_verified=True))


class VerificationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(root / "store")
        self.addCleanup(self.store.db.close)
        self.config, samples = deployment(root)
        order = dict(SETTINGS, project="sample", task="example", target="node-a")
        self.task = intake.enqueue(self.store, self.config, order, source="node-b")
        nodes = self.config["nodes"]
        job = orders.destinations(self.store.get(self.task)["job"], nodes, samples)
        self.store.plan(self.task, job)
        self.attempt = self.store.reserve(self.task, nodes, samples)
        self.run = self.attempt["run"]
        self.assertTrue(self.store.claim(self.attempt, "launch/1"))
        self.assertTrue(self.store.publish(self.attempt, "digest", {}))
        self.store.db.execute("INSERT INTO forwarded VALUES (?,?)", (self.run, time.time()))
        verification = dict(scope="worktree", settings=SETTINGS, input_digest=None, version="2.0.0")
        self.status = dict(run=self.run, entered=True, admitted=True, unit=scope.unit(self.run),
                           cgroup="/" + scope.unit(self.run), limits=scope.limits(job["mib"]), exec_verified=True,
                           verification=verification, saved=dict(id="example-thread", model="sample", effort="ultra"))
        adapter = Mock()
        adapter.request.return_value = self.status
        self.engine = Engine(self.store, adapter, root)

    def query(self, source, project=""):
        message = dict(at=time.time(), body=dict(action="status", task=self.task))
        return intake.respond(self.store, self.config, source, project, "a" * 32, message)

    def test_recovered_session_is_private_and_durable(self):
        session = self.status.pop("saved")
        alerts = self.engine.observe_active({}, lambda: None)
        self.assertIn("no saved session", alerts[self.task]["blocker"])
        self.assertIsNone(self.store.resume(self.task))
        self.status["saved"] = session
        self.engine.observe(self.attempt)
        origin = self.query("node-b")
        self.assertTrue(origin["task"]["verification"]["confined"])
        self.assertTrue(origin["task"]["verification"]["resumable"])
        self.assertEqual(origin["resume"]["resume_id"], session["id"])
        self.assertEqual(origin["resume"]["worktree"], "order-" + self.task)
        self.assertNotIn("example-thread", json.dumps(self.query("node-a")))
        self.assertNotIn("resume", self.query("node-b", "other"))
        self.status.update(ended=time.time(), code=0)
        self.engine.observe(self.attempt)
        self.assertEqual(self.store.get(self.task)["state"], "succeeded")
        self.assertEqual(self.store.resume(self.task), origin["resume"])

    def test_missing_execution_evidence_fails_closed_without_relaunch(self):
        self.status["exec_verified"] = False
        self.engine.observe_active({}, lambda: None)
        self.assertIn("not observed", self.query("node-b")["task"]["blocker"])
        self.status.update(ended=time.time(), code=0)
        self.engine.observe(self.attempt)
        self.assertEqual(self.store.get(self.task)["state"], "failed")
        self.assertIn("not observed", self.query("node-b")["task"]["blocker"])
        self.assertIsNone(self.store.resume(self.task))
        self.assertEqual(len(self.store.history(self.task)), 1)

    def test_mismatched_saved_effort_withholds_success(self):
        self.status["saved"]["effort"] = "medium"
        self.status.update(ended=time.time(), code=0)
        self.engine.observe(self.attempt)
        self.assertEqual(self.store.get(self.task)["state"], "failed")
        self.assertIn("effort differs", self.query("node-b")["task"]["blocker"])
        self.assertIsNone(self.store.resume(self.task))
