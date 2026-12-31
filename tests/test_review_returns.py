"""One incomplete private review cannot suppress observations of other attempts."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tests.conformance_fixture import deployment
from tools import rally_adapters
from tools.dispatcher import intake, orders, packets, scope, wire
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store


# Exercise the same worker process boundary as LocalRoutes. This fixture never
# launches a harness, contacts tmux, or touches real worker state.
OBSERVE = """
from pathlib import Path
import sys, json
sys.path.insert(0, sys.argv[1])
from dispatcher import worker, scope
scope.STATE = Path(sys.argv[2])
worker.session_present = lambda session: True
print(json.dumps(worker.execute('status', json.loads(sys.argv[3]))))
"""


class ReviewReturns(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = Store(self.root / "store")
        self.addCleanup(self.store.db.close)
        self.config, self.samples = deployment(self.root)
        self.samples["node-a"]["pool"]["free"] = 2
        routes = Mock()
        routes.request.side_effect = self.request
        self.engine = Engine(self.store, routes, self.root)

    def request(self, machine, op, args):
        self.assertEqual((machine, op, args["collect"]), ("node-a", "status", True))
        return json.loads(wire.invoke([sys.executable, "-I", "-B", "-c", OBSERVE,
                                       str(Path(scope.__file__).parents[1]), str(self.root), json.dumps(args)]))

    def review(self):
        harness = self.config["jobs"]["sample"]["harness"]
        order = dict(harness=harness, project="sample", task="review", model="sample",
                     target="node-a", scope="read-only")
        task = intake.enqueue(self.store, self.config, order, source="node-b")
        nodes = self.config["nodes"]
        job = orders.destinations(self.store.get(task)["job"], nodes, self.samples)
        self.store.plan(task, job)
        attempt = self.store.reserve(task, nodes, self.samples)
        run = attempt["run"]
        self.assertTrue(self.store.claim(attempt, "launch/1"))
        self.assertTrue(self.store.publish(attempt, "digest", {}))
        self.store.db.execute("INSERT INTO forwarded VALUES (?,?)", (run, time.time()))
        evidence = dict(scope="read-only", settings=rally_adapters.settings(job), version="2.0.0", input_digest=None)
        folder = self.root / "admission" / run
        folder.mkdir(parents=True)
        (folder / "claimed.json").touch()
        (folder / "entered.json").write_text(json.dumps(dict(run=run, confined=True, verification=evidence)))
        (self.root / run).mkdir()
        status = dict(run=run, unit=scope.unit(run), cgroup="/" + scope.unit(run),
                      limits=scope.limits(job["mib"]), exec_verified=True)
        (self.root / run / "status.json").write_text(json.dumps(status))
        (self.root / "returns" / run).mkdir(parents=True)
        return task, run

    def finish(self, run, **changes):
        path = self.root / run / "status.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), ended=time.time(), code=0, **changes)))

    def test_resumed_review_supersedes_only_the_previous_runs_output(self):
        task, run = self.review()
        first, = self.store.active()
        job = self.store.get(task)["job"]
        job["resume_id"] = "saved"
        self.store.db.execute("UPDATE task SET job=? WHERE id=?", (json.dumps(job), task))

        def result():
            return intake.respond(self.store, self.config, "node-b", "", "a" * 32,
                                  dict(at=self.store.clock(), body=dict(action="result", task=task)))

        def output(attempt, text):
            self.store.output(attempt, dict(content=base64.b64encode(text).decode(),
                                            sha256=packets.digest(text)))

        output(first, b"first")
        self.store.acknowledge(first, "launch/1", run)
        self.store.finish(first, failure="lost")
        self.assertEqual(self.store.get(task)["state"], "queued")
        self.store.clock = lambda: time.time() + 4
        second = self.store.reserve(task, self.config["nodes"], self.samples)
        self.assertNotEqual(second["run"], run)
        self.store.verified(second, {"confined": True})
        self.assertIn("error", result())
        output(second, b"second")
        output(first, b"late")
        output(second, b"changed")
        self.store.finish(second)
        self.assertEqual(base64.b64decode(result()["result"]["content"]), b"second")

    def test_invalid_return_does_not_hide_neighbor_and_can_be_repaired_before_exit(self):
        task, run = self.review()
        other, second = self.review()
        for key, size in [(run, packets.RETURN_LIMIT + 1), (second, packets.RETURN_LIMIT)]:
            folder = self.root / "returns" / key
            data = b"x" * size
            (folder / "review.md").write_bytes(data)
            (folder / "READY").write_text(packets.digest(data))
        self.finish(second)
        errors = {}
        with patch("sys.stderr") as log:
            alerts = self.engine.observe_active(errors, lambda: None)
            self.assertTrue(log.write.called)
            log.reset_mock()
            self.engine.observe_active(errors, lambda: None)
            log.write.assert_not_called()
        self.assertEqual(set(errors), {run})
        self.assertIn("16 KiB", alerts[task]["blocker"])
        self.assertEqual(self.store.get(other)["state"], "succeeded")
        self.assertEqual(self.store.get(task)["state"], "running")
        self.assertEqual([a["run"] for a in self.store.active()], [run])
        folder = self.root / "returns" / run
        (folder / "review.md").write_bytes(b"fixed")
        (folder / "READY").write_text(packets.digest(b"fixed"))
        self.assertFalse(self.engine.observe_active({}, lambda: None))
        self.assertNotIn("blocker", intake.view(self.store, task=task)["task"])
        self.finish(run)
        self.engine.observe_active({}, lambda: None)
        self.assertEqual(self.store.get(task)["state"], "succeeded")
        self.assertEqual(len(self.store.history(task)), 1)

    def test_invalid_final_return_fails_even_after_a_verified_intermediate_result(self):
        task, run = self.review()
        folder = self.root / "returns" / run
        (folder / "review.md").write_bytes(b"first")
        (folder / "READY").write_text(packets.digest(b"first"))
        self.engine.observe_active({}, lambda: None)
        self.assertTrue(self.store.rows("SELECT 1 FROM output WHERE run=?", run))
        (folder / "review.md").write_bytes(b"private-only")
        self.finish(run)
        self.engine.observe_active({}, lambda: None)
        view = intake.view(self.store, task=task)["task"]
        self.assertEqual(view["state"], "failed")
        self.assertTrue(view["verification"]["confined"])
        self.assertIn("checksum", view["blocker"])
        self.assertNotIn("private-only", json.dumps(view))
        self.assertFalse(self.store.active() or self.store.queue())
        self.assertIsNone(self.store.get(task)["result"])

    def test_missing_and_malformed_returns_are_private_and_terminal(self):
        for marker, reason in [(packets.digest(b"data").encode(), "missing"),
                               (b"private-only", "digest"), (b"\xff", "invalid")]:
            with self.subTest(reason=reason):
                task, run = self.review()
                (self.root / "returns" / run / "READY").write_bytes(marker)
                self.finish(run)
                self.engine.observe_active({}, lambda: None)
                view = intake.view(self.store, task=task)["task"]
                self.assertEqual(view["state"], "failed")
                self.assertIn(reason, view["blocker"])
                self.assertNotIn("private-only", json.dumps(view))
                self.assertNotIn(str(self.root), json.dumps(view))
                self.assertFalse(self.store.active() or self.store.queue())

    def test_invalid_return_does_not_replace_confinement_failure(self):
        task, run = self.review()
        (self.root / "returns" / run / "READY").write_bytes(b"invalid")
        self.finish(run, exec_verified=False)
        self.engine.observe_active({}, lambda: None)
        view = intake.view(self.store, task=task)["task"]
        self.assertEqual(view["state"], "failed")
        self.assertIn("harness arguments", view["blocker"])
        self.assertFalse(view.get("verification"))
