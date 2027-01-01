"""Read-only placement and correction checks on disposable linked worktrees."""
from contextlib import closing
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

from tests.conformance_fixture import deployment
from tools.dispatcher import cli_views, dashboard_dispatch, doctor, orders, peer, queue_reasons, workspace
from tools.dispatcher.store import Store


class QueueWorkspace(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        config, self.samples = deployment(self.home)
        self.nodes = {"node-a": config["nodes"]["node-a"]}
        config.update(members={"node-a": "worker", "node-b": "sender"}, node=self.nodes["node-a"])
        self.worker = peer.Destination(config, "node-a", self.home, object())
        self.store = Store(self.worker.db)
        self.enterContext(closing(self.store.db))
        sample = self.samples["node-a"]
        sample.update(projects_root=str(self.home / "projects"), pools={"pool-a": sample["pool"]})
        self.worker.report = dict(samples=self.samples)
        self.project = self.home / "projects/sample"
        self.first = self.project / "first"
        self.order = dict(project="sample", harness=sample["pool"]["harness"], model="sample",
                          target="node-a", task="Sample task", repo="first")
        for repo in [self.first, self.project / "second"]:
            repo.mkdir(parents=True)
            self.git(repo, "init", "-q", "-b", "main")
            self.git(repo, "commit", "--allow-empty", "-qm", "base")

    def git(self, repo, *args):
        subprocess.run(["git", "-c", "user.name=operator", "-c", "user.email=operator@example.com",
                        *args], cwd=repo, capture_output=True, check=True)

    def request(self, action, **args):
        return self.worker.accept("node-b", dict(request=uuid.uuid4().hex, target="node-a",
                                  body=dict(action=action, **args)))

    def reserve(self, **options):
        task = self.request("submit", **self.order, **options)["id"]
        job = orders.destinations(self.store.get(task)["job"], self.nodes, self.samples)
        self.store.plan(task, job)
        attempt = self.store.reserve(task, self.nodes, self.samples)
        self.assertTrue(attempt, self.store.get(task)["why"])
        return task, job, attempt

    def test_reject_repository_change_only_after_checkout_was_created(self):
        for provision in (False, True):
            task, job, attempt = self.reserve()
            if provision:
                workspace.provision(dict(order_id=task, workspace=job["targets"]["node-a"],
                                         branch=job["branch"], repo="first", mounts={}))
            self.store.finish(attempt, failure="preparation")
            result = self.request("amend", task=task, change={"repo": "second"}, revision=0)
            if provision:
                self.assertIn("prepared workspace", result["error"])
                self.assertEqual(self.store.get(task)["job"]["repo"], "first")
            else:
                self.assertEqual(result["amended"], task)
                self.assertEqual(self.store.get(task)["job"]["repo"], "second")

    def test_link_only_is_reported_without_following_it_or_exposing_a_target(self):
        old = self.home / "projects" / "sample-old"
        old.mkdir()
        (old / "sample-old").symlink_to(self.first)
        (old / "reports").symlink_to(old / "missing")
        row = self.request("load", project="sample-old", placement=True)
        self.assertFalse(row["project_available"])
        self.assertEqual(row["project_blocker"], workspace.LINK_ONLY)
        self.assertNotIn(str(self.first), str(row))
        self.assertEqual(queue_reasons.code(row["project_blocker"]), "project_link")
        self.assertIn("current project", dashboard_dispatch._reason(row["project_blocker"]))
        report = doctor.Report()
        self.assertFalse(doctor.checkout(report, "node-a", row))
        self.assertIn("--new-project", report.data["checks"][-1]["detail"])
        self.assertEqual(self.request("load", project="sample-old", repo="other", placement=True)["project_blocker"],
                         "canonical clone missing for project")
        self.assertTrue((old / "sample-old").is_symlink())
        (old / "current" / ".git").mkdir(parents=True)
        self.assertTrue(self.request("load", project="sample-old", placement=True)["project_available"])

    def test_origin_can_amend_unstarted_project_after_a_rename(self):
        previous = self.home / "projects" / "sample-old"
        previous.mkdir()
        (previous / "first").symlink_to(self.first)
        task = self.request("submit", **dict(self.order, project="sample-old"))["id"]
        view = self.request("status", task=task)
        self.assertIn("--new-project", cli_views.render("status", view))
        original = orders.destinations(self.store.get(task)["job"], self.nodes, self.samples)
        self.assertTrue(self.store.plan(task, original))
        for invalid in ("typo", None, "one/../two", "../sample", "sample-old"):
            denied = self.request("amend", task=task, revision=0, change=dict(project=invalid))
            self.assertIn("error", denied)
            self.assertEqual(self.store.get(task)["job"], original)
        change = dict(request=uuid.uuid4().hex, target="node-a",
                      body=dict(action="amend", task=task, revision=0, change=dict(project="sample")))
        self.assertIn("error", self.worker.accept("node-a", change))
        for _ in range(2):
            self.assertEqual(self.worker.accept("node-b", change)["revisions"], 1)
        current = self.store.get(task)["job"]
        self.assertEqual(current, dict(original, project="sample", targets={}, revisions=1))
        self.assertFalse(self.store.plan(task, original))
        self.assertEqual(len(self.store.rows("SELECT * FROM amendment")), 1)
        updated = orders.destinations(current, self.nodes, self.samples)
        self.assertEqual(updated["targets"]["node-a"], str(self.project / "worktrees" / ("order-" + task)))
        self.assertEqual(self.request("status", task=task)["task"]["project"], "sample")
        self.assertFalse((previous / "worktrees").exists())

    def test_checkout_retry_backoff_resets_on_correction_and_cannot_park_a_new_revision(self):
        task = self.request("submit", **self.order)["id"]
        now = self.store.clock()
        start = now
        self.store.clock = lambda: now
        for delay in (15, 30, 60, 120, 240, 300, 300):
            self.assertTrue(self.store.park(task, workspace.LINK_ONLY, checkout=True, revision=0))
            row = self.request("status", task=task)["task"]
            self.assertEqual((row["blocked_since"], row["checked_at"], row["retry_at"]),
                             (start, now, now + delay))
            self.assertEqual(self.store.get(task)["due"], now + delay)
            self.assertFalse(self.store.reserve(task, self.nodes, self.samples))
            now += delay
        self.assertTrue(self.store.park(task, "project checkout unavailable", checkout=True, revision=0))
        self.assertEqual(self.store.get(task)["due"], now + 15)
        self.assertEqual(self.request("amend", task=task, revision=0, change=dict(repo="second"))["amended"], task)
        self.assertFalse(self.store.park(task, workspace.LINK_ONLY, checkout=True, revision=0))
        current = self.store.get(task)
        self.assertLessEqual(current["due"], now)
        self.assertNotIn("blocker", current["why"])
        self.assertNotIn("blocked_since", self.request("status", task=task)["task"])
        self.assertEqual(self.store.history(task), [])

    def test_project_is_immutable_for_confined_groups_workflows_and_attempts(self):
        for more, project in (({}, "sample"), ({"agents": 2}, ""), ({"workflow": "plan"}, "")):
            message = dict(request=uuid.uuid4().hex, target="node-a", project=project,
                           body=dict(self.order, action="submit", **more))
            task = self.worker.accept("node-b", message)["id"]
            update = dict(message, request=uuid.uuid4().hex, body=dict(
                action="amend", task=task, revision=0, change={"project": "sample-new"}))
            self.assertIn("standalone", self.worker.accept("node-b", update)["error"])
        task, _, attempt = self.reserve()
        self.store.finish(attempt, failure="preparation")
        self.assertIn("standalone", self.request("amend", task=task, revision=0, change={"project": "sample-new"})["error"])

    def test_explicit_worktree_needs_marker_matching_branch_and_free_workspace(self):
        base = self.project / "worktrees"
        (base / "empty").mkdir(parents=True)
        check = dict(placement=True, project="sample", worktree="empty", branch="review")
        self.assertFalse(self.request("load", **check)["project_available"])
        self.git(self.first, "worktree", "add", "-b", "private-branch", str(base / "review"))
        check.update(worktree="review")
        result = self.request("load", **check)
        self.assertIn("wrong branch", result["project_blocker"])
        self.assertNotIn("private-branch", str(result))
        self.assertNotIn(str(self.home), str(result))
        check.update(branch="private-branch")
        self.assertTrue(self.request("load", **check)["project_available"])
        self.reserve(worktree="review", branch="private-branch")
        self.assertEqual(self.request("load", **check)["workspace_blocker"], "workspace reserved")
