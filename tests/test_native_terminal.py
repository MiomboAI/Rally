"""Regression checks for task-bound Mac terminals. Never use the default tmux server."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tools.dispatcher import darwin, darwin_terminal, desktop, scope, terminal, terminal_stream as stream
from tools.dispatcher.store import Store


class NativeTerminal(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(scope, "STATE", root))
        self.enterContext(patch.object(darwin, "authorize"))
        self.enterContext(patch.object(darwin, "executable", return_value="tmux"))
        self.enterContext(patch.object(platform, "system", return_value="Darwin"))
        self.store = Store(root / "peer.sqlite")
        self.addCleanup(self.store.db.close)
        self.run, self.task = "a"*32, "b"*32
        self.session = "sample-" + self.task[:12] + "-g2"
        self.folder = root / self.run
        self.folder.mkdir(mode=0o700)
        self.mux = self.folder / "mux"
        self.admission = root / "admission" / self.run
        self.admission.mkdir(mode=0o700, parents=True)
        native = dict(backend=desktop.USER_BACKEND, accounts=dict(mode="existing-user", worker_uid=501),
                      launcher="/home/sample/.local/share/rally-tools/releases/" + "c"*40 + "/rally-run")
        limits = dict(desktop.LIMITS, uid_processes=100, processes=228)
        expected = dict(settings={"model": "sample"}, scope="worktree", version="1", input_digest=None)
        job = dict(order_id=self.task, project="sample", scope="worktree", harness="example", branch="branch",
                   request_origin=dict(source="node-a"), targets={"node-b": "/work"})
        self.request = dict(expected, run=self.run, worker=platform.node(), workspace="/work", branch="branch",
                            native=native, session=self.session, mib=256, order_id=self.task, harness="example")
        self.entry = dict(confined=True, native=native, limits=limits, run=self.run, verification=expected)
        self.store.submit(job)
        execute = self.store.db.execute
        execute("UPDATE task SET state='running',generation=2")
        execute("""INSERT INTO attempt(task,generation,session,run,mib,machine,sample)
            VALUES(?,2,?,?,256,'node-b',?)""", (self.task, self.session, self.run,
                                                json.dumps(dict(os="Darwin", native=native))))
        execute("INSERT INTO projection VALUES(?,'digest',100)", (self.run,))
        execute("INSERT INTO forwarded VALUES(?,101)", (self.run,))
        execute("INSERT INTO handoff VALUES(?,?)", (self.run, json.dumps(self.request)))
        attempt, = self.store.active()
        self.store.verified(attempt, dict(expected, confined=True, limits=limits, execution="native launcher"))
        self.write("approved.json", self.request)
        self.write("claimed.json", dict(at=102))

    def write(self, name, data):
        path = self.admission / name
        path.write_text(json.dumps(data))
        path.chmod(0o600)

    def fixture(self):
        sock = self.enterContext(socket.socket(socket.AF_UNIX))
        sock.bind(str(self.mux))
        self.sid = self.enterContext(patch.object(os, "getsid", return_value=42))
        with patch.object(os, "getpid", return_value=42), patch.object(os, "getppid", return_value=41):
            binding = darwin.terminal_binding(self.run, [str(self.mux), "41", "0"], "%0", Mock(pid=43))
        self.entry["terminal"] = binding
        self.write("entered.json", self.entry)
        return binding

    def refuse(self):
        with patch.object(stream, "client") as attach, patch.object(subprocess, "run") as command:
            with self.assertRaises(terminal.Unavailable):
                stream.serve(self.store, self.task, 2, 80, 24, None)
            attach.assert_not_called()
            command.assert_not_called()

    def test_identity_and_recheck(self):
        self.fixture()
        prefix, session, target, identity, verify = darwin_terminal.attachment(self.store, self.task, 2)
        self.assertEqual(prefix, ("tmux", "-N", "-f", "/dev/null", "-S", str(self.mux)))
        self.assertEqual((session, target, identity), (self.session, "%0", self.session + "_41_%0_42_0_0_0_1_1_0"))
        verify()
        self.sid.side_effect = lambda pid: 44 if pid == 43 else 42
        with self.assertRaises(terminal.Unavailable):
            verify()
        self.sid.side_effect = None
        self.store.db.execute("UPDATE task SET generation=3")
        with self.assertRaises(terminal.Unavailable):
            verify()
        self.refuse()

    def test_no_legacy_or_modified_receipt(self):
        self.write("entered.json", self.entry)
        self.refuse()
        binding = self.fixture()
        for change in (dict(terminal=None), dict(confined=False), dict(limits={}), dict(verification={}),
                       dict(run="c"*32), dict(native={}), dict(terminal=dict(binding, pane="%0;other")),
                       dict(terminal=dict(binding, watcher=True)), dict(terminal=dict(binding, socket={}))):
            with self.subTest(change=change):
                self.write("entered.json", dict(self.entry, **change))
                self.refuse()
        self.write("entered.json", self.entry)
        self.write("approved.json", dict(self.request, session="unrelated"))
        self.refuse()
        self.write("approved.json", self.request)
        (self.admission / "claimed.json").chmod(0o644)
        self.refuse()

    def test_reject_replaced_socket_and_unsafe_directory(self):
        self.fixture()
        self.folder.chmod(0o755)
        self.refuse()
        self.folder.chmod(0o700)
        other = self.folder / "other"
        self.mux.rename(other)
        self.mux.symlink_to(other)
        self.refuse()
        self.mux.unlink()
        sock = self.enterContext(socket.socket(socket.AF_UNIX))
        sock.bind(str(self.mux))
        self.refuse()

    def test_finished_or_draining(self):
        self.fixture()
        _, _, _, _, verify = darwin_terminal.attachment(self.store, self.task, 2)
        (self.folder / "finished.json").touch()
        with self.assertRaises(terminal.Unavailable):
            verify()
        self.refuse()
        self.store.db.execute("INSERT INTO draining VALUES(?)", (self.run,))
        with self.assertRaisesRegex(terminal.Unavailable, "no active"):
            verify()

    @unittest.skipUnless(platform.system() == "Linux" and shutil.which("tmux"), "needs Linux and tmux")
    def test_real_private_socket(self):
        # The dedicated watcher and echo program finish on their own.
        program = """
