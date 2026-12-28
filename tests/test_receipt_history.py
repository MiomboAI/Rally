"""Follow one durable order through local queue moves without launching a worker."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests import test_queue_management
from tools import request
from tools.dispatcher import client, mailbox


class ReceiptHistory(unittest.TestCase):
    setUp = test_queue_management.QueueManagement.setUp
    send = test_queue_management.QueueManagement.send
    sample_at = test_queue_management.QueueManagement.sample_at
    store = test_queue_management.QueueManagement.store

    def recover(self):
        return client.receipt(self.network, self.home, self.key, history=True)

    def test_history_cannot_turn_a_missing_pending_or_rejected_order_into_acceptance(self):
        with self.assertRaisesRegex(ValueError, "no such local order"):
            self.recover()
        with patch.object(self.network, "call", side_effect=OSError("offline")):
            self.assertTrue(self.send(self.body)["pending"])
            pending = self.recover()
        self.assertTrue(pending["pending"])
        self.assertNotIn("history", pending)
        rejection = dict(request=self.key, destination="node-a", error="refused")
        with patch.object(self.network, "call", return_value=rejection):
            self.assertEqual(self.recover(), rejection)
        self.assertFalse(self.store("node-a").queue())

    def test_missed_two_moves_preserve_every_member_and_ordinary_receipt(self):
        first = self.send(dict(self.auto, agents=3))
        self.assertEqual(len(first["ids"]), 3)
        # Another sender process performs both moves while the consumer is offline.
        self.sample_at("node-a")["load"] = 10
        self.assertEqual(self.send()["destination"], "node-b")
        self.sample_at("node-b")["load"] = 10
        last = self.send()
        self.assertEqual((last["destination"], last["moved_from"]), ("node-c", "node-b"))
        self.assertNotIn("history", last)
        history = dict(version=1, request=self.key, ids=first["ids"], initial="node-a", moves=[
            {"from": "node-a", "to": "node-b", "confirmed": True},
            {"from": "node-b", "to": "node-c", "confirmed": True},
        ])
        for _ in range(2):
            result = self.recover()
            self.assertEqual(result, dict(last, history=history))
            self.assertNotIn(self.auto["task"], json.dumps(result))
            for device in self.members.values():
                self.assertNotIn(device, json.dumps(result))
        self.assertEqual(client.receipt(self.network, self.home, self.key), last)
        self.assertCountEqual([row["id"] for row in self.store("node-c").queue()], first["ids"])
        for previous in ("node-a", "node-b"):
            self.assertFalse(self.store(previous).queue())

    def test_cli_pin_has_no_moves_and_flag_is_opt_in(self):
        first = self.send(self.body)
        self.sample_at("node-a")["load"] = 10
        config = self.root / "config.json"
        config.write_text("{}")
        self.addCleanup(os.umask, os.umask(0o077))
        for flags in ([], ["--history"], []):
            out, err = StringIO(), StringIO()
            argv = ["rally", "--config", str(config), "receipt", self.key, *flags]
            with patch.object(sys, "argv", argv), patch.object(Path, "home", return_value=self.home), \
                    patch.object(request.mesh, "registry", return_value=self.config), \
                    patch.object(request.mesh, "Mesh", return_value=self.network), \
                    redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(request.main(), 0, err.getvalue())
            result = json.loads(out.getvalue())
            if flags:
                self.assertEqual(result.pop("history"),
                                 dict(version=1, request=self.key, ids=first["ids"], initial="node-a", moves=[]))
            self.assertEqual(result, first)
        self.assertFalse(self.store("node-b").queue())

    def test_unconfirmed_successor_is_never_history_even_after_adoption(self):
        first = self.send(self.auto)
        self.sample_at("node-a")["load"] = 10
        lost = ["release", "adopt"]
        call = self.network.call

        def drop_reply(name, message):
            reply = call(name, message)
            if lost and message["body"]["action"] == lost[0]:
                lost.pop(0)
                raise OSError("reply lost")
            return reply

        with patch.object(self.network, "call", side_effect=drop_reply):
            for queued in (0, 1):
                pending = self.recover()
                self.assertTrue(pending["pending"])
                self.assertEqual((pending["ids"], pending["target"]), (first["ids"], "node-b"))
                self.assertNotIn("history", pending)
                self.assertEqual(len(self.store("node-b").queue()), queued)
            confirmed = self.recover()
        self.assertEqual(confirmed["history"]["moves"], [{"from": "node-a", "to": "node-b", "confirmed": True}])
        self.assertEqual(self.recover(), confirmed)
        self.assertEqual([row["id"] for row in self.store("node-b").queue()], first["ids"])
        withdrawn = self.send(dict(action="cancel", order=self.key))
        self.assertTrue(withdrawn["withdrawn"])
        self.assertEqual(self.recover(), withdrawn)
        self.assertNotIn("history", withdrawn)

    def test_inconsistent_sender_records_do_not_produce_a_partial_history(self):
        first = self.send(dict(self.auto, agents=2))
        self.sample_at("node-a")["load"] = 10
        self.assertEqual(self.send()["destination"], "node-b")
        read = mailbox.read

        def damaged(fd, filename, limit):
            value = read(fd, filename, limit)
            if filename == self.key + ".move1." + suffix:
                if changes is None:
                    raise FileNotFoundError
                if suffix == "accepted":
                    value["receipt"].update(changes)
                else:
                    value.update(changes)
            return value

        for suffix, changes in (
            ("next", None),
            ("released", None),
            ("released", dict(device=self.members["node-c"])),
            ("released", dict(target="node-c")),
            ("accepted", dict(request="a" * 32)),
            ("accepted", dict(ids=list(reversed(first["ids"])))),
            ("accepted", dict(moved_from="node-c")),
            ("accepted", dict(workflow="other")),
            ("accepted", dict(fast=1)),
            ("accepted", dict(mib=42)),
        ):
            with self.subTest(suffix=suffix, changes=changes), patch.object(mailbox, "read", side_effect=damaged):
                with self.assertRaises(ValueError):
                    self.recover()
        self.assertEqual(self.recover()["ids"], first["ids"])
        self.assertCountEqual([row["id"] for row in self.store("node-b").queue()], first["ids"])

    def test_later_evidence_cannot_be_hidden_by_a_missing_hop(self):
        first = self.send(self.auto)
        with mailbox.directory(self.home) as fd:
            mailbox.publish(fd, self.key + ".move2.accepted", {}, mailbox.MAX_REPLY)
        with self.assertRaisesRegex(ValueError, "transfer history"):
            self.recover()
        self.assertEqual(self.send(), first)
