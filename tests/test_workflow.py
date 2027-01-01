"""Integration checks against disposable peers. No live agent or network."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import uuid

from tests import test_coding
from tools.dispatcher import change_set, feedback, inbox, jobs, orders, packets, peer, workflow, worktree_git, workspace


class WorkflowTests(unittest.TestCase):
    git = test_coding.CodingTests.git
    baseline = test_coding.CodingTests.baseline
    commit = test_coding.CodingTests.commit
    run_git = test_coding.CodingTests.run_git
    freeze = test_coding.CodingTests.freeze

    def setUp(self):
        test_coding.CodingTests.setUp(self)
        self.network.name = "node-b"
        self.network.query = lambda name, query: self.network.call(name, dict(query, target=name))
        self.network.gather = lambda hint: {"node-a": self.network.query("node-a", hint)}
        self.flow = uuid.uuid4().hex
        self.plan = {k: self.order[k] for k in ("project", "repo", "harness", "effort", "model", "fast", "base_commit")}
        self.plan.update(version=1, source="node-b", steps=[dict(id="app", kind="coding", task="Update app")])

    def dispatch(self, op="advance", *, flow=None, plan=None, **kwargs):
        if op in ("start", "preview"):
            kwargs["payload"] = plan or self.plan
        return workflow.dispatch(self.network, self.sender, op, flow or self.flow, **kwargs)

    def launch(self, row):
        task = row["task"]
        job = orders.destinations(self.store.get(task)["job"], self.nodes, self.samples)
        self.store.plan(task, job)
        self.attempt = self.store.reserve(task, self.nodes, self.samples)
        self.assertTrue(self.attempt, self.store.get(task)["why"])
        self.job = job
        self.work = Path(job["targets"]["node-a"])
        if job.get("input_digest"):
            installed = peer.LocalRoutes.input(self.worker, job, self.attempt)
            self.assertEqual(installed, dict(run=self.attempt["run"], digest=job["input_digest"]))
        if "worktree" not in job:
            workspace.provision(dict(order_id=task, repo="first", branch=job["branch"],
                                     workspace=str(self.work), mounts={}, base_commit=self.order["base_commit"]))
        if job["kind"] == "coding":
            self.private = worktree_git.PrivateGit(change_set.root(job, self.attempt), self.work)
            self.private.prepare(self.home)
            self.folder = change_set.exchange_path(job, self.attempt)
            self.folder.mkdir()
        proof = dict(confined=True, resumable=True, scope=job["scope"], execution="supervised process",
                     settings={k: job[k] for k in ("harness", "model", "effort", "fast", "persistent")})
        self.store.verified(self.attempt, proof, resume_id="saved-local")

    def test_manifest_rejections_are_side_effect_free(self):
        step = self.plan["steps"][0]
        for bad in [dict(version=True), dict(approve=True), dict(source="node-a"), dict(base_commit="main"),
                    dict(steps=[]), dict(steps=[step, step]), dict(steps=[dict(step, id="../test")]),
                    dict(steps=[dict(step, after=["app"])]), dict(steps=[dict(step, kind="review")]),
                    dict(steps=[dict(step, branch="main")]), dict(steps=[step]*9)]:
            with self.assertRaises(ValueError):
                self.dispatch("start", plan=self.plan | bad)
        self.assertEqual([], list(self.sender.iterdir()))

    def test_parallel_preview_does_not_promise_one_slot_twice(self):
        self.plan["steps"].append(dict(id="service", kind="coding", task="Second private assignment"))
        self.samples["node-a"]["pool"]["free"] = 1
        result = self.dispatch("preview")
        self.assertEqual(result["advisory_plan"]["solver"]["count"], 1, result)
        self.assertEqual([row["ready"] for row in result["steps"]], [True, False])
        self.assertEqual(result["steps"][1]["reason_codes"], ["batch_capacity"])
        self.assertFalse(self.store.queue())
        self.assertFalse(self.store.active())
        self.assertEqual([], list(self.sender.iterdir()))
        self.assertNotIn("private assignment", str(result))

    def test_preview_and_lost_acceptance_retry(self):
        requests = []
        call = self.network.call

        def unreliable(name, message):
            requests.append(message)
            result = call(name, message)
            if message["body"]["action"] == "submit":
                raise TimeoutError()
            return result
        with patch.object(self.network, "call", unreliable):
            report = self.dispatch("preview")
            self.assertEqual(report["steps"][0]["worker"], "node-a", report)
            self.assertNotIn("Update app", str(requests))
            self.assertEqual([], list(self.sender.iterdir()))
            self.assertEqual(self.dispatch("start")["steps"][0]["state"], "pending")
        first = self.dispatch()["steps"][0]
        self.assertEqual(first["state"], "queued", first)
        self.assertEqual(first["task"], self.dispatch("start")["steps"][0]["task"])
        with self.assertRaises(ValueError):
            self.dispatch("start", plan=dict(self.plan, effort="low"))
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)
        self.network.members["node-b"] = "another-initiator"
        with self.assertRaises(ValueError):
            self.dispatch()

    def test_pending_orders_keep_the_cause_and_recover_on_the_same_key(self):
        with patch.object(peer, "base_matches", return_value=False):
            self.assertIn("project_base", self.dispatch("preview")["steps"][0]["reason_codes"])
            row = self.dispatch("start")["steps"][0]
            self.assertEqual(row["state"], "pending")
            self.assertIn("project_base", row["reason_codes"])
        with patch.object(peer, "checkout_problem", return_value="canonical clone missing for project"):
            self.assertIn("project_missing", self.dispatch()["steps"][0]["reason_codes"])
            self.assertFalse(self.store.rows("SELECT id FROM task"))
        row = self.dispatch()["steps"][0]
        self.assertEqual(row["state"], "queued")
        self.assertEqual(self.dispatch()["steps"][0]["task"], row["task"])
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)

    def test_concurrent_retry_and_question(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = list(pool.map(self.dispatch, ("start", "start")))
        row = a["steps"][0]
        self.assertEqual(row["task"], b["steps"][0]["task"])
        self.launch(row)
        question = dict(id="a"*32, question="Use the compact view?")
        (self.folder / "question.json").write_text(json.dumps(question))
        result = self.dispatch()
        row = result["steps"][0]
        self.assertEqual(row["state"], "question", row)
        self.assertNotIn("saved-local", str(result))
        payload = dict(task=row["task"], worker=row["worker"], generation=1, question=question["id"],
                       digest=row["question"]["digest"], answer="Yes")
        with self.assertRaises(ValueError):
            self.dispatch("answer", step="app", payload=dict(payload, generation=2))
        reply = self.dispatch("answer", step="app", payload=payload)
        self.assertEqual(reply["answered"], question["id"])
        self.assertEqual(self.dispatch()["steps"][0]["state"], "running")
        self.network.members["node-a"] = "other-device"
        self.assertEqual(self.dispatch()["steps"][0]["state"], "unconfirmed")

    def test_parallel_then_review_verified_changes(self):
        self.plan["steps"].extend([dict(id="server", kind="coding", task="Update backend"),
                                   dict(id="review", kind="review", task="Review both", after=["server", "app"])])
        steps = self.dispatch("start")["steps"]
        self.assertEqual([x["state"] for x in steps], ["queued", "queued", "waiting"])
        self.assertNotEqual(steps[0]["task"], steps[1]["task"])
        for i in range(2):
            self.launch(steps[i])
            self.commit()
            self.freeze()
            self.store.finish(self.attempt)
            current = self.dispatch()["steps"]
            self.assertEqual(current[i]["state"], "ready", current)
            self.assertNotIn("new content", str(current))
            if i == 0:
                self.assertEqual(len(self.store.rows("SELECT id FROM task")), 2)
        self.assertEqual(current[2]["state"], "queued", current)
        self.launch(current[2])
        self.assertEqual(self.job["scope"], "read-only")
        packet = self.worker.root / "inputs" / self.job["input_digest"]
        values = packets.unpack(packet.read_bytes())
        for name in ("app", "server"):
            self.assertIn(b"+new content", values[name + "/changes.diff"])
            self.assertIn(name + "/report.json", values)
        review = b"Checked both changes."
        self.store.output(self.attempt, dict(content=base64.b64encode(review).decode(), sha256=packets.digest(review)))
        self.store.finish(self.attempt)
        result = self.dispatch()
        self.assertEqual(result["steps"][2]["review"], review.decode())
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 3)

    def test_oversized_inputs_stop_before_a_dependent_order(self):
        self.plan["steps"].append(dict(id="integrate", kind="coding", task="Combine changes", after=["app"]))
        self.launch(self.dispatch("start")["steps"][0])
        self.commit()
        self.freeze()
        self.store.finish(self.attempt)
        with patch.object(packets, "LIMIT", 32):
            dependent = self.dispatch()["steps"][1]
        self.assertEqual(dependent["state"], "failed")
        self.assertEqual(dependent["reason_codes"], ["input_too_large"])
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)

    def test_dirty_dependencies_block(self):
        self.plan["steps"].append(dict(id="review", kind="review", task="Inspect", after=["app"]))
        self.launch(self.dispatch("start")["steps"][0])
        self.commit()
        (self.work / "unpublished").touch()
        self.freeze()
        self.store.finish(self.attempt)
        result = self.dispatch()
        self.assertEqual(result["steps"][1]["state"], "skipped")
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)

    def test_completed_step_survives_outage_but_checkout_drift_rejects_new_work(self):
        self.launch(self.dispatch("start")["steps"][0])
        self.commit()
        self.freeze()
        self.store.finish(self.attempt)
        ready = self.dispatch()
        source = dict(workflow=self.flow, step="app", digest=ready["steps"][0]["digest"])
        plan = dict(self.plan, continue_from=source)
        with patch.object(self.network, "call", side_effect=TimeoutError):
            self.assertEqual(ready, self.dispatch())
            self.assertEqual(self.dispatch("changes", step="app")["digest"], source["digest"])
            with self.assertRaises(TimeoutError):
                self.dispatch("start", plan=plan, flow=uuid.uuid4().hex)
        (self.work / "after.txt").write_text("later\n")
        self.run_git("commit", "-qam", "later")
        result = self.dispatch("start", plan=plan, flow=uuid.uuid4().hex)
        self.assertEqual(result["steps"][0]["state"], "failed", result)
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)

    def test_no_amending_a_bound_plan(self):
        step = self.dispatch("start")["steps"][0]
        reply = self.network.call("node-a", dict(request=uuid.uuid4().hex, target="node-a",
            body=dict(action="amend", task=step["task"], revision=0, change=dict(repo="second"))))
        self.assertIn("error", reply)
        self.assertEqual(self.store.get(step["task"])["job"]["repo"], "first")

    def test_live_revision_reuses_verified_agent_and_freezes_each_round(self):
        self.launch(self.dispatch("start")["steps"][0])
        head = self.commit()
        (self.folder / "ready.json").write_text(json.dumps(dict(head=head, summary="First commit")))
        self.freeze(False)
        feedback.signal(self.folder, head, time.time() + 60)
        first = self.dispatch()["steps"][0]
        self.assertTrue(first["live"] and first["can_continue"])
        flow = uuid.uuid4().hex
        source = dict(workflow=self.flow, step="app", digest=first["digest"], live=True)
        plan = dict(self.plan, continue_from=source, steps=[dict(id="edit", kind="coding", task="Change text")])
        self.assertEqual(self.dispatch("preview", flow=flow, plan=plan)["steps"][0]["selection"], "session")
        current = self.dispatch("start", flow=flow, plan=plan)["steps"][0]
        self.assertEqual(current["state"], "running", current)
        self.assertEqual(current["task"], first["task"])
        self.assertEqual(self.dispatch(flow=flow)["steps"][0], current)
        command = [sys.executable, "-I", "-B", str(Path(__file__).resolve().parents[1] / "tools/request.py"),
                   "wait-revision", self.attempt["run"], "--timeout", "15"]
        message = json.loads(subprocess.check_output(command, env=dict(os.environ, **self.private.environment()),
                                                     cwd=self.work, timeout=20))
        self.assertEqual(message["feedback"], "Change text")
        self.assertEqual(message["revision"], flow)
        self.assertFalse(self.dispatch()["steps"][0]["can_continue"])
        folder = Path(message["directory"])
        (folder / "question.json").write_text(json.dumps(dict(id="f"*32, question="Use short labels?")))
        def sender_items():
            return inbox.page(self.store, self.worker.config, "node-b", "", {"action": "inbox"}, {})["items"]

        item, = sender_items()
        self.assertEqual((item["topic"], item["revision"]), ("question", flow))
        self.assertIn("--revision " + flow, inbox.command(dict(item, worker="node-a")))
        self.assertNotIn("Use short labels?", str(item))
        job = jobs.inspect(self.network, self.sender, item["job_id"])
        jobs._retrieve(self.network, self.sender, job, None, None, True)
        self.assertEqual(job["coding"]["revision"], flow)
        self.assertEqual(job["coding"]["question"]["question"], "Use short labels?")
        question = self.dispatch(flow=flow)["steps"][0]["question"]
        answer = dict(worker="node-a", task=current["task"], generation=1, question=question["id"],
                      digest=question["digest"], answer="Yes")
        self.dispatch("answer", flow=flow, step="edit", payload=answer)
        self.assertEqual(sender_items(), [])
        (self.work / "after.txt").write_text("shorter\n")
        self.run_git("commit", "-qam", "second commit")
        head = self.run_git("rev-parse", "HEAD")
        (folder / "ready.json").write_text(json.dumps(dict(head=head, summary="Second commit")))
        self.freeze(False)
        self.store.finish(self.attempt)
        item, = sender_items()
        self.assertEqual((item["topic"], item["revision"]), ("changes", flow))
        second = self.dispatch(flow=flow)["steps"][0]
        self.assertTrue(second["can_continue"])
        self.assertNotEqual(first["digest"], second["digest"])
        self.assertEqual(self.dispatch("changes", step="app")["digest"], first["digest"])
        self.assertIn("+shorter", self.dispatch("changes", flow=flow, step="edit")["changes"]["diff"])
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)
        self.assertEqual(len(self.store.rows("SELECT * FROM coding_revision")), 1)
        next_plan = dict(self.plan, continue_from=dict(workflow=flow, step="edit", digest=second["digest"]))
        self.assertEqual(self.dispatch("start", plan=next_plan, flow=uuid.uuid4().hex)["steps"][0]["state"], "queued")

    def test_expired_feedback_never_launches_a_replacement(self):
        self.launch(self.dispatch("start")["steps"][0])
        head = self.commit()
        self.freeze()
        first = self.dispatch()["steps"][0]
        feedback.signal(self.folder, head, time.time() - 1)
        source = dict(workflow=self.flow, step="app", digest=first["digest"], live=True)
        plan = dict(self.plan, continue_from=source)
        result = self.dispatch("start", plan=plan, flow=uuid.uuid4().hex)["steps"][0]
        self.assertEqual(result["reason_codes"], ["feedback_closed"])
        self.assertEqual(len(self.store.rows("SELECT id FROM task")), 1)
        self.assertEqual(self.store.rows("SELECT * FROM coding_revision"), [])

    def test_follow_up_same_session_only_when_finished(self):
        self.launch(self.dispatch("start")["steps"][0])
        self.commit()
        self.freeze()
        data = self.dispatch()["steps"][0]
        self.assertFalse(data["can_continue"])
        frozen = self.dispatch("changes", step="app")
        self.assertIn("+new content", frozen["changes"]["diff"])
        self.assertEqual(frozen["digest"], data["digest"])
        flow = uuid.uuid4().hex
        plan = dict(self.plan, continue_from=dict(workflow=self.flow, step="app", digest=data["digest"]),
                    steps=[dict(id="edit", kind="coding", task="Make the text shorter")])
        with self.assertRaises(ValueError):
            self.dispatch("start", flow=flow, plan=plan)
        self.store.finish(self.attempt)
        self.assertTrue(self.dispatch()["steps"][0]["can_continue"])
        with self.assertRaises(ValueError):
            self.dispatch("start", flow=flow, plan=dict(plan, model="changed"))
        new = self.dispatch("start", flow=flow, plan=plan)["steps"][0]
        self.assertEqual(new["state"], "queued", new)
        job = self.store.get(new["task"])["job"]
        self.assertEqual(job["worktree"], self.work.name)
        self.assertEqual(job["resume_id"], "saved-local")
        self.assertEqual(job["branch"], self.job["branch"])
        self.assertEqual(job["parent_task"], data["task"])
        self.assertEqual(self.dispatch("start", flow=flow, plan=plan)["steps"][0]["task"], new["task"])
