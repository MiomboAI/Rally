"""Exercise private coding tasks on real temporary Git worktrees without running an agent."""
import base64
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import uuid

from tests import test_queue_workspace
from tools.dispatcher import change_set, client, coding, dashboard, inbox, jobs, mesh, orders, preflight, scope, worktree_git, workspace


class CodingTests(unittest.TestCase):
    def setUp(self):
        test_queue_workspace.QueueWorkspace.setUp(self)
        self.enterContext(patch.object(scope, "STATE", self.home / ".local/state/rally-lanes"))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), XDG_STATE_HOME=""))
        self.sender = self.home / "initiator"
        self.sender.mkdir()
        self.network = mesh.Mesh(dict(self.worker.config, workers=["node-a"]))
        self.network.call = lambda name, message: self.worker.accept("node-b", message)
        self.nodes["node-a"].pop("launcher", None)
        self.order.update(action="submit", capture_changes=True, persistent=True, fast=True, effort="high",
                          base_commit=self.baseline(), scope="worktree")
        self.key = uuid.uuid4().hex

    git = test_queue_workspace.QueueWorkspace.git
    request = test_queue_workspace.QueueWorkspace.request

    def baseline(self):
        (self.first / "old.txt").write_text("before\n")
        self.git(self.first, "add", "old.txt")
        self.git(self.first, "commit", "-qm", "original")
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.first).decode().strip()

    def start(self):
        order = client.send(self.network, self.sender, self.key, self.order)
        self.task = order["id"]
        self.assertTrue(order["capture_changes"])
        job = orders.destinations(self.store.get(self.task)["job"], self.nodes, self.samples)
        self.store.plan(self.task, job)
        self.attempt = self.store.reserve(self.task, self.nodes, self.samples)
        self.assertTrue(self.attempt, self.store.get(self.task)["why"])
        self.job = job
        self.work = Path(job["targets"]["node-a"])
        workspace.provision(dict(order_id=self.task, repo="first", branch=job["branch"],
                                 workspace=str(self.work), mounts={}, base_commit=self.order["base_commit"]))
        self.private = worktree_git.PrivateGit(change_set.root(job, self.attempt), self.work)
        self.private.prepare(self.home)
        self.folder = change_set.exchange_path(job, self.attempt)
        self.folder.mkdir()
        proof = dict(confined=True, resumable=True, scope="worktree", execution="supervised process")
        self.store.verified(self.attempt, proof, resume_id="sample-thread")
        self.read = dict(action="changes", task=self.task, target="node-a", generation=1, order=self.key)

    def run_git(self, *args):
        env = dict(worktree_git.clean(os.environ), **self.private.environment())
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=user@example.com",
                                        *args], cwd=self.work, env=env, stderr=subprocess.PIPE).decode().strip()

    def commit(self):
        (self.work / "old.txt").unlink()
        (self.work / "after.txt").write_text("new content\n")
        (self.work / "binary.dat").write_bytes(b"\x00\xff")
        self.run_git("add", "-A")
        self.run_git("commit", "-qm", "private")
        return self.run_git("rev-parse", "HEAD")

    def fetch(self, **options):
        return client.send(self.network, self.sender, uuid.uuid4().hex, dict(self.read, **options))

    def freeze(self, ended=True):
        coding.collect(self.store, self.job, self.attempt, self.nodes["node-a"], ended=ended)

    def items(self):
        self.network.name = "node-b"
        page = inbox.inspect(self.network, self.sender)
        self.assertTrue(page["ready"], page)
        return page["items"]

    def test_completed_and_private(self):
        self.start()
        head = self.commit()
        (self.work / "unpublished").write_text("unrelated contents")
        self.freeze()
        self.store.finish(self.attempt)
        reply = self.fetch()
        changes = reply["changes"]
        self.assertTrue(changes["dirty"])
        self.assertEqual((changes["base"], changes["head"]), (self.order["base_commit"], head))
        self.assertEqual(changes["tree"], self.run_git("rev-parse", "HEAD^{tree}"))
        self.assertNotIn("unrelated", str(changes))
        self.assertIn("+new content", changes["diff"])
        self.assertEqual(reply["digest"], change_set.digest(changes))
        self.network.name = "node-b"
        observed = jobs.inspect(self.network, self.sender, self.key)
        self.assertNotIn("new content", str(observed))
        self.assertNotIn("sample-thread", str(observed))
        jobs._retrieve(self.network, self.sender, observed, None, None, True)
        self.assertEqual(observed["coding"]["changes"], changes)
        files = {row["path"]: row for row in changes["files"]}
        self.assertIsNone(files["old.txt"]["content"])
        self.assertEqual(base64.b64decode(files["binary.dat"]["content"]), b"\x00\xff")
        self.assertEqual(files["after.txt"]["mode"], "100644")
        for action in ("status", "list"):
            public = self.request(action, **({"task": self.task} if action == "status" else {}))
            for private in ("new content", head, "unpublished"):
                self.assertNotIn(private, str(public))
        self.run_git("add", "unpublished")
        self.run_git("commit", "-qm", "later")
        self.freeze()
        self.assertEqual(reply["digest"], self.fetch()["digest"])

    def test_live_publication_and_owner_binding(self):
        self.start()
        head = self.commit()
        marker = self.folder / "ready.json"
        report = dict(summary="Two files added", head="a"*40, tests=["Unit checks passed"])
        marker.write_text(json.dumps(report))
        self.freeze(False)
        self.assertNotIn("changes", self.fetch())
        marker.write_text(json.dumps(dict(report, head=head)))
        self.freeze(False)
        self.assertEqual(self.fetch()["changes"]["summary"], report["summary"])
        items = self.items()
        self.assertEqual(items[0]["topic"], "changes")
        for secret in (head, report["summary"], self.attempt["run"], "binary.dat"):
            self.assertNotIn(secret, str(items))
        body = dict(action="changes", task=self.task, generation=1)
        for source, context in [("node-a", ""), ("node-b", "other")]:
            self.assertIn("error", coding.respond(self.store, "node-a", source, context, body))
        for update in [dict(task="b"*32), dict(generation=2), dict(target="node-b")]:
            with self.assertRaises(ValueError):
                self.fetch(**update)
        self.store.cancel(self.task)
        with self.assertRaises(ValueError):
            self.fetch()

    def test_question_answer_pinned_and_write_once(self):
        self.start()
        q = dict(id=uuid.uuid4().hex, question="Use a compact layout?")
        (self.folder / "question.json").write_text(json.dumps(q))
        question = self.fetch()["question"]
        self.assertEqual(question["digest"], change_set.digest(q))
        public = dashboard.public_task(self.request("status", task=self.task)["task"])
        self.assertEqual(public["activity"]["state"], "waiting_for_input")
        self.assertEqual(public["guidance"]["action"], "read_question")
        items = self.items()
        self.assertEqual(items[0]["topic"], "question")
        self.assertIn("rally changes " + self.task, inbox.command(items[0]))
        self.assertNotIn(self.key, str(public))
        for secret in (q["id"], q["question"], question["digest"], self.attempt["run"]):
            self.assertNotIn(secret, str([items, public]))
        args = dict(action="answer", digest=question["digest"], question=q["id"], answer="Yes, please.")
        for bad in [dict(digest="0"*64), dict(question="a"*32), dict(generation=2), dict(answer=" ")]:
            with self.assertRaises(ValueError):
                self.fetch(**(args | bad))
        self.assertEqual(self.fetch(**args)["answered"], q["id"])
        self.assertIsNone(self.fetch()["question"])
        self.assertEqual(self.items(), [])
        self.assertNotIn(args["answer"], str(self.request("list")))
        self.assertEqual(self.fetch(**args)["answered"], q["id"])
        with self.assertRaises(ValueError):
            self.fetch(**dict(args, answer="changed"))
        path = scope.STATE / "answers" / self.attempt["run"] / (q["id"] + ".json")
        self.assertEqual(json.loads(path.read_text())["answer"], args["answer"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.network.members["node-a"] = "replacement"
        with self.assertRaisesRegex(ValueError, "accepted order"):
            self.fetch(**args)

    def test_invalid_signal_cannot_interrupt_a_listing(self):
        self.start()
        (self.folder / "question.json").write_text("[" * 2000)
        self.assertEqual(self.items(), [])
        self.assertEqual(self.request("status", task=self.task)["task"]["activity"]["state"], "unknown")
        with self.store.write():
            self.store.db.execute("INSERT INTO coding_result(run,value) VALUES(?,?)",
                                  (self.attempt["run"], "invalid"))
        self.assertEqual(self.items(), [])

    def test_reject_link_metadata_and_oversized_blobs(self):
        self.start()
        (self.folder / "ready.json").symlink_to(self.first / "old.txt")
        self.freeze()
        self.assertTrue(self.fetch()["unavailable"])
        (self.work / "large").write_bytes(b"a" * (change_set.MAX_BYTES + 1))
        self.run_git("add", "large")
        self.run_git("commit", "-qm", "large")
        with self.assertRaises(ValueError):
            change_set.capture(self.job, self.attempt, self.nodes["node-a"], None)

    def test_continuation_is_single_use_and_preserves_original_checkout(self):
        self.start()
        resume = self.store.resume(self.task)
        options = dict(self.order, parent_task=self.task, task="Another edit", **resume)
        send = lambda order: client.send(self.network, self.sender, uuid.uuid4().hex, order)
        self.assertIn("error", send(options))
        self.freeze()
        self.store.finish(self.attempt)
        for change in (dict(resume_id="other"), dict(effort="low"), dict(model="other")):
            self.assertIn("error", send(dict(options, **change)))
        self.assertIn("error", send({k: v for k, v in options.items() if k not in ("capture_changes", "base_commit")}))
        next_order = send(options)
        self.assertNotEqual(self.task, next_order["id"])
        self.assertIn("error", send(options))
        self.assertEqual(self.store.get(next_order["id"])["job"]["worktree"], self.work.name)

    def test_preflight_rejects_old_workers_and_wrong_base(self):
        row = self.request("load", project="sample", placement=True, repo="first", base_commit="0"*40)
        self.assertFalse(row["project_available"])
        row["project_available"] = True
        row.pop("coding_version", None)
        report = preflight.assess({"node-a": row}, self.order)
        self.assertIsNone(report["target"])
        for invalid in [dict(scope="read-only"), dict(agents=2), dict(base_commit="main"), dict(worktree="personal", branch="my")]:
            with self.assertRaises(ValueError):
                orders.validate(orders.body(self.order | invalid))
