"""One sender key across delivery, independent member status and private results."""
import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tools import request
from tools.dispatcher import jobs, mailbox, orders


class Jobs(unittest.TestCase):
    setUp = test_queue_management.QueueManagement.setUp
    send = test_queue_management.QueueManagement.send
    query = test_queue_management.QueueManagement.query
    sample_at = test_queue_management.QueueManagement.sample_at
    store = test_queue_management.QueueManagement.store

    def read(self):
        return jobs.inspect(self.network, self.home, self.key)

    def cli(self, *flags, code=0):
        config = self.root / "config.json"
        config.write_text("{}")
        self.addCleanup(os.umask, os.umask(0o077))
        out, err = StringIO(), StringIO()
        argv = ["rally", "--config", str(config), "job", self.key, *flags]
        with (patch.object(sys, "argv", argv), patch.object(Path, "home", return_value=self.home),
              patch.object(request.mesh, "registry", return_value=self.config),
              patch.object(request.mesh, "Mesh", return_value=self.network),
              redirect_stdout(out), redirect_stderr(err)):
            self.assertEqual(request.main(), code, (out.getvalue(), err.getvalue()))
        value = out.getvalue() or err.getvalue()
        return value if "--human" in flags else json.loads(value)

    def complete(self, identity, data):
        store = self.store("node-a")
        nodes, samples = {"node-a": self.config["node"]}, {"node-a": self.sample_at("node-a")}
        store.plan(identity, orders.destinations(store.get(identity)["job"], nodes, samples))
        attempt = store.reserve(identity, nodes, samples)
        self.assertTrue(attempt)
        store.verified(attempt, dict(confined=True, resumable=True, scope="read-only"), resume_id="private-session")
        store.output(attempt, dict(content=base64.b64encode(data).decode(), sha256=hashlib.sha256(data).hexdigest()))
        self.assertTrue(store.finish(attempt))

    def test_unconfirmed_never_creates_routes_or_sends(self):
        with patch.object(self.network, "call", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "no matching local"):
                self.read()
            self.assertFalse(list(self.home.iterdir()))
        with patch.object(self.network, "call", side_effect=OSError("offline")):
            self.assertTrue(self.send(self.body)["pending"])
        before = list(self.home.rglob("*"))
        with patch.object(self.network, "call", side_effect=AssertionError):
            self.assertEqual(self.cli(code=2)["delivery"], "pending")
            self.assertEqual(self.cli("--follow", "--timeout", ".02", code=124)["job_id"], self.key)
        self.assertEqual(list(self.home.rglob("*")), before)
        self.assertFalse(self.store("node-a").queue())

    def test_all_members_after_two_moves_without_replay(self):
        first = self.send(dict(self.auto, agents=3))
        for name in ("node-a", "node-b"):
            self.sample_at(name)["load"] = 10
            self.send()
        self.assertEqual(self.query("status", task=first["id"])["job_id"], self.key)
        self.source = "node-a"
        self.assertNotIn("job_id", self.query("status", task=first["id"]))
        self.source = "laptop-a"
        with (patch.object(self.network, "call", wraps=self.network.call) as calls,
              patch.object(mailbox, "publish", side_effect=AssertionError)):
            result = self.read()
        self.assertEqual(result["job_id"], self.key)
        self.assertEqual(result["destination"], "node-c")
        self.assertEqual([row["id"] for row in result["tasks"]], first["ids"])
        self.assertEqual([row["member"] for row in result["tasks"]], [1, 2, 3])
        self.assertFalse(result["pending"])
        self.assertEqual([(c.args[0], c.args[1]["body"]["action"]) for c in calls.call_args_list],
                         [("node-c", "status")] * 3)
        table = self.cli("--human")
        self.assertIn("node-a → node-b → node-c", table)
        for identity in first["ids"]:
            self.assertIn(identity, table)
        for secret in [*self.members.values(), self.body["task"]]:
            self.assertNotIn(secret, json.dumps(result))
        with patch.dict(self.members, {"node-c": "other"}), patch.object(
                self.network, "call", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "identity changed"):
                self.read()

    def test_partial_transfer_and_withdrawal_never_contact_proposed_worker(self):
        self.send(self.auto)
        self.sample_at("node-a")["load"] = 10
        original = self.network.call

        def lose(name, message):
            result = original(name, message)
            if message["body"]["action"] == "adopt":
                raise OSError("lost")
            return result
        with patch.object(self.network, "call", side_effect=lose):
            self.assertTrue(self.send()["pending"])
        with patch.object(self.network, "call", side_effect=AssertionError):
            row = self.read()
            self.assertEqual(row["delivery"], "transferring")
            self.assertNotIn("destination", row)
        self.assertEqual(self.send()["destination"], "node-b")
        reply = self.send(dict(action="cancel", order=self.key))
        with patch.object(self.network, "call", side_effect=AssertionError):
            self.assertEqual(self.read()["cancelled_ids"], reply["ids"])
            self.assertEqual(self.cli("--follow", code=1)["delivery"], "withdrawn")

    def test_partial_group_never_claims_success(self):
        first, last = self.send(dict(self.body, agents=2))["ids"]
        original = self.network.query

        def wrong(name, message):
            result = original(name, message)
            if message["body"]["task"] == last:
                if field in ("destination", "job_id", "request"):
                    result[field] = value
                else:
                    result["task"][field] = value
            return result

        for field, value in (("member", True), ("source", "other"), ("target", "other"), ("machine", "other"),
                             ("group", last), ("id", first), ("job_id", last), ("destination", "other"),
                             ("request", last), ("state", "unknown")):
            with self.subTest(field=field), patch.object(self.network, "query", side_effect=wrong):
                result = self.read()
                self.assertEqual(result["unavailable"], [last])
                self.assertEqual([t["id"] for t in result["tasks"]], [first])
                self.assertTrue(result["pending"])

    def test_racing_move_discards_old_observation(self):
        self.send(self.auto)
        self.sample_at("node-a")["load"] = 10
        original = self.network.query

        def complete_move(name, message, **options):
            result = original(name, message, **options)
            if message["body"]["action"] == "status":
                self.assertEqual(self.send()["destination"], "node-b")
            return result
        with patch.object(self.network, "query", side_effect=complete_move):
            result = self.read()
        self.assertEqual(result["delivery"], "changing")
        self.assertNotIn("tasks", result)
        self.assertEqual(self.read()["destination"], "node-b")

    def test_review_result_is_verified_and_never_overwrites(self):
        first, last = self.send(dict(self.body, agents=2))["ids"]
        self.complete(first, b"one")
        self.complete(last, b"second review")
        output = self.home / "result.txt"
        self.assertIn("member", self.cli("--output", str(output), code=1)["error"])
        args = ["--follow", "--output", str(output), "--member", "2"]
        job = self.cli(*args)
        self.assertEqual(job["review"]["task"], last)
        self.assertEqual(output.read_bytes(), b"second review")
        self.assertFalse(output.stat().st_mode & 0o077)
        self.assertNotIn("private-session", json.dumps(job))
        self.assertNotIn("second review", json.dumps(job))
        self.assertIn("exists", self.cli(*args, code=1)["error"])
        self.assertEqual(output.read_bytes(), b"second review")

    def test_wall_clock_and_no_late_publication(self):
        self.send(self.body)
        release, finished = threading.Event(), threading.Event()
        output = self.home / "result.txt"
        def slow(name, message):
            release.wait(5)
            finished.set()
            return {}
        with patch.object(self.network, "query", side_effect=slow):
            try:
                start = time.monotonic()
                result = self.cli("--follow", "--timeout", ".15", "--output", str(output), code=124)
                self.assertLess(time.monotonic() - start, 2)
                self.assertTrue(result["pending"])
            finally:
                release.set()
            self.assertTrue(finished.wait(2))
        self.assertFalse(output.exists())
