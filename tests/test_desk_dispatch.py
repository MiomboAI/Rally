"""Desk CLI, measured placement, recorded launches and an isolated two-worker drill."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.test_dispatcher import JOB, NODE, SAMPLE
from tools import dispatch
from tools.dispatcher import checkpoint, observations, proof, record, routes, wire
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store
from tools.rally_adapters import ADAPTERS


TOOL = Path(__file__).resolve().parents[1] / "tools" / "dispatch.py"
PROFILE = dict(JOB, targets={"host-a": "/home/operator/projects/sample/worktrees/sample+example"},
               owner="operator", purpose="fixture", authorization="fixture", retry_authorization="fixture",
               branch="example", harness=next(iter(ADAPTERS)), model="example", files=["progress"])
ROUTE = dict(NODE, helper=["fixture"], launch_helper=["guard"], launcher="/opt/tools/rally-run",
             capabilities={"codex": "codex"}, worker="worker.py")


class DeskTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = dict(state=str(self.root), desk_name="coordinator", lane_record=["record"],
                           nodes={"host-a": ROUTE, "host-b": ROUTE}, jobs={"fixture": PROFILE})
        self.store = Store(self.root / "state")
        self.addCleanup(self.store.db.close)

    def cli(self, *args):
        config = self.root / "config.json"
        config.write_text(json.dumps(self.config))
        p = subprocess.run([sys.executable, "-I", TOOL, "--config", config, *args],
                           text=True, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_cli(self):
        store = Store(self.root / "dispatcher.sqlite")
        self.addCleanup(store.db.close)
        task = store.submit(PROFILE)
        self.assertEqual(self.cli("queue")[0]["id"], task)
        self.assertEqual(self.cli("why", task)["state"], "queued")
        self.assertTrue(self.cli("cancel", task)["cancelled"])
        self.assertEqual(self.cli("status", task)["state"], "cancelled")
        self.assertEqual(len(self.cli("status")), 1)

    def test_automation_submits_directly_without_a_coordinator_store(self):
        path = self.root / "automations.json"
        registry = self.root / "peers.json"
        peers = dict(members={"host-a": "sample"})
        registry.write_text(json.dumps(peers))
        path.write_text(json.dumps(dict(rally_config=str(registry))))
        key = "a" * 32
        args = ["--config", str(path), "submit", "--task", "fixture", "--project", "sample",
                "--target", "host-a", "--fast", "--persistent", "--agents", "6", "--key", key]
        for reply, code in [(dict(id="sample"), 0), (dict(error="invalid"), 1), (dict(pending=True), 2)]:
            output = io.StringIO()
            with patch.object(dispatch.mesh, "Mesh") as mesh, patch.object(dispatch.os, "umask"), \
                    patch.object(dispatch.client, "send", return_value=reply) as send, \
                    redirect_stdout(output), redirect_stderr(io.StringIO()):
                self.assertEqual(dispatch.main(args), code)
            self.assertEqual(json.loads(output.getvalue()), reply)
            mesh.assert_called_once_with(peers)
            send.assert_called_once_with(mesh.return_value, Path.home(), key,
                                         dict(action="submit", task="fixture", project="sample",
                                              target="host-a", fast=True, persistent=True, agents=6))
        self.assertFalse((self.root / "dispatcher.sqlite").exists())

    def test_idle_automation_host_observes_without_running_worker_maintenance(self):
        with patch.object(dispatch, "desk_only"), patch.object(dispatch, "Routes") as routes_factory, \
                patch.object(dispatch, "Engine") as engine, patch.object(dispatch.hygiene, "collect", return_value={}):
            routes_factory.return_value.probe.return_value = {}
            report = dispatch.serve(self.config, self.store, self.root, once=True)
            routes_factory.return_value.probe.assert_called_once()
            self.assertEqual(report["harness_updates"], {})
            engine.return_value.cycle.assert_not_called()
            self.store.submit(PROFILE)
            engine.return_value.cycle.return_value = {"samples": {}}
            dispatch.serve(self.config, self.store, self.root, once=True)
            engine.return_value.cycle.assert_called_once()

    def test_reject_missing_authority_or_invalid_profile(self):
        for change in [dict(retry_authorization=None), dict(effort="invalid"),
                       dict(harness="other"), dict(targets={"host-a": "/outside"}),
                       dict(resume_id="id"), dict(heavy=None)]:
            with self.assertRaises(ValueError):
                routes.check_job(dict(PROFILE, **change))

    def test_resume_is_native_local_interactive_and_recorded(self):
        job = dict(PROFILE, resume_id="fixture-id", replayable=False, profile="fixture")
        self.config["jobs"]["fixture"] = job
        attempt = dict(machine="host-a", generation=2, run="a" * 32, session="sample-job", mib=512)
        with self.subTest("sidecar projection"):
            argv = record.command(ROUTE, job, attempt, False)
            command = record.sidecar(self.config, job, attempt, argv)
            self.assertEqual(command[:2], ["record", "launch"])
            self.assertEqual(command[-4:-1], ["--sidecar", "--", "guard"])
            line = shlex.split(command[-1])
            self.assertEqual(line[0], ROUTE["launcher"])
            self.assertIn("--tmux", line)
            self.assertIn("model_reasoning_effort=ultra", line)
            self.assertNotIn("features.fast_mode=false", line)
            self.assertEqual(line[-4:], ["resume", "fixture-id", "--", "fixture"])

    def test_run_protocol_and_truncation(self):
        node = dict(ROUTE, protocol="run")
        for response in [b"RC=0\nSTDOUT:\n{}\n__END__", rb"RC=0\nSTDOUT:\n{}\n__END__"]:
            with patch.object(wire, "invoke", return_value=response):
                self.assertEqual(wire.remote(node, "probe"), {})
        for response in [b"RC=1\nSTDOUT:\n{}\n__END__", b"RC=0\nSTDOUT:\n{}"]:
            with patch.object(wire, "invoke", return_value=response), self.assertRaises(ValueError):
                wire.remote(node, "probe")
        with self.assertRaises(KeyError):
            wire.remote(node, "restore", data=b"private")

    def test_uncertain_launch_held_across_restart(self):
        task = self.store.submit(dict(PROFILE, profile="fixture"))
        self.store.clock = lambda: 101
        self.store.db.execute("UPDATE task SET due=100")
        adapter = routes.Routes(self.config)
        engine = Engine(self.store, adapter, self.root)
        samples = {"host-a": dict(SAMPLE, harness_versions={"codex": "2.0"}, harness_latest={"codex": "2.0"}, capabilities={"codex": True},
                                  pool=dict(SAMPLE["pool"], harness="codex", model="example", until=200))}
        with patch.object(adapter, "probe", return_value=samples), \
                patch.object(adapter, "prepare"), patch.object(adapter, "launch", side_effect=OSError) as launch, \
                patch.object(adapter, "request", return_value={"unknown": "absent"}):
            self.assertTrue(engine.cycle()["errors"])
            reopened = Store(self.root / "state")
            try:
                self.assertTrue(Engine(reopened, adapter, self.root).cycle()["errors"])
                self.assertEqual(reopened.get(task)["state"], "running")
                launch.assert_called_once()
            finally:
                reopened.db.close()

    def test_wire_captures_stderr(self):
        with self.assertRaisesRegex(RuntimeError, "rc=125: rally-run: refusing to launch.*wrong branch"):
            wire.invoke([sys.executable, "-c",
                         "import sys; print('rally-run: refusing to launch: wrong branch', file=sys.stderr); sys.exit(125)"])
        node = dict(ROUTE, protocol="run")
        response = b"RC=125\nSTDOUT:\nSTDERR:\nrally-run: refusing: wrong branch\n__END__"
        with patch.object(wire, "invoke", return_value=response), \
                self.assertRaisesRegex(ValueError, "rc=125.*wrong branch"):
            wire.remote(node, "probe")
        response = b"READY\nRC=1\nSTDERR:\nKeyError: 'worker'\n__END__\n"
        with patch.object(wire, "invoke", return_value=response), \
                self.assertRaisesRegex(ValueError, "rc=1: KeyError"):
            wire.remote(node, "probe")

    def _attempt(self, *, forwarded=False, started=100):
        task = self.store.submit(dict(PROFILE, profile="fixture"))
        self.store.clock = lambda: started + 1000
        self.store.db.execute("UPDATE task SET due=0,state='running',generation=1 WHERE id=?", (task,))
        run = "b" * 32
        self.store.db.execute(
            "INSERT INTO attempt(task,generation,machine,pool,session,run,mib,started) "
            "VALUES(?,1,'host-a','pool-a','sample-123456789abc-g1',?,512,?)", (task, run, started))
        self.store.db.execute("INSERT INTO effect VALUES(?, 'launch/1', 1, 'pending', NULL)", (task,))
        if forwarded:
            self.store.db.execute("INSERT INTO projection VALUES(?, 'digest', ?)", (run, started))
            self.store.db.execute("INSERT INTO forwarded VALUES(?, ?)", (run, started))
        return task, self.store.history(task)[0]

    def test_cancelled_never_started_attempt_retires(self):
        task, attempt = self._attempt(forwarded=True)
        self.store.cancel(task)
        adapter = routes.Routes(self.config)
        adapter.request = lambda name, op, args=None, **kw: dict(
            run=attempt["run"], unknown="no worker evidence",
            admitted=False, entered=False, session_present=False)
        Engine(self.store, adapter, self.root).observe(attempt)
        row = self.store.history(task)[0]
        self.assertIsNotNone(row["finished"])
        self.assertEqual(row["failure"], "cancelled")
        self.assertFalse(self.store.active())

    def test_claimed_launch_failure_finishes_not_held(self):
        task, attempt = self._attempt(forwarded=True)
        adapter = routes.Routes(self.config)
        adapter.request = lambda name, op, args=None, **kw: dict(
            run=attempt["run"], unknown="no worker evidence",
            admitted=False, entered=False, session_present=False)
        Engine(self.store, adapter, self.root).observe(attempt)
        self.assertEqual(self.store.get(task)["state"], "failed")
        self.assertEqual(self.store.history(task)[0]["failure"], "launch")

    def test_entered_cancelled_attempt_stays_reserved(self):
        task, attempt = self._attempt(forwarded=True)
        self.store.cancel(task)
        adapter = routes.Routes(self.config)
        adapter.request = lambda name, op, args=None, **kw: dict(
            run=attempt["run"], unknown="no worker evidence",
            admitted=True, entered=True, session_present=True)
        with self.assertRaises(ValueError):
            Engine(self.store, adapter, self.root).observe(attempt)
        self.assertTrue(self.store.active())

    def test_same_host_drill_refused(self):
        with self.assertRaises(ValueError):
            proof.rehearse(self.config, self.root, "host-a", "host-a")

    def test_two_worker_rehearsal(self):
        # Only the transport and worker life cycle are simulated. Use real private
        # Git refs, desk verification, SQLite, retry selection and result fencing.
        workers = {}
        for name in self.config["nodes"]:
            folder = self.root / name
            folder.mkdir()
            checkpoint.git(folder, "init", "-q")
            workers[name] = folder
        statuses = {}

        def request(adapter, name, op, args=None, **kwargs):
            repo = workers[name]
            if op == "probe":
                return dict(SAMPLE, at=time.time(), worker=name, local_free=2)
            task = args["task"]
            if op == "proof-start":
                if args["restored"]:
                    progress = (repo / "input/progress").read_text()
                    self.assertEqual(progress, "41")
                (repo / "progress").write_text("42" if args["restored"] else "41")
                statuses[name] = dict(run=args["run"], worker=name, counter=(repo / "progress").read_text(),
                                      cgroup="fixture", code=0, limits={"memory.max": 1},
                                      ended=True if args["restored"] else None)
                return {}
            if op == "proof-status":
                return statuses[name]
            if op == "proof-snapshot":
                return dict(oid=checkpoint.snapshot(repo, repo, task, ["progress"]))
            if op == "proof-export":
                return checkpoint.export(repo, task, args["oid"])
            if op == "proof-restore":
                checkpoint.restore(repo / "vault", repo / "input", task, args["oid"],
                                   ["progress"], kwargs["data"])
                return {"restored": args["oid"]}
            if op == "proof-kill":
                statuses[name].update(ended=True, failure="lost", code=-9)
                return {"signal": "KILL"}
            self.fail(op)

        with patch.object(routes.Routes, "request", request):
            result = proof.rehearse(self.config, self.root, "host-a", "host-b")
        events = json.loads(Path(result["evidence"]).read_text())
        self.assertEqual(events[-1]["output"], 42)
        self.assertEqual(result["accepted"], 1)
        self.assertFalse(result["late_accepted"])

    def test_expiry_needs_exact_positive_provenance(self):
        entry = dict(machine="host-a", session="sample-lane", created=1, identity="instance")
        old = 14 * 86400 + 1
        for creator in ("user", None, "unknown"):
            self.assertEqual(observations.expiry(entry, dict(entry, creator=creator), old), "protected")
        owned = dict(entry, creator="coordinator")
        self.assertEqual(observations.expiry(entry, dict(owned, identity="reused"), old), "protected")
        self.assertEqual(observations.expiry(entry, owned, old - 1), "protected")
        self.assertEqual(observations.expiry(entry, owned, old), "review")
        self.assertEqual(observations.expiry(entry, dict(owned, review_days=5), old - 1), "review")
        for value in (30, -1, True, "5", 0):
            self.assertEqual(observations.expiry(entry, dict(owned, review_days=value), old), "protected")
