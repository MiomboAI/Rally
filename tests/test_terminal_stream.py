"""Real control-mode I/O uses a private socket and a self-expiring test program."""
from contextlib import nullcontext
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from tools.dispatcher import terminal, terminal_stream as stream, terminal_wire as wire


TASK = "b" * 32
ATTEMPT = ("sample-" + TASK[:12] + "-g2", "a" * 32, 256)


class TerminalStream(unittest.TestCase):
    def test_control_only_forwards_pinned_output_and_unescapes_once(self):
        control = object.__new__(stream.Control)
        control.target = "%3"
        control.output = bytearray()
        control.size = 70, 22
        control.attached = True
        control.event(b"%unlinked-window-add @6")
        control.event(b"%window-renamed @1 never disclose")
        control.event(rb"%output %3 \033[0m\134012\012\000test ")
        self.assertEqual(control.output, b"\x1b[0m\\012\n\x00test ")
        for line in (b"%output %30 other", b"%session-changed $1 sample",
                     b"%pane-mode-changed %3", b"%window-close @0", b"%exit"):
            with self.subTest(line=line), self.assertRaises(terminal.Unavailable):
                control.event(line)

    def test_invalid_attempt_and_geometry_precede_tmux(self):
        with patch.object(stream.platform, "system", return_value="Linux"), \
                patch.object(terminal, "active", side_effect=terminal.Unavailable("inactive")) as check, \
                patch.object(stream, "client") as attach:
            for params in (("not-an-id", 1, 80, 24), (TASK, 0, 80, 24), (TASK, 1, 0, 24),
                           (TASK, 1, True, 24), (TASK, 1, 80, "20; command")):
                with self.assertRaises(terminal.Unavailable):
                    stream.serve(None, *params, None)
            check.assert_not_called()
            with self.assertRaisesRegex(terminal.Unavailable, "inactive"):
                stream.serve(None, TASK, 2, 80, 24, None)
            attach.assert_not_called()

    def test_guarded_input_is_bounded_hex_only(self):
        control = object.__new__(stream.Control)
        control.target = "%3"
        control.command, control.reply = Mock(), Mock()
        for data in (None, "hello", b"", b"x"*4097):
            with self.assertRaises(terminal.Unavailable):
                control.send(data)
        control.command.assert_not_called()
        data = "\x02: ; #{test} \n\x03🌱".encode()
        control.send(data)
        control.command.assert_called_once_with("send-keys -H -t %3 " + data.hex(" "))

    def test_reply_contents_cannot_impersonate_control_frames(self):
        control = object.__new__(stream.Control)
        lines = [b"%end 0 1 0", b"%output %9 other", b"%begin 0 2 0"]
        control.buffer = bytearray(b"%begin 0 1 0\n" + b"\n".join(lines) + b"\n%end 0 1 0\n")
        self.assertEqual(control.reply(len(lines)), lines)
        self.assertFalse(control.buffer)
        control.buffer.extend(b"%begin 0 1 0\n%end 0 2 0\n")
        with self.assertRaises(terminal.Unavailable):
            control.reply(0)


PROGRAM = r"""
import os, select, tty, time
tty.setraw(0)
os.write(1, b"\x1b[31mhello\x1b[0m\r\n%output %9 literal\r\n%begin 0 2 0\r\nready")
end = time.monotonic() + 8
while time.monotonic() < end:
    if select.select([0], [], [], .05)[0]:
        data = os.read(0, 4096)
        if not data:
            break
        os.write(1, b"\x1b[32m" + data.hex().encode() + b"\x1b[0m")
    if os.path.exists("finished"):
        break
"""


@unittest.skipUnless(platform.system() == "Linux" and shutil.which("tmux"), "needs Linux and tmux")
class IsolatedServer(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Every call (including discovery) names our unique socket explicitly.
        popen = subprocess.Popen

        def isolated(argv, **opts):
            self.assertEqual(argv[0], "tmux")
            env = dict(opts.pop("env", os.environ))
            env.pop("TMUX", None)
            return popen(["tmux", "-S", str(self.root / "test.sock"), "-f", "/dev/null", *argv[1:]],
                         env=env, cwd=self.root, **opts)

        self.enterContext(patch.object(subprocess, "Popen", isolated))
        self.new_session(ATTEMPT[0], PROGRAM)
        self.addCleanup((self.root / "finished").touch)
        self.active = self.enterContext(patch.object(terminal, "active", return_value=ATTEMPT))
        self.enterContext(patch.object(terminal, "supervised", return_value=True))
        self.browser, self.worker = socket.socketpair()
        for sock in (self.browser, self.worker):
            self.addCleanup(sock.close)
            sock.settimeout(3)
        self.errors = []
        self.thread = threading.Thread(target=self.run_stream, daemon=True)
        self.thread.start()
        self.addCleanup(self.disconnect)
        self.assertEqual(wire.receive(self.browser), dict(ready=True, cols=80, rows=24))
        screen = wire.receive(self.browser)
        self.assertIn(b"\x1b[31mhello", screen)
        self.assertIn(b"%output %9 literal", screen)

    def new_session(self, session, program):
        subprocess.run(["tmux", "new-session", "-d", "-s", session, sys.executable, "-I", "-c", program],
                       capture_output=True, check=True, timeout=3)
        deadline = time.monotonic() + 3
        while b"ready" not in terminal.tmux("capture-pane", "-p", "-t", "=" + session + ":"):
            if time.monotonic() > deadline:
                self.fail("dedicated test program did not start")
            time.sleep(.01)

    def run_stream(self):
        try:
            stream.serve(Mock(write=nullcontext), TASK, 2, 80, 24, self.worker)
        except BaseException as exc:
            self.errors.append(exc)
        finally:
            self.worker.close()

    def disconnect(self):
        self.browser.close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def test_duplex_binary_input_and_resize_leave_program_running(self):
        self.new_session("sibling", PROGRAM.replace("hello", "unrelated"))
        data = "\x02:\r\n\t\x1b[B🌱".encode()
        wire.send(self.browser, data)
        echo = wire.receive(self.browser)
        self.assertEqual(echo, b"\x1b[32m" + data.hex().encode() + b"\x1b[0m")
        size = dict(cols=94, rows=17)
        wire.send(self.browser, size)
        self.assertEqual(wire.receive(self.browser), size)
        self.assertIn(data.hex().encode(), wire.receive(self.browser))
        self.disconnect()
        self.assertEqual(self.errors, [])
        self.assertIn(b"hello", terminal.tmux("capture-pane", "-p", "-t", "=" + ATTEMPT[0] + ":"))
        sibling = terminal.tmux("capture-pane", "-p", "-t", "=sibling:")
        self.assertIn(b"unrelated", sibling)
        self.assertNotIn(data.hex().encode(), sibling)

    def test_stale_generation_stops_input(self):
        self.active.return_value = (ATTEMPT[0], "c"*32, 256)
        wire.send(self.browser, b"private")
        self.thread.join(3)
        self.assertEqual(len(self.errors), 1)
        self.assertIsInstance(self.errors[0], terminal.Unavailable)
        self.assertNotIn(b"private".hex().encode(), terminal.tmux("capture-pane", "-p", "-t", "=" + ATTEMPT[0] + ":"))
