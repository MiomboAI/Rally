"""Independent desk outboxes, inert worker probes and real SQLite transactions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tests.test_peers import key
from tools import request
from tools.dispatcher import client, handover, jobs, mailbox, mesh, orders, peer, reassignment


class Desks(unittest.TestCase):
    store = test_queue_management.QueueManagement.store
    sample_at = test_queue_management.QueueManagement.sample_at

    def setUp(self):
        test_queue_management.QueueManagement.setUp(self)
        self.desks = {}
        for source in ("laptop-a", "node-b", "node-c"):
            network = mesh.Mesh(self.config)
            network.name = source
            network.call = lambda target, msg, who=source: self.workers[target].accept(who, msg)
            home = self.root / ("desk-" + source)
            home.mkdir()
            self.desks[source] = network, home
        self.first, self.second, self.third = self.desks
        self.db = self.store("node-a")

    def run_as(self, source, body, request_id=None):
        return client.send(*self.desks[source], request_id or key(), body)

    def preview(self):
        result = self.run_as(self.first, dict(self.auto, action="preflight", share=True))
        self.assertTrue(result["ready"], result)
        self.assertEqual(result["target"], "node-a")
        return result["work_id"]

    def status(self, task, source=None):
        return self.run_as(source or self.first, dict(action="status", task=task))

    def handoff(self, source, task, request_id=None, **fields):
        return self.run_as(source, dict(action="handoff", task=task, **fields), request_id)

    def test_concurrent_retry_across_peers_after_load_changes(self):
        work = self.preview()
        self.assertFalse(self.db.queue())
        self.assertFalse(list(self.desks[self.first][1].iterdir()))
        self.sample_at("node-a")["load"] = 10
        self.assertEqual(self.run_as(self.second, dict(self.auto, action="preflight"))["target"], "node-b")
        self.assertNotEqual(self.preview_at("node-a"), work)
        request_id = key()
        ready = threading.Barrier(3)

        def submit(source):
            ready.wait()
            return self.run_as(source, dict(self.auto, agents=3, work_id=work, orchestrator=source), request_id)

        with ThreadPoolExecutor(max_workers=3) as pool:
            receipts = list(pool.map(submit, self.desks))
        self.assertEqual(sum(bool(r.get("reused")) for r in receipts), 2, receipts)
        origin = receipts[0]["source"]
        ids = receipts[0]["ids"]
        self.assertEqual(len(self.db.queue()), 3)
        self.assertEqual(len(self.db.rows("SELECT * FROM submission")), 1)
        self.assertFalse(self.store("node-b").queue())
        for source, receipt in zip(self.desks, receipts):
            self.assertEqual(receipt["destination"], "node-a")
            self.assertEqual(receipt["ids"], ids)
            self.assertEqual(receipt["orchestrator"], origin)
            self.assertEqual(receipt["work_id"], work)
            self.assertEqual(client.receipt(*self.desks[source], request_id, history=True)["history"]["moves"], [])
            report = jobs.inspect(*self.desks[source], request_id)
            self.assertFalse(report["pending"], report)
            self.assertEqual([task["owner"] for task in report["tasks"]], [origin] * 3)
            if source != origin:
                with self.assertRaisesRegex(ValueError, "private"):
                    jobs._retrieve(*self.desks[source], report, 1, None, False)

    def preview_at(self, worker):
        result = self.run_as(self.first, dict(self.body, action="preflight", target=worker, share=True))
        return result["work_id"]

    def test_lost_receipt_restart_and_distinct_local_keys(self):
        work = self.preview()
        network, home = self.desks[self.first]
        order = dict(self.auto, work_id=work)
        call = network.call
        request_id = key()

        def drop(worker, message):
            call(worker, message)
            raise OSError("lost acknowledgement")

        with patch.object(network, "call", side_effect=drop):
            self.assertTrue(self.run_as(self.first, order, request_id)["pending"])
        old = self.workers["node-a"]
        self.workers["node-a"] = peer.Destination(old.config, old.name, old.root, routes=object())
        canonical = self.run_as(self.second, dict(action="work", work_id=work))
        self.assertEqual(canonical["source"], self.first)
        self.assertNotIn("private assignment", str(canonical))
        self.assertNotIn(request_id, str(canonical))
        self.assertEqual(client.receipt(network, home, request_id)["ids"], canonical["ids"])
        for who in (self.first, self.second):
            alias = key()
            saved = self.run_as(who, order, alias)
            self.assertTrue(saved["reused"])
            self.assertEqual(saved["ids"], canonical["ids"])
            self.assertFalse(jobs.inspect(*self.desks[who], alias)["pending"])
            self.assertEqual(self.run_as(who, order, alias), saved)
            self.assertIn("error", self.run_as(who, dict(action="cancel", order=alias)))
            self.assertNotIn(alias, client.pending(self.desks[who][1]))
            self.assertFalse(jobs.inspect(*self.desks[who], alias)["pending"])
            self.assertIn("error", self.workers["node-a"].accept(who, dict(
                target="node-a", request=alias, body=self.body)))
        self.assertEqual(len(self.db.queue()), 1)

    def test_conflicts_and_context_do_not_grant_ownership_or_create_work(self):
        work = self.preview()
        order = dict(self.auto, work_id=work)
        original = self.run_as(self.first, order)
        for change in (dict(task="changed"), dict(project="other"), dict(agents=2), dict(mib=1280),
                       dict(workflow="other"), dict(fast=False), dict(model="other"), dict(orchestrator="\n")):
            response = self.run_as(self.second, dict(order, **change))
            self.assertIn("error", response)
            self.assertNotIn(order["task"], str(response))
        with patch.object(mailbox, "local_project", return_value="sample"):
            self.assertIn("error", self.run_as(self.second, order))
        replay = self.run_as(self.second, order)
        self.assertEqual(original["ids"], replay["ids"])
        self.assertNotIn("job_id", self.status(original["id"], self.second))
        self.assertEqual(len(self.db.queue()), 1)
        for _ in range(2):
            self.assertNotEqual(self.run_as(self.first, self.body)["id"], original["id"])
        self.assertEqual(len(self.db.queue()), 3)

    def test_roster_and_target_mismatch_fail_closed(self):
        work = self.preview()
        network, home = self.desks[self.first]
        with self.assertRaisesRegex(ValueError, "different target"):
            self.run_as(self.first, dict(self.body, work_id=work, target="node-b"))
        with patch.dict(network.members, {"node-a": key()}):
            with self.assertRaisesRegex(ValueError, "roster"):
                self.run_as(self.first, dict(self.auto, work_id=work))
        self.assertFalse(list(home.iterdir()))
        for worker, automatic in (("node-a", True), ("node-b", False)):
            reply = self.workers[worker].accept(self.first, dict(
                target=worker, request=key(), body=dict(self.body, target=worker, work_id=work), automatic=automatic))
            self.assertIn("error", reply)
        with patch.object(network, "call", side_effect=OSError("offline")):
            self.assertIn("error", self.run_as(self.first, dict(action="work", work_id=work)))
        self.assertFalse(self.db.queue())

    def test_no_ids_from_unsupported_previews(self):
        net, _ = self.desks[self.first]
        call = net.call

        def old(worker, message):
            response = call(worker, message)
            response.pop("desk_version", None)
            return response

        with patch.object(net, "call", side_effect=old):
            reply = self.run_as(self.first, dict(self.auto, action="preflight", share=True))
            self.assertFalse(reply["ready"])
            self.assertIn("upgrade", reply["error"])
            self.assertNotIn("work_id", reply)

    def test_accept_whole_group_keeps_origin_and_private_material(self):
        work = self.preview()
        receipt = self.run_as(self.first, dict(self.body, agents=2, orchestrator="Short Name", work_id=work), self.key)
        one, two = receipt["ids"]
        original = self.db.rows("SELECT * FROM submission")
        offer = self.handoff(self.first, two, to=self.second)
        self.assertEqual(offer["owner"], self.first)
        token = offer["handoff"]["id"]
        self.assertEqual(self.handoff(self.first, one, token, to=self.second)["handoff"], offer["handoff"])
        amend = dict(action="amend", task=one, mib=768)
        cancel = dict(action="cancel", task=two)
        self.assertIn("error", self.run_as(self.second, amend))
        self.assertIn("error", self.handoff(self.third, one, accept=token))
        self.assertIn("error", self.handoff(self.first, one, accept=token))
        self.assertIn("error", self.handoff(self.first, one, to=self.third))
        self.assertIn("error", self.handoff(self.second, one, revoke=token))
        self.assertIn("error", self.handoff(self.second, one, accept=key()))
        with patch.object(mailbox, "local_project", return_value="sample"):
            self.assertIn("error", self.handoff(self.second, two, accept=token))
        accepted = self.handoff(self.second, one, accept=token)
        self.assertEqual(accepted["owner"], self.second)
        self.assertEqual(self.handoff(self.second, two, accept=token)["handoff"], accepted["handoff"])
        self.assertIn("error", self.handoff(self.first, one, revoke=token))
        self.assertIn("error", self.handoff(self.first, one, to=self.third))
        self.assertEqual(self.db.rows("SELECT * FROM submission"), original)
        self.assertFalse(self.run_as(self.third, dict(action="list", owner=self.first))["tasks"])
        rows = self.run_as(self.third, dict(action="list", owner=self.second))["tasks"]
        self.assertEqual({row["id"] for row in rows}, {one, two})
        for member in (one, two):
            with patch.object(type(self.db), "resume", return_value=dict(id="private-resume")):
                private = self.status(member)
                public = self.status(member, self.second)
            self.assertIn("resume", private)
            self.assertIn("job_id", private)
            self.assertNotIn("resume", public)
            self.assertNotIn("job_id", public)
            self.assertEqual(public["task"]["owner"], self.second)
            self.assertEqual(public["task"]["source"], self.first)
            self.assertEqual(public["task"]["orchestrator"], "Short Name")
            self.assertNotIn("private", str(public))
            for device in self.members.values():
                self.assertNotIn(device, str(public))
        for action in (amend, cancel, dict(action="cancel", order=self.key)):
            self.assertIn("error", self.run_as(self.first, action))
        self.assertFalse(client.pending(self.desks[self.first][1]))
        self.assertEqual(client.receipt(*self.desks[self.first], self.key)["ids"], [one, two])
        self.assertFalse(self.db.rows("SELECT * FROM withdrawal"))
        self.assertEqual(self.run_as(self.second, amend)["amended"], one)
        self.assertTrue(self.run_as(self.second, cancel)["cancelled"])
        lookup = self.run_as(self.third, dict(action="work", work_id=work))
        self.assertEqual([t["state"] for t in lookup["tasks"]], ["queued", "cancelled"])
        self.assertEqual(lookup["owner"], self.second)
        self.assertEqual(self.db.get(one)["job"]["request_origin"]["source"], self.first)

    def test_expired_revoked_and_superseded_offers_and_device_changes(self):
        task = self.run_as(self.first, self.body)["id"]
        self.assertIn("error", self.handoff(self.first, task, to=self.first))
        self.assertIn("error", self.handoff(self.third, task, to=self.second))
        with patch.dict(self.members, {self.first: key()}):
            self.assertNotIn("job_id", self.status(task))
            self.assertIn("error", self.handoff(self.first, task, to=self.second))
        token = self.handoff(self.first, task, to=self.second)["handoff"]["id"]
        for name in (self.first, self.second):
            with patch.dict(self.members, {name: key()}):
                self.assertIn("error", self.handoff(self.second, task, accept=token))
        revoked = self.handoff(self.first, task, revoke=token)
        self.assertEqual(revoked["handoff"]["state"], "revoked")
        self.assertEqual(self.handoff(self.first, task, revoke=token)["handoff"], revoked["handoff"])
        self.assertIn("error", self.handoff(self.second, task, accept=token))
        expired = self.handoff(self.first, task, to=self.second)["handoff"]["id"]
        self.db.db.execute("UPDATE desk_offer SET offered=offered-? WHERE offer=?", (handover.LIFETIME, expired))
        self.assertEqual(self.status(task)["task"]["handoff"]["state"], "expired")
        self.assertIn("error", self.handoff(self.second, task, accept=expired))
        fresh = self.handoff(self.first, task, to=self.third)["handoff"]["id"]
        self.assertIn("error", self.handoff(self.first, task, token, to=self.second))
        self.assertIn("error", self.handoff(self.second, task, accept=expired))
        self.assertEqual(self.handoff(self.third, task, accept=fresh)["owner"], self.third)
        with patch.dict(self.members, {self.third: key()}):
            self.assertIn("error", self.run_as(self.third, dict(action="cancel", task=task)))
        next_id = self.handoff(self.third, task, to=self.first)["handoff"]["id"]
        self.assertEqual(self.handoff(self.first, task, accept=next_id)["owner"], self.first)
        self.assertIn("error", self.handoff(self.third, task, accept=fresh))
        target = self.workers["node-a"]
        for body in (dict(action="cancel", task=task), dict(action="amend", task=task, change=dict(mib=768), revision=0)):
            self.assertIn("error", target.accept(self.first, dict(request=key(), target="node-a", body=body)))
        self.assertTrue(self.run_as(self.first, dict(action="cancel", task=task))["cancelled"])

    def test_lost_handoff_ack_and_release_interlock(self):
        task = self.run_as(self.first, self.auto, self.key)["id"]
        network, _ = self.desks[self.first]
        call = network.call

        def lose(worker, message):
            reply = call(worker, message)
            if message["body"]["action"] == "handoff":
                raise OSError("lost reply")
            return reply

        token = key()
        with patch.object(network, "call", side_effect=lose):
            self.assertTrue(self.handoff(self.first, task, token, to=self.second)["pending"])
        self.assertEqual(self.handoff(self.first, task, token, to=self.second)["handoff"]["id"], token)
        self.assertTrue(reassignment.release(self.db, self.first, "", self.key, "node-b", config=self.config)["retained"])
        self.sample_at("node-a")["load"] = 10
        self.assertEqual(client.receipt(*self.desks[self.first], self.key)["destination"], "node-a")
        self.assertEqual(self.handoff(self.second, task, accept=token)["owner"], self.second)
        self.assertTrue(reassignment.release(self.db, self.first, "", self.key, "node-b", config=self.config)["retained"])
        self.assertEqual(len(self.db.rows("SELECT * FROM desk_offer")), 1)
        self.assertFalse(self.store("node-b").queue())

    def test_accept_racing_revoke_and_completed_group(self):
        task = self.run_as(self.first, self.body)["id"]
        token = self.handoff(self.first, task, to=self.second)["handoff"]["id"]
        ready = threading.Barrier(2)

        def resolve(args):
            ready.wait()
            return self.handoff(args[0], task, **args[1])

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(resolve, [(self.first, dict(revoke=token)), (self.second, dict(accept=token))]))
        self.assertEqual(sum("error" in r for r in replies), 1, replies)
        owner = self.status(task)["task"]["owner"]
        self.assertEqual(owner, self.second if "error" in replies[0] else self.first)
        self.assertTrue(self.run_as(owner, dict(action="cancel", task=task))["cancelled"])
        self.assertIn("error", self.handoff(owner, task, to=self.third))

    def cli(self, source, *args, code=0):
        network, home = self.desks[source]
        path = self.root / "config.json"
        path.write_text(json.dumps(self.config))
        out, err = StringIO(), StringIO()
        self.addCleanup(os.umask, os.umask(0o077))
        with (patch.object(request.mesh, "Mesh", return_value=network), patch.object(Path, "home", return_value=home),
              patch.object(sys, "argv", ["rally", "--config", str(path), *args]),
              redirect_stdout(out), redirect_stderr(err)):
            self.assertEqual(request.main(), code, (out.getvalue(), err.getvalue()))
        result = out.getvalue() or err.getvalue()
        return result if "--human" in args else json.loads(result)

    def test_commands_and_public_views(self):
        args = ["--project", "sample", "--scope", "read-only", "--agents", "2", "--model", "sample",
                "--harness", self.harness, "--task", "private CLI order"]
        self.assertIn("Work ID", self.cli(self.first, "preflight", "--share", *args, "--human"))
        work = self.cli(self.first, "preflight", "--share", *args)["work_id"]
        row = self.cli(self.first, "submit", "--work-id", work, *args)
        task = row["id"]
        alias = self.cli(self.second, "submit", "--work-id", work, *args)
        self.assertEqual(row["ids"], alias["ids"])
        self.assertEqual(self.cli(self.second, "job", alias["job_id"])["work_id"], work)
        offer = self.cli(self.first, "handoff", task, "--to", self.second)
        token = offer["handoff"]["id"]
        self.assertIn(token, self.cli(self.second, "status", task, "--human"))
        self.assertIn("accepted", self.cli(self.second, "handoff", task, "--accept", token, "--human"))
        listing = self.cli(self.third, "list", "--owner", self.second, "--human")
        result = self.cli(self.third, "work", work, "--human")
        for identity in row["ids"]:
            self.assertIn(identity, result)
            self.assertIn(identity, listing)
        self.assertNotIn("private CLI order", result + listing)
        self.assertIn("error", self.cli(self.first, "work", "invalid", code=1))
        self.assertIn("error", self.cli(self.first, "handoff", task, "--to", self.third, code=1))

    def test_older_order_needs_no_rewrite_and_sender_can_be_initiator_only(self):
        # A pre-upgrade order lacks a desk record. Deliver via the socket fixtures.
        receiver = self.workers["node-a"]
        receipt = client.send(self.network, self.home, self.key, self.body)
        task = receipt["id"]
        self.db.db.execute("DELETE FROM desk_order WHERE task=?", (task,))
        before = self.db.get(task)
        offer = self.handoff(self.first, task, to=self.second)["handoff"]["id"]
        self.workers["node-a"] = peer.Destination(receiver.config, receiver.name, receiver.root, routes=object())
        self.handoff(self.second, task, accept=offer)
        back = self.handoff(self.second, task, to=self.first)["handoff"]["id"]
        self.assertEqual(self.handoff(self.first, task, accept=back)["owner"], self.first)
        self.assertEqual(self.db.get(task), before)
        self.assertEqual(self.status(task)["job_id"], self.key)
        self.assertEqual(client.receipt(self.network, self.home, self.key)["ids"], receipt["ids"])

    def test_running_order_keeps_attempt_private_output_and_resume_rights(self):
        task = self.run_as(self.first, self.body)["id"]
        nodes = {"node-a": self.config["node"]}
        samples = {"node-a": self.sample_at("node-a")}
        self.db.plan(task, orders.destinations(self.db.get(task)["job"], nodes, samples))
        attempt = self.db.reserve(task, nodes, samples)
        self.assertTrue(attempt)
        self.db.verified(attempt, dict(confined=True, resumable=True), resume_id="private-session")
        self.db.output(attempt, dict(content="b2s=", sha256=hashlib.sha256(b"ok").hexdigest()))
        before = self.db.history(task)
        offer = self.handoff(self.first, task, to=self.second)["handoff"]["id"]
        self.assertEqual(self.handoff(self.second, task, accept=offer)["owner"], self.second)
        self.assertEqual(self.db.history(task), before)
        self.assertTrue(self.db.current(attempt))
        self.assertEqual(self.status(task)["resume"]["resume_id"], "private-session")
        self.assertNotIn("resume", self.status(task, self.second))
        self.assertIn("error", self.run_as(self.second, dict(action="amend", task=task, mib=768)))
        self.assertTrue(self.db.finish(attempt))
        read = dict(action="result", task=task)
        self.assertIn("result", self.run_as(self.first, read))
        self.assertIn("error", self.run_as(self.second, read))
        with patch.dict(self.members, {self.first: key()}):
            self.assertIn("error", self.run_as(self.first, read))
