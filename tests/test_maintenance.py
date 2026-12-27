"""Exercise the private maintenance view with disposable Git and dispatcher state."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tests.conformance_fixture import local_reply
from tools.dispatcher import hygiene, inventory, maintenance, observations, sync, sync_proof, worker
from tools.dispatcher.routes import Routes
from tools.dispatcher.store import Store


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "projects"
        self.repo = self.root / "sample"
        self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("commit", "--allow-empty", "-qm", "base")
        self.git("remote", "add", "origin", "https://git.example.invalid/example/sample-repo.git")
        self.tree = self.repo / "worktrees/sample-a"
        self.git("worktree", "add", "-qd", self.tree)
        self.node = dict(ttl=60, os=platform.system())
        self.store = Store(self.home / "state.sqlite")
        self.addCleanup(self.store.db.close)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, "-c", "user.name=operator",
                                        "-c", "user.email=operator@example.invalid", *args], text=True)

    def report(self):
        data = inventory.projects(self.root, {}, observations.output, plan=True)
        passed, summary = hygiene.project_status(data, self.node, time.time(), [str(self.tree)])
        return dict(data, summary=dict(projects=summary, home={}), passed=passed)

    def test_migration_plan_lists_dependencies_and_never_moves_or_repairs(self):
        self.git("worktree", "lock", self.tree)
        self.tree.rename(self.tree.with_name("kept"))
        before = self.git("worktree", "list", "--porcelain")
        job = dict(project="sample", purpose="private contents", targets={"node-a": str(self.tree)})
        config = dict(nodes={"node-a": self.node}, jobs={"sample": job})
        self.store.submit(job)
        writes = self.store.db.total_changes
        plan = maintenance.collect(config, {"node-a": self.report()}, self.store)["node-a"]
        item, = plan["projects"]
        self.assertEqual(item["candidate"], "sample/sample-repo")
        self.assertIn("reserved project", item["holds"])
        self.assertEqual(item["reservations"], ["queued"])
        self.assertEqual(item["targets"], [str(self.tree)])
        self.assertIn("locked worktree", item["holds"])
        review, = item["review"]
        self.assertIn("missing", review["reasons"])
        self.assertEqual(review["repository"], "sample")
        self.assertNotIn("private contents", json.dumps(plan))
        self.assertNotIn("git.example.invalid", json.dumps(plan))
        self.assertEqual(self.store.db.total_changes, writes)
        self.assertEqual(self.git("worktree", "list", "--porcelain"), before)
        self.assertTrue(self.tree.with_name("kept").is_dir())

    def test_draining_even_after_completion_is_reserved(self):
        task = self.store.submit(dict(project="sample", targets={"node-a": str(self.tree)}))
        self.store.db.execute("UPDATE task SET state='succeeded' WHERE id=?", (task,))
        self.store.db.execute("INSERT INTO attempt(task,run,generation,machine) VALUES(?,?,1,?)",
                              (task, "sample-run", "node-a"))
        self.store.db.execute("INSERT INTO draining VALUES('sample-run')")
        self.assertEqual(maintenance.reservations(self.store)["node-a", "sample"], {"draining"})

    def test_destination_conflicts_and_unrecognized_origin(self):
        (self.repo / "sample-repo").symlink_to(self.home / "absent")
        row, = self.report()["repositories"]
        self.assertEqual(row["hold"], "destination occupied")
        self.assertNotIn("candidate", row)
        self.git("remote", "set-url", "origin", "https://example.invalid/private/example.git?query=private")
        report = self.report()
        self.assertNotIn("example.invalid", json.dumps(report))
        self.assertEqual(report["repositories"][0]["hold"], "verify repository name")

    def test_normal_inventory_omits_remote_lookup_and_missing_origin_is_a_hold(self):
        read = Mock(wraps=observations.output)
        observation = inventory.projects(self.root, {}, read)
        self.assertEqual(read.call_count, 1)
        self.assertNotIn("candidate", observation["repositories"][0])
        self.git("remote", "remove", "origin")
        report = self.report()
        self.assertEqual(report["repositories"][0]["hold"], "verify repository name")
        self.assertFalse(report["errors"])

    def test_ssh_origin_drops_authority_and_preserves_case(self):
        self.git("remote", "set-url", "origin", "git@git.example.invalid:example/Sample-App.git")
        report = self.report()
        self.assertNotIn("git.example.invalid", json.dumps(report))
        self.assertEqual(report["repositories"][0]["candidate"], "sample/Sample-App")

    def test_partial_data_and_desktop_never_suggest_safe_changes(self):
        (self.root / "unknown").symlink_to(self.home / "absent")
        report = self.report()
        plan = maintenance.plan(report, self.node, [], {})
        self.assertEqual(plan["status"], "partial")
        self.assertIn("incomplete inventory", plan["projects"][0]["holds"])
        plan = maintenance.plan(report, dict(os="Darwin"), [], {})
        self.assertEqual(plan["projects"], [])
        self.assertTrue(plan["protected"])
        plan = maintenance.plan({"passed": False, "error": "offline"}, self.node, [], {})
        self.assertEqual(plan["status"], "unknown")
        self.assertEqual(plan["error"], "offline")

    def test_missing_worktree_marker_and_false_ownership_fail(self):
        (self.tree / ".git").rename(self.tree / "saved")
        report = self.report()
        self.assertTrue(report["worktrees"][0]["invalid_marker"])
        self.assertEqual(report["summary"]["projects"]["review"], 1)
        report["worktrees"][0]["repository"] = "different/repo"
        passed, detail = hygiene.project_status(report, self.node, time.time())
        self.assertFalse(passed)
        self.assertIn("ownership", detail["reason"])

    def test_wrong_project_cannot_satisfy_target_even_when_totals_match(self):
        report = self.report()
        report["repositories"][0]["path"] = "other/repo"
        report["misplaced"] = []
        report["worktrees"][0]["repository"] = "other/repo"
        passed, detail = hygiene.project_status(report, self.node, time.time(), [str(self.tree)])
        self.assertFalse(passed)
        self.assertEqual(detail["unregistered_targets"], 1)

    def test_physical_target_matches_logical_volume(self):
        report = self.report()
        logical = "/home/operator/projects/sample/worktrees/sample-a"
        node = dict(filesystem={"mounts": {"sample": str(self.repo)}})
        self.assertEqual(hygiene.absent_targets(report, node, [logical]), [])

    def test_cli_plan_is_private_and_lists_every_node(self):
        desk = self.home / "workspace/rally"
        desk.mkdir(parents=True)
        path = desk / "dispatcher.json"
        report = self.report()
        report.pop("summary")
        report.update(worker="node-a", os="Linux", cache_kib=0, sessions=[],
                      home=inventory.home(self.home, {}))
        nodes = {name: dict(ttl=60, os="Linux", worker="/example/worker.py", helper=local_reply(report)) for name in ("node-a", "node-b")}
        path.write_text(json.dumps(dict(desk_root=str(desk), state=str(desk), desk_name=platform.node(),
                                        nodes=nodes, jobs={})))
        entry = Path(__file__).resolve().parents[1] / "tools/dispatch.py"
        cmd = [sys.executable, "-I", "-B", entry, "--config", path, "hygiene", "--plan"]
        result = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))
        self.assertEqual(result.returncode, 1, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual(rows["node-a"]["projects"][0]["candidate"], "sample/sample-repo")
        self.assertEqual(rows["node-b"]["status"], "unknown")
        self.assertFalse(rows["node-a"]["passed"])


class DesktopTests(unittest.TestCase):
    def test_worker_and_transport_refuse_session_and_unmanaged_operations(self):
        adapter = Routes(dict(nodes={"node-b": dict(os="Darwin")}))
        with patch.object(platform, "system", return_value="Darwin"), \
                patch("tools.dispatcher.routes.remote") as remote:
            for operation in ("prepare", "verify", "proof-kill", "snapshot", "restore", "other"):
                with self.subTest(operation=operation):
                    with self.assertRaisesRegex(ValueError, "outside desktop"):
                        adapter.request("node-b", operation)
                    with self.assertRaisesRegex(ValueError, "outside desktop"):
                        worker.execute(operation, {})
            remote.assert_not_called()

    def test_additions_preserve_existing_sessions_and_links(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(platform, "system", return_value="Darwin"), \
                patch.object(observations, "sessions", return_value=["kept"]), \
                patch.object(observations, "memory_mib", return_value=2048):
            home = Path(directory).resolve()
            views = sync_proof.fixture(home)
            log = home / "sample-b/session.log"
            log.write_text("keep")
            existing = home / "sample-b/skills/demo"
            existing.symlink_to(home / "unavailable")
            originals = {p: p.lstat().st_ino for p in home.rglob("*")}
            node = dict(worker_name=platform.node(), os="Darwin", sync=views, ttl=90)
            routes = Routes(dict(nodes={"node-b": node}))
            store = Store(":memory:")
            self.addCleanup(store.db.close)

            def local(node, operation, args, **kwargs):
                return worker.execute(operation, args)

            with patch.object(Path, "home", return_value=home), \
                    patch("tools.dispatcher.routes.remote", side_effect=local):
                sample = routes.sample("node-b")
                self.assertEqual(sample["registration_policy"], "add-missing")
                self.assertEqual(sample["session_policy"], "protect-all")
                self.assertEqual(sample["sessions"], ["kept"])
                result = sync.reconcile(store, routes, {"node-b": sample})["node-b"]
                self.assertEqual(result["state"], "succeeded")
                self.assertEqual(result["actions"], {"sample-a": ["mcp", "skill/demo"]})
                self.assertIn("sample-b", result["review"])
                self.assertTrue((home / "sample-a/skills/demo").is_symlink())
                self.assertTrue((home / "sample-a/config.json").is_symlink())
                again = sync.reconcile(store, routes, {"node-b": routes.sample("node-b")})
                self.assertEqual(again["node-b"]["state"], "review")
                self.assertEqual(len(sync.history(store)), 1)
            self.assertEqual(log.read_text(), "keep")
            self.assertEqual(existing.readlink(), home / "unavailable")
            self.assertEqual(originals, {p: p.lstat().st_ino for p in originals})

    def test_aged_entry_is_protected_even_with_matching_registration(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(platform, "system", return_value="Darwin"), \
                patch.object(observations, "sessions", return_value=["example"]), \
                patch.object(observations, "output", side_effect=AssertionError("cache scan")):
            root = Path(directory) / "projects"
            root.mkdir()
            sample = observations.hygiene(root)
            self.assertIsNone(sample["cache_kib"])
            self.assertEqual(sample["session_policy"], "protect-all")
            entry, = sample["sessions"]
            entry.update(identity="example", created=1, machine=platform.node())
            adapter = Mock(nodes={"node-b": dict(os="Darwin", worker_name=platform.node(), ttl=90)},
                           config={"registrations": {"example": dict(entry, creator="coordinator")}})
            adapter.request.return_value = sample
            result = hygiene.collect(adapter)["node-b"]
            self.assertTrue(result["passed"])
            self.assertEqual(result["sessions"][0]["expiry"], "protected")
            sample.pop("session_policy")
            self.assertFalse(hygiene.collect(adapter)["node-b"]["passed"])

    def test_unconfirmed_desktop_never_sends_even_with_a_queued_repair(self):
        store = Store(":memory:")
        self.addCleanup(store.db.close)
        view = {"example": {}}
        adapter = Mock(nodes={"node-b": dict(os="Darwin", sync=view, ttl=90)})
        sync.history(store)
        sync.enqueue(store, "node-b", sync.fingerprint(view), {"example": ["skill/demo"]})
        report = dict(at=time.time(), declaration=sync.fingerprint({}), issues=[], missing=["skill/demo"])
        sample = dict(at=time.time(), worker="node-b", os="Darwin", sync={"example": report})
        result = sync.reconcile(store, adapter, {"node-b": sample})["node-b"]
        self.assertEqual(result["state"], "review")
        self.assertEqual(result["missing"], {"example": ["skill/demo"]})
        self.assertEqual(sync.history(store)[0]["state"], "superseded")
        adapter.request.assert_not_called()
