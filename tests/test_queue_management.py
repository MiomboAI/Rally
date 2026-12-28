"""Exercise queue changes with three local receivers, SQLite and inert worker probes."""
from contextlib import closing
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import test_peers
from tools.dispatcher import client, mesh, orders, packets, peer, reassignment, rebalance
from tools.dispatcher.store import Store


class QueueManagement(unittest.TestCase):
    query = test_peers.PeerOrders.query

    def setUp(self):
        test_peers.PeerOrders.setUp(self)
        self.repository = self.enterContext(patch.object(peer, "repository", return_value=Path("sample")))
        self.key = test_peers.key()
        self.auto = dict(self.body)
        self.auto.pop("target")
        for name, worker in self.workers.items():
            worker.config = dict(worker.config, sender=name)

        # The new receiver makes an independent request as itself to the prior owner.
        def route(config, timeout):
            return SimpleNamespace(call=lambda old, msg: self.workers[old].accept(config["sender"], msg))

        self.enterContext(patch.object(reassignment, "mesh", SimpleNamespace(Mesh=route, ERRORS=mesh.ERRORS)))

    def send(self, body=None):
        return client.send(self.network, self.home, self.key, body)

    def sample_at(self, name):
        return self.workers[name].report["samples"][name]

    def store(self, name):
        store = Store(self.workers[name].db)
        self.enterContext(closing(store.db))
        return store

    def test_preflight_private_read_only_and_ambiguous_repository(self):
        self.repository.side_effect = ValueError("multiple canonical clones, specify --repo")
        with patch.object(self.network, "call", wraps=self.network.call) as calls:
            preview = self.send(dict(self.auto, action="preflight"))
        self.assertFalse(preview["ready"])
        self.assertIn("--repo", preview["error"])
        self.assertEqual(len(calls.call_args_list), 3)
        self.assertNotIn(self.auto["task"], str(calls.call_args_list))
        self.assertFalse(list(self.home.iterdir()))
        for name in self.nodes:
            self.assertFalse(self.store(name).queue())
        self.assertIn("--repo", self.send(self.body)["blocker"])

    def test_preview_reports_memory_pressure_and_session_reasons(self):
        self.sample_at("node-a").update(available_mib=600, load=10)
        result = self.send(dict(self.body, action="preflight", mib=1024))
        self.assertEqual(result["target"], "node-a")
        self.assertFalse(result["ready"])
        reasons = result["workers"]["node-a"]["reasons"]
        self.assertIn("536 MiB spare", str(reasons))
        self.assertIn("load", str(reasons))
        result = self.send(dict(self.auto, action="preflight", mib=1024))
        self.assertTrue(result["ready"])
        self.assertEqual(result["target"], "node-b")

    def test_correction_is_origin_scoped_retryable_and_fences_stale_plan(self):
        receipt = self.send(self.body)
        task = receipt["id"]
        store = self.store("node-a")
        old = store.get(task)["job"]
        amend = dict(action="amend", task=task, repo="sample", mib=512)
        self.source = "node-c"
        self.assertIn("submitting", self.query("amend", task=task, repo="sample")["error"])
        self.source = "laptop-a"
        key = test_peers.key()
        for _ in range(2):
            result = client.send(self.network, self.home, key, amend)
            self.assertEqual(result.get("revisions"), 1, result)
        self.assertIn("different arguments", client.send(self.network, self.home, key, dict(amend, mib=768))["error"])
        self.assertFalse(store.plan(task, old))
        with patch("tools.dispatcher.store.rank", side_effect=AssertionError("stale check")):
            self.assertIsNone(store.reserve(task, {}, {}, revision=0))
        job = store.get(task)["job"]
        self.assertEqual((job["repo"], job["mib"], job["purpose"]), ("sample", 512, old["purpose"]))
        self.assertEqual(self.query("status", task=task)["task"]["revisions"], 1)
        self.assertEqual(len(store.rows("SELECT * FROM amendment")), 1)
        self.assertEqual(json.loads(store.rows("SELECT body FROM submission")[0]["body"])[1], self.body)
        self.assertEqual(self.send(self.body)["id"], task)
        self.assertIn("memory", self.query("amend", task=task, mib=4096)["error"])

    def test_only_blocked_automatic_virgin_groups_move_together(self):
        receipt = self.send(dict(self.auto, agents=3))
        fixed = client.send(self.network, self.home, test_peers.key(), self.body)
        self.assertEqual(receipt["destination"], "node-a")
        self.assertEqual(rebalance.watched(self.home), [self.key])
        self.assertEqual(self.send()["destination"], "node-a")
        for old, new in (("node-a", "node-b"), ("node-b", "node-c")):
            self.sample_at(old)["load"] = 10
            moved = self.send()
            self.assertEqual(moved.get("destination"), new, moved)
            self.assertEqual(moved["ids"], receipt["ids"])
            self.assertEqual(moved["moved_from"], old)
            for task in receipt["ids"]:
                self.assertEqual(self.store(old).get(task)["state"], "moved")
                self.assertIsNone(self.store(old).reserve(task, {}, {}))
                self.assertEqual(self.store(new).get(task)["job"]["purpose"], self.auto["task"])
        self.assertEqual(self.send()["destination"], "node-c")
        rows = self.query("list", all=True)["tasks"]
        self.assertCountEqual([r["id"] for r in rows], [fixed["id"], *receipt["ids"]])
        self.assertEqual(self.query("status", task=fixed["id"])["destination"], "node-a")
        cancelled = self.send(dict(action="cancel", order=self.key))
        self.assertEqual(cancelled["cancelled_ids"], receipt["ids"])
        self.assertFalse(rebalance.watched(self.home))

    def test_lost_release_and_adoption_responses_recover_same_group(self):
        first = self.send(dict(self.auto, agents=2))
        self.sample_at("node-a")["load"] = 10
        lost = ["release", "adopt"]
        call = self.network.call

        def drop_once(name, request):
            reply = call(name, request)
            if lost and request["body"]["action"] == lost[0]:
                lost.pop(0)
                raise OSError("no acknowledgement")
            return reply

        with patch.object(self.network, "call", side_effect=drop_once):
            self.assertTrue(self.send()["pending"])
            self.assertFalse(self.store("node-b").queue())
            self.assertTrue(self.send()["pending"])
            self.assertEqual(len(self.store("node-b").queue()), 2)
            with patch.object(reassignment.mesh, "Mesh", side_effect=AssertionError("already accepted")):
                recovered = self.send()
        self.assertEqual(recovered["ids"], first["ids"])
        self.assertEqual(recovered["destination"], "node-b")
        self.assertEqual(len(self.store("node-b").queue()), 2)
        self.assertFalse(self.store("node-a").queue())
        self.assertFalse(self.store("node-c").queue())

    def test_adoption_requires_exact_prior_release_and_original_settings(self):
        first = self.send(self.auto)
        request = dict(request=self.key, project="", target="node-b",
                       body=dict(reassignment.pinned(self.auto, first, "node-b"), action="adopt"),
                       transfer={"from": "node-a", "ids": first["ids"]})
        self.assertTrue(self.network.call("node-b", request)["pending"])
        release = dict(request=self.key, project="", target="node-a", body=dict(action="release", successor="node-b"))
        self.assertTrue(self.network.call("node-a", release)["released"])
        request["body"]["task"] = "different task"
        self.assertTrue(self.network.call("node-b", request)["pending"])
        self.assertFalse(self.store("node-b").queue())
        release["body"]["successor"] = "node-c"
        self.assertIn("error", self.network.call("node-a", release))

    def test_reservation_on_sibling_wins_race_and_blocks_reassignment(self):
        first = self.send(dict(self.auto, agents=2))
        self.sample_at("node-a")["load"] = 10
        call = self.network.call
        store = self.store("node-a")
        task = first["ids"][1]

        def reserve_first(name, request):
            if request["body"]["action"] == "release":
                sample = dict(self.sample_at(name), load=0)
                nodes, samples = {name: self.config["node"]}, {name: sample}
                store.plan(task, orders.destinations(store.get(task)["job"], nodes, samples))
                self.assertTrue(store.reserve(task, nodes, samples), store.get(task)["why"])
            return call(name, request)

        with patch.object(self.network, "call", side_effect=reserve_first):
            self.assertEqual(self.send()["destination"], "node-a")
        self.assertEqual(store.get(task)["state"], "running")
        self.assertFalse(rebalance.watched(self.home))
        self.assertFalse(self.store("node-b").queue())
        self.assertIn("only a queued", self.query("amend", task=task, mib=512)["error"])

    def test_unavailable_owner_or_mixed_release_stays_in_place(self):
        first = self.send(self.auto)
        self.sample_at("node-a")["load"] = 10
        call = self.network.call

        def offline(name, request):
            if name == "node-a":
                raise OSError("offline")
            return call(name, request)

        def older(name, request):
            reply = call(name, request)
            if name != "node-a":
                reply.pop("can_reassign", None)
            return reply

        for failure in (offline, older):
            with patch.object(self.network, "call", side_effect=failure):
                self.assertEqual(self.send(), first)
        self.assertEqual(self.store("node-a").get(first["id"])["state"], "queued")
        self.assertEqual(self.send()["destination"], "node-b")


    def test_retry_rechecks_candidate_and_current_before_releasing(self):
        first = self.send(self.auto)
        self.sample_at("node-a")["load"] = 10
        call = self.network.call

        def lost(name, request):
            if request["body"]["action"] == "release":
                raise OSError("request lost")
            return call(name, request)

        with patch.object(self.network, "call", side_effect=lost):
            self.assertTrue(self.send()["pending"])
        self.sample_at("node-b")["load"] = 10
        self.assertEqual(self.send(), first)
        self.sample_at("node-a")["load"] = self.sample_at("node-b")["load"] = 0
        self.assertEqual(self.send(), first)
        self.assertEqual(self.store("node-a").get(first["id"])["state"], "queued")

    def test_check_private_input_before_release(self):
        folder = self.root / "packet"
        folder.mkdir()
        (folder / "input").write_text("sample")
        digest = packets.stage(self.home, self.key, folder)
        first = self.send(dict(self.auto, input_digest=digest))
        self.sample_at("node-a")["load"] = 10
        with patch.object(packets, "fetch", return_value=b"{}"):
            self.assertTrue(self.send()["pending"])
        self.assertEqual(self.store("node-a").get(first["id"])["state"], "queued")
        self.assertEqual(self.send()["destination"], "node-b")
        self.assertTrue((self.workers["node-b"].root / "inputs" / digest).is_file())

    def test_named_preview_uses_worker_model_resolution_and_rejects_missing_evidence(self):
        request = dict(action="preflight", project="sample", target="node-a")
        result = self.send(request)
        self.assertTrue(result["ready"], result)
        self.assertEqual(result["model"], "sample")
        self.assertEqual(result["harness"], self.harness)
        self.assertTrue(result["effort"])
        self.workers["node-a"].config["pool_cache"] = str(self.root / "missing")
        result = self.send(request)
        self.assertFalse(result["ready"])
        self.assertIn("model evidence unavailable", str(result["workers"]["node-a"]["reasons"]))
