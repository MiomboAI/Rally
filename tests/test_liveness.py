"""Observer loss using a synthetic cgroup tree and isolated SQLite store."""
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.dispatcher import peer, scope, worker
from tools.dispatcher.engine import Engine, LAUNCH_GRACE, Unverified
from tools.dispatcher.store import Store


class Liveness(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(scope, "STATE", root))
        self.enterContext(patch.object(scope, "CGROUPS", root / "groups"))
        self.sessions = self.enterContext(patch.object(worker.observations, "sessions", return_value=[]))
        self.show = self.enterContext(patch.object(scope.subprocess, "run", side_effect=AssertionError))
        self.store = Store(root / "db", clock=lambda: 500)
        self.addCleanup(self.store.db.close)
        self.run = "b" * 32
        self.task = self.store.submit(dict(order_id="a" * 32, targets={}, proof=True,
                                           replayable=False, resume_id="saved"))
        self.store.db.execute("UPDATE task SET state='running',generation=1")
        self.store.db.execute("""INSERT INTO attempt(task,generation,machine,pool,session,run,mib,started)
                              VALUES(?,1,'node-a','pool-a','sample-session',?,256,100)""",
                              (self.task, self.run))
        self.attempt, = self.store.active()
        self.store.claim(self.attempt, "launch/1")
        self.engine = Engine(self.store, SimpleNamespace(request=self.request), root)
        self.group = scope.CGROUPS / "app.slice" / scope.unit(self.run)
        self.group.mkdir(parents=True)
        self.events = self.group / "cgroup.events"
        self.controllers = scope.CGROUPS / "cgroup.controllers"
        self.controllers.touch()
        self.path = root / self.run / "status.json"
        self.path.parent.mkdir()
        self.write()

    def write(self, **changes):
        record = dict(run=self.run, unit=scope.unit(self.run), cgroup=str(self.group), observed=200,
                      answer=42, code=0)
        self.path.write_text(json.dumps(record | changes))

    def request(self, machine, operation, args):
        return worker.execute(operation, args)

    def observe(self):
        self.engine.observe(self.attempt)

    def held(self):
        with self.assertRaises(Unverified):
            self.observe()
        self.assertTrue(self.store.active())
        self.assertFalse(self.store.queue())

    def test_absence_after_reboot_is_terminal_even_with_a_resume_id_and_proof_answer(self):
        self.store.acknowledge(self.attempt, "launch/1", self.run)
        self.group.rmdir()
        self.observe()
        task = self.store.get(self.task)
        self.assertEqual(task["state"], "failed")
        self.assertIsNone(task["result"])
        self.assertIn("without an exit receipt", task["why"]["blocker"])
        self.assertFalse(self.store.active() or self.store.queue())
        attempt, = self.store.history(self.task)
        self.assertEqual(attempt["failure"], "missing exit")
        self.assertIs(json.loads(attempt["evidence"])["scope_populated"], False)

    def test_missing_exit_with_uncertain_launch_releases_capacity_but_holds_effect(self):
        self.events.write_text("populated 0\nfrozen 0\n")
        self.observe()
        self.assertEqual(self.store.get(self.task)["state"], "held")
        self.assertFalse(self.store.active() or self.store.queue())

    def test_unknown_and_recent_observations_do_not_prove_exit(self):
        self.held()  # Group exists without events.
        for malformed in ("", "frozen 0", "populated ?", "populated 0\npopulated 1"):
            self.events.write_text(malformed)
            self.held()
        self.events.write_text("populated 0")
        self.write(observed=500 - LAUNCH_GRACE)
        self.held()
        self.write()
        self.sessions.side_effect = ValueError("tmux inaccessible")
        self.held()
        self.sessions.side_effect = None
        self.sessions.return_value = ["sample-session"]
        self.held()
        self.sessions.return_value = []
        self.write(cgroup=str(self.group.parent / "another.scope"))
        self.held()
        self.write()
        self.events.unlink()
        self.group.rmdir()
        self.controllers.unlink()
        self.held()

    def test_detached_descendants_keep_cancelled_and_running_reservations(self):
        self.events.write_text("populated 1\n")
        self.held()
        self.store.cancel(self.task)
        self.held()
        self.write(ended=300)
        self.held()
        self.write()
        self.events.write_text("populated 0\n")
        self.observe()
        self.assertFalse(self.store.active())
        self.assertEqual(self.store.get(self.task)["state"], "cancelled")

    def test_local_live_cancellation_skips_spawn_but_only_full_evidence_releases(self):
        local = peer.LocalRoutes.__new__(peer.LocalRoutes)
        local.name, local.nodes = "node-a", {"node-a": {"os": "Linux"}}
        self.engine.routes = local
        self.events.write_text("populated 1")
        (self.path.parent / "execution.json").write_text(json.dumps(dict(run=self.run, exec_verified=True)))
        with patch.object(local, "request", side_effect=self.request) as full:
            self.held()  # Running work must always use the ordinary status check.
            self.assertEqual(full.call_count, 1)
            self.store.cancel(self.task)
            self.observe()
            self.assertTrue(self.store.active())
            self.assertEqual(full.call_count, 1)
            self.assertEqual(self.sessions.call_count, 1)
            self.events.write_text("populated ?")
            self.held()
            self.assertEqual(full.call_count, 2)
            self.events.write_text("populated 1")
            self.write(ended=300)
            self.held()
            self.assertEqual(full.call_count, 3)
            self.events.write_text("populated 0")
            self.observe()
            self.assertEqual(full.call_count, 4)
            self.assertFalse(self.store.active())
            self.assertEqual(self.store.get(self.task)["state"], "cancelled")

    def test_live_shortcut_never_uses_wrong_or_uncertain_worker_evidence(self):
        local = peer.LocalRoutes.__new__(peer.LocalRoutes)
        local.name, local.nodes = "node-a", {"node-a": {"os": "Linux"}}
        self.events.write_text("populated 1")
        self.assertFalse(local.holds_cancelled(self.attempt))  # No execution receipt.
        (self.path.parent / "execution.json").write_text(json.dumps(dict(run=self.run, exec_verified=True)))
        self.assertTrue(local.holds_cancelled(self.attempt))
        self.assertFalse(local.holds_cancelled(dict(self.attempt, machine="node-b")))
        local.nodes["node-a"]["os"] = "Darwin"
        self.assertFalse(local.holds_cancelled(self.attempt))
        local.nodes["node-a"]["os"] = "Linux"
        self.path.write_text("{invalid")
        self.assertFalse(local.holds_cancelled(self.attempt))
        self.write(unit=scope.unit("c" * 32))
        self.assertFalse(local.holds_cancelled(self.attempt))

    def test_no_recorded_cgroup_requires_manager_evidence_and_grace(self):
        self.write(cgroup=None, started=490)
        self.show.side_effect = OSError("manager unreachable")
        self.held()
        self.show.side_effect = None
        self.show.return_value = subprocess.CompletedProcess([], 0, "LoadState=not-found\nActiveState=inactive")
        self.held()
        self.write(cgroup=None, started=100)
        self.show.return_value = subprocess.CompletedProcess([], 0, "LoadState=loaded\nActiveState=activating")
        self.held()
        self.show.return_value = subprocess.CompletedProcess([], 0, "LoadState=not-found\nActiveState=inactive")
        self.observe()
        self.assertFalse(self.store.active() or self.store.queue())
