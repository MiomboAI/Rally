"""The only visible outbox commit point is an exclusive rename."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from tools.dispatcher import mailbox


class OutboxPublication(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.fd = self.enterContext(mailbox.directory(self.home, create=True))
        self.key = "a" * 32

    def test_failure_before_commit_leaves_name_free_for_same_key(self):
        for suffix in (".order", ".route", ".accepted", ".bundle", ".ack", ".withdraw"):
            with self.subTest(suffix=suffix):
                name = self.key + suffix
                with patch.object(os, "fsync", side_effect=OSError("write interrupted")):
                    with self.assertRaisesRegex(OSError, "interrupted"):
                        mailbox.publish(self.fd, name, {"a": 1}, 50)
                with self.assertRaises(FileNotFoundError):
                    mailbox.read(self.fd, name, 50)
                mailbox.publish(self.fd, name, {"a": 1}, 50)
                self.assertEqual(mailbox.read(self.fd, name, 50), {"a": 1})

    def test_concurrent_route_and_withdrawal_read_only_the_winner(self):
        name = self.key + ".route"
        ready = threading.Barrier(2, timeout=5)
        rename = mailbox._rename_new

        def race(fd, staged, target):
            self.assertEqual(os.stat(staged, dir_fd=fd).st_mode & 0o077, 0)
            with self.assertRaises(FileNotFoundError):
                mailbox.read(fd, target, 256)
            ready.wait()
            rename(fd, staged, target)

        def submit(value):
            try:
                mailbox.publish(self.fd, name, value, 256)
                return True, value
            except FileExistsError:
                return False, mailbox.read(self.fd, name, 256)

        with patch.object(mailbox, "_rename_new", side_effect=race), ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(submit, ({"withdrawn": True}, {"order": {"target": "node-a"}})))
        self.assertCountEqual([won for won, _ in replies], [True, False])
        self.assertEqual(replies[0][1], replies[1][1])
        self.assertEqual(mailbox.read(self.fd, name, 256), replies[0][1])

    def test_failure_after_commit_preserves_complete_message_and_duplicate_semantics(self):
        name = self.key + ".req"
        sync = os.fsync

        def interrupt(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("after rename")
            sync(fd)

        body = {"task": "sample"}
        with patch.object(os, "fsync", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "after rename"):
                mailbox.publish(self.fd, name, {"body": body}, 100)
        self.assertEqual(mailbox.read(self.fd, name, 100), {"body": body})
        with patch.object(mailbox, "local_project", return_value=""):
            self.assertTrue(mailbox.send(self.home, self.key, body, 0)["pending"])
            with self.assertRaisesRegex(ValueError, "different arguments"):
                mailbox.send(self.home, self.key, {"task": "other"}, 0)
        self.assertEqual(os.listdir(self.fd), [name])

    def test_never_replace_an_existing_entry(self):
        name = self.key + ".order"
        os.symlink("absent", name, dir_fd=self.fd)
        with self.assertRaises(FileExistsError):
            mailbox.publish(self.fd, name, {}, 100)
        self.assertEqual(os.readlink(name, dir_fd=self.fd), "absent")
