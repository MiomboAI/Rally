"""Synthetic Linux procfs, worker receipts, and tmux protocol. Never access a real session."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import scope, terminal
from tools.dispatcher.store import Store


class TerminalFixture(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(terminal.platform, "system", return_value="Linux"))
        self.enterContext(patch.object(scope, "STATE", root))
        self.enterContext(patch.object(scope, "CGROUPS", root / "groups"))
        self.enterContext(patch.object(terminal, "PROC", root / "proc"))
        self.home = root
        self.state = root / ".local/state/rally"
        self.state.mkdir(parents=True)
        self.store = Store(self.state / "peer.sqlite")
        self.addCleanup(self.store.db.close)
        self.run, self.task = "a" * 32, "b" * 32
        self.body = dict(action="terminal", task=self.task, generation=2)
        self.session = "sample-" + self.task[:12] + "-g2"
        self.store.submit(dict(order_id=self.task, project="sample", scope="read-only",
                               request_origin=dict(source="node-a"), targets={}))
        self.store.db.execute("UPDATE task SET state='running',generation=2")
        self.store.db.execute("""INSERT INTO attempt(task,generation,session,run,mib,sample)
            VALUES(?,2,?,?,256,?)""", (self.task, self.session, self.run, json.dumps(dict(os="Linux"))))
        self.store.db.execute("INSERT INTO projection VALUES(?,'digest',100)", (self.run,))
        self.store.db.execute("INSERT INTO forwarded VALUES(?,101)", (self.run,))
        self.attempt, = self.store.active()
        self.store.verified(self.attempt, dict(confined=True, scope="read-only", execution="supervised process"))
        folder = root / "admission" / self.run
        folder.mkdir(parents=True)
        (folder / "claimed.json").touch()
        (folder / "entered.json").write_text(json.dumps(dict(run=self.run, confined=True)))
        self.group = scope.CGROUPS / scope.unit(self.run)
        self.group.mkdir(parents=True)
        (self.group / "cgroup.events").write_text("populated 1")
        (root / self.run).mkdir()
        self.status = root / self.run / "status.json"
        self.status.write_text(json.dumps(dict(run=self.run, unit=scope.unit(self.run),
                                               cgroup=str(self.group), limits=scope.limits(256))))
        (root / self.run / "execution.json").write_text(json.dumps(dict(run=self.run, exec_verified=True)))
        for pid, child in (("42", "43"), ("43", "44")):
            directory = terminal.PROC / pid / "task" / pid
            directory.mkdir(parents=True)
            (directory / "children").write_text(child)
        self.cmdline = terminal.PROC / "42" / "cmdline"
        self.cmdline.write_bytes(b"python\0-I\0/tools/dispatcher/scope.py\0watch\0" + self.run.encode() + b"\000256\0")
        self.cgroup = self.enterContext(patch.object(scope, "group", return_value=self.group))
        self.identity = self.session + "_40_%3_42_0_0_0_1_1_0"
        self.screen = b"80 24 10 4 1\nhello\nworld\n"
        self.call = self.enterContext(patch.object(terminal.subprocess, "run", side_effect=self.invoke))

    def invoke(self, argv, **kwargs):
        self.assertNotIn("shell", kwargs)
        self.assertEqual(argv[:2], ["tmux", "-N"])
        if argv[2] == "display-message":
            self.assertEqual(argv[3:], ["-p", "-t", "=" + self.session + ":", terminal.IDENTITY])
            return subprocess.CompletedProcess(argv, 0, self.identity.encode())
        self.assertEqual(argv[2:], ["source-file", "-"])
        return subprocess.CompletedProcess(argv, 0, self.screen)

    def exchange(self, **kwargs):
        return terminal.exchange(self.store, self.body | kwargs)


class Terminal(TerminalFixture):
    def test_read_and_literal_utf8_with_reserved_tmux_characters(self):
        self.assertEqual(self.exchange(), dict(screen="hello\nworld", cols=80, rows=24,
                                               cursor_x=10, cursor_y=4, cursor_visible=True))
        self.assertNotIn(b"send-keys", self.call.call_args.kwargs["input"])
        text = "private ; $() #{format} { ' \\ ✨ 世界 -t %1"
        self.exchange(text=text)
        command = self.call.call_args.kwargs["input"].decode()
        self.assertNotIn(text, str(self.call.call_args_list))
        self.assertIn(self.identity, command)
        self.assertIn("send-keys -H -t %3 " + text.encode().hex(" "), command)
        for key in terminal.KEYS:
            self.exchange(key=key)
            self.assertIn(f"send-keys -t %3 {key}\n", self.call.call_args.kwargs["input"].decode())

    def test_reject_unsupported_grammar_before_access(self):
        for change in (dict(task=""), dict(action="list"), dict(generation=True), dict(generation=1),
                       dict(text=""), dict(text="secret\n"), dict(text="\t"), dict(text="\x1b"),
                       dict(text="é"*2049), dict(text="\ud800"), dict(text="x", key="Tab"),
                       dict(key=[]), dict(key="C-c"), dict(key="Enter; next"), dict(target="%0")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.exchange(**change)
        self.call.assert_not_called()

    def test_refuse_native_legacy_unverified_or_cancelled(self):
        with patch.object(terminal.platform, "system", return_value="Darwin"), self.assertRaisesRegex(ValueError, "Linux"):
            self.exchange()
        for query in ("UPDATE task SET why='{}'", "UPDATE task SET job='{}'", "UPDATE attempt SET finished=42",
                      "UPDATE attempt SET session='personal'", "UPDATE task SET state='cancelled'",
                      "INSERT INTO draining SELECT run FROM attempt", "DELETE FROM forwarded"):
            self.store.db.execute("SAVEPOINT test")
            self.store.db.execute(query)
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.exchange()
            self.store.db.execute("ROLLBACK TO test")
        self.call.assert_not_called()

    def test_refuse_reused_sessions_extra_panes_and_detached_descendants(self):
        original = self.identity
        for value in ("personal", original + "_1", original[:-1] + "1", original.replace("_1_1_", "_2_1_"),
                      original.replace("%3", "%3;"), original.replace("_42_", "_77_")):
            self.identity = value
            with self.assertRaises(ValueError):
                self.exchange(key="Enter")
        self.identity = original
        self.cgroup.return_value = Path("/another.scope")
        with self.assertRaises(ValueError):
            self.exchange(key="Enter")
        self.cgroup.return_value = self.group
        self.cmdline.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            self.exchange(text="x")
        self.assertTrue(all(call.args[0][2] == "display-message" for call in self.call.call_args_list))

    def test_output_bounded_and_input_never_replayed(self):
        self.screen = b"80 24 0 0 0\n" + b"x"*200000 + b"\r\x00\x1b"
        response = self.exchange()
        self.assertFalse(response["cursor_visible"])
        self.assertLessEqual(len(response["screen"]), terminal.SCREEN_LIMIT)
        self.assertEqual(set(response["screen"]), {"x"})
        self.screen = b""
        self.call.reset_mock()
        with self.assertRaises(ValueError):
            self.exchange(key="Enter")
        self.assertEqual(self.call.call_count, 2)
        self.call.side_effect = subprocess.TimeoutExpired("private", 2)
        with self.assertRaises(ValueError) as caught:
            self.exchange()
        self.assertNotIn("private", str(caught.exception))
