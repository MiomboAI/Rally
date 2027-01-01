"""A sender can find its work without retrying orders, opening files or adopting another desk."""
import base64
import hashlib
import json
import unittest
from unittest.mock import patch

from tests import test_desks
from tests.test_peers import key
from tools.dispatcher import dashboard, inbox, intake, jobs, mailbox, orders, peer


class Inbox(unittest.TestCase):
    setUp = test_desks.Desks.setUp
    store = test_desks.Desks.store
    sample_at = test_desks.Desks.sample_at
    run_as = test_desks.Desks.run_as
    handoff = test_desks.Desks.handoff
    preview = test_desks.Desks.preview
    status = test_desks.Desks.status
    cli = test_desks.Desks.cli

    def read(self, source=None, **options):
        return inbox.inspect(*self.desks[source or self.first], **options)

    def start(self, task, *, publish=True):
        nodes, samples = {"node-a": self.config["node"]}, {"node-a": self.sample_at("node-a")}
        self.db.plan(task, orders.destinations(self.db.get(task)["job"], nodes, samples))
        attempt = self.db.reserve(task, nodes, samples)
        self.assertTrue(attempt)
        self.db.verified(attempt, dict(confined=True, resumable=True, scope="read-only"), resume_id="private-thread")
        if publish:
            data = b"private review"
            self.db.output(attempt, dict(content=base64.b64encode(data).decode(), sha256=hashlib.sha256(data).hexdigest()))
        return attempt

    def test_handoff_never_delegates_results_or_order_keys(self):
        submission = dict(self.auto, work_id=self.preview())
        task = self.run_as(self.first, submission, self.key)["id"]
        self.assertTrue(self.run_as(self.second, submission)["reused"])
        offer = self.handoff(self.first, task, to=self.second)
        self.assertEqual(self.handoff(self.second, task, accept=offer["handoff"]["id"])["owner"], self.second)
        attempt = self.start(task)
        shared = self.run_as(self.second, dict(action="work", work_id=submission["work_id"]))
        self.assertEqual(shared["tasks"][0]["activity"]["state"], "result_ready")
        self.assertNotIn(self.key, str(shared))
        status = self.status(task, self.second)["task"]
        self.assertEqual(status["activity"]["state"], "result_ready")
        self.assertEqual(status["guidance"]["action"], "read_result")
        self.assertNotIn(self.key, str(dashboard.public_task(status)))
        self.assertIn("error", self.run_as(self.second, dict(action="result", task=task)))
        self.assertEqual(self.read(self.second)["items"], [])
        with patch.object(mailbox, "local_project", return_value="sample"):
            self.assertEqual(self.read()["items"], [])
        report = self.cli(self.first, "inbox", "--target", "node-a", "--project", "sample")
        self.assertTrue(report["ready"])
        self.assertEqual(report["items"][0]["topic"], "review")
        self.assertEqual(report["items"][0]["job_id"], self.key)
        for value in ("private", base64.b64encode(b"private review").decode(), attempt["run"]):
            self.assertNotIn(value, str(report))
        self.assertIn("rally result " + task, self.cli(self.first, "inbox", "--human"))
        current = jobs.inspect(*self.desks[self.first], self.key)
        path = self.root / "review.txt"
        jobs._retrieve(*self.desks[self.first], current, None, path, False)
        self.assertEqual(path.read_bytes(), b"private review")
        self.assertTrue(self.db.current(attempt))
        self.assertTrue(self.db.finish(attempt))
        self.assertEqual(self.read()["items"][0]["state"], "succeeded")
        self.assertEqual(self.cli(self.first, "inbox", "--active")["items"], [])
        self.assertEqual(self.read(project="other")["items"], [])
        with patch.dict(self.config["members"], {self.first: key()}):
            self.assertEqual(self.read()["items"], [])
            self.assertIn("error", self.run_as(self.first, dict(action="result", task=task)))

    def test_drain_keeps_a_verified_publication_and_fences_a_cancelled_review(self):
        for cancel in (True, False):
            task = self.run_as(self.first, self.body)["id"]
            attempt = self.start(task)
            if cancel:
                self.db.cancel(task)
                self.assertEqual(self.read()["items"], [])
                self.assertIn("error", self.run_as(self.first, dict(action="result", task=task)))
                self.db.retired(attempt)
            else:
                self.assertTrue(self.db.finish(attempt, draining=True))
                self.assertEqual(self.read()["items"][0]["topic"], "review")
                self.assertTrue(self.status(task)["task"]["draining"])

    def test_quiet_session_is_a_hint_and_unknown_never_claims_a_stall(self):
        task = self.run_as(self.first, self.body)["id"]
        attempt = self.start(task, publish=False)
        self.assertEqual(self.read()["items"], [])
        now = self.db.clock()
        sample = dict(observed=now, last=now - 4200, expires=now + 30, signal="terminal")
        self.workers["node-a"].observations = {attempt["run"]: sample}
        self.assertEqual(self.read(active=True)["items"][0]["topic"], "possibly_stalled")
        self.assertEqual(self.status(task)["task"]["activity"]["quiet_seconds"], 4200)
        sample.update(observed=now - 300, expires=now - 100)
        self.assertEqual(self.read()["items"], [])
        self.assertEqual(self.status(task)["task"]["activity"]["state"], "unknown")
        self.assertTrue(self.db.current(attempt))
        self.db.finish(attempt)
        self.assertEqual(self.read()["items"][0]["topic"], "completed")

    def test_optional_probe_failure_does_not_invalidate_the_placement_report(self):
        worker = self.workers["node-a"]
        worker.observations = {"previous": {}}
        good = worker.report
        with (patch.object(peer, "Engine") as engine,
              patch.object(peer, "snapshot", side_effect=RuntimeError("no telemetry")),
              patch.object(peer.session_probe, "observe", side_effect=OSError("no terminal")),
              patch.object(worker.wake, "wait", side_effect=StopIteration),
              self.assertRaises(StopIteration)):
            engine.return_value.cycle.return_value = good
            worker.run()
        self.assertEqual(worker.observations, {})
        self.assertEqual(worker.report["samples"], good["samples"])
        self.assertNotIn("resource_window", worker.report)

    def test_no_delivery_and_partial_failure_is_explicit(self):
        network, home = self.desks[self.first]
        call = network.call
        with patch.object(network, "call", side_effect=OSError("private reason")):
            self.assertTrue(self.run_as(self.first, self.body, self.key)["pending"])
        files = sorted(home.rglob("*"))

        def partial(target, message):
            self.assertEqual(message["body"], {"action": "inbox"})
            if target == "node-b":
                raise OSError("private reason")
            if target == "node-c":
                return dict(error="private detail")
            return call(target, message)

        with patch.object(network, "call", side_effect=partial):
            reply = self.cli(self.first, "inbox", code=1)
            self.assertEqual(set(reply["unavailable"]), {"node-b", "node-c"})
            self.assertNotIn("private", str(reply))
            self.assertFalse(reply["ready"])
            self.assertTrue(self.read(target="node-a")["ready"])
        self.assertFalse(self.db.queue())
        self.assertEqual(files, sorted(home.rglob("*")))
        with self.assertRaises(ValueError):
            self.read(target=self.first)

    def test_history_cursor_bound_to_sender_worker_project_and_device(self):
        tasks = []
        for _ in range(3):
            task = self.run_as(self.first, self.body)["id"]
            tasks.append(task)
            self.db.finish(self.start(task))
        with patch.object(intake, "PAGE", 1):
            latest = self.read()
            self.assertEqual([r["id"] for r in latest["items"]], tasks[-1:])
            token = latest["before"]
            self.assertTrue(token)
            for kwargs in (dict(source=self.third), dict(target="node-a"), dict(project="sample")):
                with self.assertRaises(ValueError):
                    self.read(**kwargs, before=token)
            with patch.dict(self.members, {self.first: key()}), self.assertRaises(ValueError):
                self.read(before=token)
            previous = self.read(before=token)
            self.assertEqual(previous["items"][0]["id"], tasks[1])
            first = self.read(before=previous["before"])
            self.assertIsNone(first["before"])
            self.assertEqual(first["items"][0]["id"], tasks[0])

    def test_skip_pages_without_alerts_and_resume_after_an_outage(self):
        task = self.run_as(self.first, self.body)["id"]
        self.db.finish(self.start(task))
        newer = self.run_as(self.first, self.body)["id"]
        self.db.finish(self.start(newer))
        active = self.run_as(self.first, self.body)["id"]
        self.start(active, publish=False)
        network, _ = self.desks[self.first]
        with patch.object(intake, "PAGE", 1):
            latest = self.read()
            self.assertEqual([r["id"] for r in latest["items"]], [newer])
            token = latest["before"]
            self.assertTrue(token)
            with patch.object(network, "call", side_effect=OSError("offline")):
                failed = self.read(before=token)
            self.assertFalse(failed["ready"])
            self.assertEqual(failed["before"], token)
            self.assertEqual(self.read(before=failed["before"])["items"][0]["id"], task)

    def test_untrusted_headers_positions_and_entries(self):
        network, _ = self.desks[self.first]
        call = network.call
        task = self.run_as(self.first, self.body)["id"]
        self.start(task)
        for field in ("destination", "request", "version", "before", "items", "project"):
            def malformed(target, message):
                result = call(target, message)
                if field == "project":
                    result["items"][0]["project"] = "\nprivate"
                else:
                    result[field] = True if field in ("before", "version") else "private"
                return result

            with patch.object(network, "call", side_effect=malformed):
                reply = self.read(target="node-a")
                self.assertFalse(reply["ready"], field)
                self.assertNotIn("private", json.dumps(reply))
        for field in (dict(before=True), dict(project=".."), dict(admin=True)):
            result = self.workers["node-a"].accept(self.first, dict(
                request=key(), target="node-a", body=dict(action="inbox", **field)))
            self.assertIn("error", result)
