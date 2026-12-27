"""An ordinary initiator coordinates independent destination stores through public labels."""
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from tools.dispatcher import client, intake, mesh, orders, peer
from tools.dispatcher.store import Store


def key():
    return uuid.uuid4().hex


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = "laptop-a"
        workers = ["node-a", "node-b"]
        config = dict(members={n: key() for n in [self.source, *workers]}, workers=workers, node={})
        self.network = mesh.Mesh(config)
        self.nodes = {}
        self.stores = {}
        self.offline = set()
        self.calls = []
        for name in workers:
            root = self.home / name
            root.mkdir()
            self.nodes[name] = peer.Destination(config, name, root, routes=object())
            self.stores[name] = Store(self.nodes[name].db)
            self.addCleanup(self.stores[name].db.close)
        self.network.call = self.call
        self.labels = dict(orchestrator="Avery North", workflow="release-7")

    def call(self, node, message):
        self.calls.append((node, message["body"]))
        if node in self.offline:
            raise OSError("offline")
        return self.nodes[node].accept(self.source, message)

    def send(self, action, **fields):
        return client.send(self.network, self.home, key(), dict(action=action, **fields))

    def order(self, node, **fields):
        return self.send("submit", project="sample", target=node,
                         task="private assignment in /private/brief", **fields)

    def test_parent_offline_children_have_independent_ownership_and_visibility(self):
        parent = self.order("node-a", **self.labels)
        lineage = dict(self.labels, parent_task=parent["id"])
        self.offline.add("node-a")
        self.calls.clear()
        remote = self.order("node-b", agents=2, **lineage)
        self.assertEqual([name for name, _ in self.calls], ["node-b"])
        self.assertEqual(len(remote["ids"]), 2)
        partial = self.send("list", **self.labels)
        self.assertEqual(set(partial["unavailable"]), {"node-a"})
        self.assertEqual({row["id"] for row in partial["tasks"]}, set(remote["ids"]))
        self.offline.clear()
        sibling = self.order("node-a", **lineage)
        self.assertTrue(self.stores["node-a"].cancel(parent["id"]))
        self.source = "node-b"
        listing = self.send("list", **self.labels)
        self.assertEqual({row["id"] for row in listing["tasks"]}, {*remote["ids"], sibling["id"]})
        for receipt in (remote, sibling):
            self.assertEqual(orders.lineage(receipt), lineage)
            worker = receipt["destination"]
            self.assertEqual({row["id"] for row in self.stores[worker].queue()}, set(receipt["ids"]))
            for task in receipt["ids"]:
                row = self.send("status", task=task)["task"]
                self.assertEqual(orders.lineage(row), lineage)
                self.assertEqual((row["source"], row["target"], row["state"]), ("laptop-a", worker, "queued"))
                self.assertEqual(row["group"], receipt["id"])
                self.assertEqual(self.stores[worker].get(task)["job"]["owner"], "laptop-a")
                self.assertNotIn("private", json.dumps([receipt, row, listing]))
        # Claiming the same agent name never transfers access to the parent's session.
        child = self.order("node-a", **lineage)
        with patch.object(Store, "resume", return_value=dict(id="private")):
            self.assertNotIn("resume", self.send("status", task=parent["id"]))
            self.assertIn("resume", self.send("status", task=child["id"]))

    def test_local_filters_cover_all_pages_and_leave_older_peers_unchanged(self):
        first = self.order("node-a", **self.labels)
        self.order("node-a", agents=intake.PAGE + 1)
        second = self.order("node-b", orchestrator="Other", workflow=self.labels["workflow"])
        third = self.order("node-b", orchestrator=self.labels["orchestrator"], workflow="release-70")
        self.calls.clear()

        def ids(**filters):
            return {t["id"] for t in self.send("list", **filters)["tasks"]}

        self.assertEqual(ids(**self.labels), {first["id"]})
        self.assertEqual(ids(workflow="release-7"), {first["id"], second["id"]})
        self.assertEqual(ids(orchestrator="Avery North"), {first["id"], third["id"]})
        self.assertFalse(ids(orchestrator="avery north"))
        self.assertTrue(any("before" in body for _, body in self.calls))
        self.assertTrue(all(set(body) <= {"action", "all", "before"} for _, body in self.calls))
        self.assertTrue(self.stores["node-a"].cancel(first["id"]))
        self.assertFalse(ids(**self.labels))
        self.assertEqual(ids(all=True, **self.labels), {first["id"]})

    def test_cli_lineage_survives_retries_but_cannot_change_on_replay(self):
        parser = argparse.ArgumentParser()
        orders.arguments(parser)
        fields = dict(self.labels, parent_task=key())
        args = parser.parse_args(["--task", "review", "--project", "sample", "--target", "node-a",
                                  "--workflow", fields["workflow"], "--orchestrator", fields["orchestrator"],
                                  "--parent-task", fields["parent_task"]])
        body = dict(action="submit", **orders.body(vars(args)))
        request = key()
        original = client.send(self.network, self.home, request, body)
        self.assertEqual(orders.lineage(original), fields)
        self.assertEqual(client.send(self.network, self.home, request, None), original)
        with self.assertRaisesRegex(ValueError, "different arguments"):
            client.send(self.network, self.home, request, dict(body, workflow="other"))
        self.assertEqual(len(self.stores["node-a"].queue()), 1)

    def test_invalid_public_labels_never_reach_task_views(self):
        for field, values in [
            ("orchestrator", ["", " A", "A ", "A  B", "A\nB", "a/b", "x" * 65, 1, {"name": "private"}]),
            ("workflow", ["", "x" * 97, "word space", "../file", ["private"]]),
            ("parent_task", [False, "a" * 31, "A" * 32, "/private/brief"]),
        ]:
            for value in values:
                with self.subTest(field=field, value=value):
                    reply = self.order("node-a", **{field: value})
                    self.assertEqual(reply["error"], "invalid " + field)
                    if field != "parent_task":
                        with self.assertRaisesRegex(ValueError, field):
                            self.send("list", **{field: value})
        self.assertFalse(self.stores["node-a"].queue())
        self.assertEqual(orders.lineage({"workflow": "/private/brief"}, strict=False), {})
        orders.validate(dict(task="review", orchestrator="É. O’Neil", workflow="r_1+build.2"))
        orders.validate(dict(task="review", orchestrator="a" * 64, workflow="a" * 96, parent_task=key()))
