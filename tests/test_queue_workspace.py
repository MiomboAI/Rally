"""Read-only placement and correction checks on disposable linked worktrees."""
from contextlib import closing
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

from tests.conformance_fixture import deployment
from tools.dispatcher import orders, peer, workspace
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
