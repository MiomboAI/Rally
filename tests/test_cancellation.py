"""Independent SQLite workers and an isolated origin outbox. No live sessions."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from tools.dispatcher import client, mailbox, mesh, peer
from tools.dispatcher.engine import Engine, Unverified
from tools.dispatcher.store import Store


def key():
    return uuid.uuid4().hex


class Cancellation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "sender"
        self.home.mkdir()
        self.source = "laptop-a"
        self.network = mesh.Mesh(dict(members={n: key() for n in ("laptop-a", "node-a", "node-b")},
                                      workers=["node-a", "node-b"], node={}))
        self.workers = {}
        for name in self.network.workers:
            directory = self.root / name
            directory.mkdir()
            self.workers[name] = peer.Destination(self.network.config, name, directory, routes=object())
        self.store = Store(self.workers["node-a"].db)
        self.addCleanup(self.store.db.close)
        self.network.call = self.call
        self.request = key()
        self.order = dict(action="submit", target="node-a", project="sample", task="private brief")

    def call(self, target, message):
        return self.workers[target].accept(self.source, message)

    def send(self, **body):
        return client.send(self.network, self.home, key(), body)

    def cancel(self, task):
        return self.send(action="cancel", task=task)

    def withdraw(self):
        return self.send(action="cancel", order=self.request)

    def submit(self, **changes):
        return client.send(self.network, self.home, self.request, self.order | changes)

    def test_one_member_only_from_its_own_machine_and_context(self):
        with patch.object(mailbox, "local_project", return_value="sample"):
            first, second = self.submit(agents=2)["ids"]
            self.source = "node-b"
            self.assertIn("error", self.cancel(first))
            self.source = "laptop-a"
        self.assertIn("error", self.cancel(first))
        self.assertEqual(len(self.store.queue()), 2)
        with patch.object(mailbox, "local_project", return_value="sample"):
            for _ in range(2):
                response = self.cancel(first)
                self.assertTrue(response["cancelled"])
                self.assertFalse(response["draining"])
                self.assertNotIn("private brief", json.dumps(response))
        self.assertEqual(self.store.get(first)["state"], "cancelled")
        self.assertIsNone(self.store.reserve(first, {}, {}))
        self.assertEqual([t["id"] for t in self.store.queue()], [second])
        task = self.send(action="status", task=first)["task"]
        self.assertNotIn("fallback", task)
        self.assertNotIn("blocker", task)
        with patch.object(mailbox, "local_project", return_value="sample"):
            self.assertEqual(self.submit(agents=2)["ids"], [first, second])

    def test_cancel_running_fences_result_without_freeing_slot_until_confirmed_exit(self):
        task = self.submit(scope="read-only")["id"]
        run = key()
        self.store.db.execute("UPDATE task SET state='running',generation=1 WHERE id=?", (task,))
        self.store.db.execute("""INSERT INTO attempt(task,generation,machine,pool,session,run,mib,started)
                              VALUES(?,1,'node-a','pool-a','sample-session',?,256,?)""",
                              (task, run, self.store.clock()))
        attempt, = self.store.active()
        self.assertTrue(self.store.claim(attempt, "launch/1"))
        self.store.verified(attempt, dict(confined=True))
        result = self.cancel(task)
        self.assertTrue(result["draining"])
        self.assertIn("continue", result["notice"])
        self.assertFalse(self.store.finish(attempt))
        visible, = self.send(action="list")["tasks"]
        self.assertTrue(visible["verification"]["confined"])
        self.assertTrue(visible["draining"])
        self.assertEqual(visible["state"], "cancelled")
        status = dict(run=run, unknown="no worker status", session_present=None)

        def check(machine, op, args):
            self.assertEqual((machine, op), ("node-a", "status"))
            self.assertFalse(args["collect"])
            return status

        engine = Engine(self.store, SimpleNamespace(request=check), self.root)
        for present in (True, None):
            status.update(session_present=present)
            with self.assertRaises(Unverified):
                engine.observe(attempt)
            self.assertEqual(len(self.store.active()), 1)
        status.update(session_present=False)
        for fields in ({}, {"scope_populated": None}, {"scope_populated": True},
                       {"scope_populated": False}):
            status.update(fields)
            with self.assertRaises(Unverified):
                engine.observe(attempt)
            self.assertTrue(self.store.active())
        self.store.clock = lambda: attempt["started"] + 300
        engine.observe(attempt)
        self.assertFalse(self.store.active())
        self.assertFalse(self.send(action="list")["tasks"])
        self.assertFalse(self.cancel(task)["draining"])

    def test_cancel_does_not_rewrite_a_terminal_task(self):
        task = self.submit()["id"]
        self.store.db.execute("UPDATE task SET state='succeeded' WHERE id=?", (task,))
        self.assertIn("succeeded", self.cancel(task)["error"])
        self.assertEqual(self.withdraw()["cancelled_ids"], [])
        self.assertEqual(self.store.get(task)["state"], "succeeded")

    def test_repeated_task_cancel_after_lost_ack_is_idempotent(self):
        task = self.submit()["id"]

        def lost(target, message):
            result = self.call(target, message)
            if message["body"]["action"] == "cancel":
                raise TimeoutError("reply lost")
            return result

        with patch.object(self.network, "call", side_effect=lost):
            self.assertTrue(self.cancel(task)["pending"])
        self.assertTrue(self.cancel(task)["cancelled"])

    def test_cancel_before_placement_wins_over_concurrent_route_selection(self):
        entered, release = threading.Event(), threading.Event()

        def place(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.order

        with patch.object(client, "placement", side_effect=place), \
                patch.object(self.network, "gather", return_value={}), \
                patch.object(self.network, "call", side_effect=AssertionError("unexpected delivery")), \
                ThreadPoolExecutor(max_workers=1) as pool:
            order = {k: v for k, v in self.order.items() if k != "target"}
            submitted = pool.submit(client.send, self.network, self.home, self.request, order)
            self.assertTrue(entered.wait(5))
            try:
                result = self.withdraw()
                self.assertTrue(result["withdrawn"])
                self.assertFalse(result["ids"])
            finally:
                release.set()
            self.assertEqual(submitted.result(), result)
            self.assertEqual(client.send(self.network, self.home, self.request, None), result)
        self.assertFalse(client.pending(self.home))
        self.assertFalse(self.store.queue())

    def test_worker_cancellation_is_durable_if_delayed_submission_arrives_later(self):
        with patch.object(self.network, "call", side_effect=TimeoutError("pending")) as send:
            self.assertTrue(self.submit()["pending"])
            original = send.call_args.args[1]
        reply = self.withdraw()
        self.assertTrue(reply["withdrawn"])
        self.workers["node-a"] = peer.Destination(self.network.config, "node-a", self.root / "node-a", routes=object())
        self.assertIn("withdrawn", self.call("node-a", original)["error"])
        self.assertFalse(self.store.queue())
        self.assertEqual(client.send(self.network, self.home, self.request, None), reply)
        self.source = "node-b"
        self.assertIn("id", self.call("node-a", original))

    def test_withdrawal_never_reroutes_or_resubmits_after_uncertain_acceptance(self):
        def lost(target, message):
            self.call(target, message)
            raise TimeoutError("reply lost")

        with patch.object(self.network, "call", side_effect=lost):
            self.assertTrue(self.submit(agents=3)["pending"])
        self.assertEqual(len(self.store.queue()), 3)
        device = self.network.members["node-a"]
        self.network.members["node-a"] = key()
        self.assertIn("identity changed", self.withdraw()["blocker"])
        self.assertEqual(len(self.store.queue()), 3)
        self.network.members["node-a"] = device
        with patch.object(self.network, "call", side_effect=lost):
            self.assertTrue(self.withdraw()["pending"])
        self.assertEqual(client.pending(self.home), [self.request])
        self.assertFalse(self.store.queue())
        with patch.object(self.network, "call", wraps=self.call) as send:
            receipt = client.send(self.network, self.home, self.request, None)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[1]["body"], {"action": "withdraw"})
        self.assertEqual(len(receipt["cancelled_ids"]), 3)
        self.assertEqual(receipt["cancelled_ids"], receipt["ids"])
        self.assertEqual(receipt, self.withdraw())
        self.assertFalse(client.pending(self.home))

    def test_accepted_group_withdrawal_preserves_original_receipt(self):
        original = self.submit(agents=3)
        self.assertIn("error", self.call("node-a", dict(target="node-a", request=self.request,
                                                       project="sample-other", body=dict(action="withdraw"))))
        self.assertEqual(len(self.store.queue()), 3)
        with patch.object(self.network, "call", side_effect=TimeoutError("offline")):
            self.assertTrue(self.withdraw()["pending"])
        self.assertEqual(client.pending(self.home), [self.request])
        result = self.withdraw()
        self.assertEqual(result["cancelled_ids"], original["ids"])
        self.assertFalse(self.store.queue())
        with mailbox.directory(self.home) as fd:
            self.assertEqual(mailbox.read(fd, self.request + ".accepted", mailbox.MAX_REPLY), original)

    def test_command_line_withdrawal_before_delivery_requires_no_network(self):
        config = self.root / "config.json"
        config.write_text(json.dumps(dict(self.network.config, workers=[])))
        args = [sys.executable, "-I", str(Path(__file__).resolve().parents[1] / "tools/rally"),
                "--config", str(config)]

        def cli(*command):
            return subprocess.run([*args, *command], env={"HOME": str(self.home), "PATH": os.environ["PATH"]},
                                  cwd=self.home, text=True, capture_output=True, timeout=5)

        typo = cli("submit", "--target", "unknown", "--project", "sample", "--task", "read",
                   "--key", self.request)
        self.assertEqual(typo.returncode, 1)
        self.assertIn("absent from the fleet roster", json.loads(typo.stdout)["error"])
        self.assertFalse(client.pending(self.home))
        pending = cli("submit", "--project", "sample", "--task", "read", "--key", self.request)
        self.assertEqual(pending.returncode, 2, pending.stderr)
        withdrawn = cli("cancel", "--request", self.request)
        self.assertEqual(withdrawn.returncode, 0, withdrawn.stderr)
        self.assertTrue(json.loads(withdrawn.stdout)["withdrawn"])
        self.assertEqual(json.loads(cli("receipt", self.request).stdout), json.loads(withdrawn.stdout))
        self.assertNotEqual(cli("cancel", "bad-task-id").returncode, 0)
        self.assertNotEqual(cli("cancel", "--request", key()).returncode, 0)