import json, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tools.dispatcher import darwin, scope
scope.STATE = Path.cwd().parent
child = subprocess.Popen([sys.executable, '-I', '-c', 'import select; print("ready",flush=True); select.select([0],[],[],8)'])
binding = darwin.terminal_binding(Path.cwd().name, os.environ['TMUX'].rsplit(',', 2), os.environ['TMUX_PANE'], child)
Path('binding').write_text(json.dumps(binding))
child.wait()
"""
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        subprocess.run(["tmux", "-f", "/dev/null", "-S", str(self.mux), "new-session", "-d",
                        "-s", self.session, sys.executable, "-I", "-B", "-c", program,
                        str(Path(__file__).resolve().parents[1])], env=env, cwd=self.folder,
                       check=True, capture_output=True, timeout=3)
        deadline = time.monotonic() + 3
        path = self.folder / "binding"
        while not path.exists() or not path.stat().st_size:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        self.entry["terminal"] = json.loads(path.read_text())
        self.write("entered.json", self.entry)
        prefix, session, pane, identity, verify = darwin_terminal.attachment(self.store, self.task, 2)
        with stream.client(prefix, session) as process:
            control = stream.Control(process, session, pane, identity)
            verify()
            control.snapshot((84, 24))
            self.assertEqual(control.size, (84, 24))
            verify()
            control.send(b"test")
        verify()
        self.assertIn(b"test", subprocess.check_output([*prefix, "capture-pane", "-p", "-t", pane]))
        with stream.client(prefix, session) as process:
            control = stream.Control(process, session, pane, identity)
            verify()
            control.send(b"\r")
