"""A private tmux control client for one verified, running Rally attempt."""
from __future__ import annotations

from contextlib import contextmanager
import os
import platform
import re
import select
import socket
import sqlite3
import subprocess
import time

from . import terminal, terminal_wire as wire


CHUNK = 16 * 1024
LIMIT = 2 * 1024 * 1024
CHANGED = "The active Rally pane changed. Reopen the task to reconnect."
STATE = (terminal.GEOMETRY + " #{history_size} #{alternate_on} #{keypad_cursor_flag} "
         "#{mouse_standard_flag} #{mouse_button_flag} #{mouse_all_flag} #{mouse_sgr_flag} "
         "#{scroll_region_upper} #{scroll_region_lower}")


@contextmanager
def client(prefix, session):
    # Do not create a server, detach other clients or update the session environment.
    env = os.environ.copy()
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    with subprocess.Popen([*prefix, "-u", "-C", "attach-session", "-E", "-t", "=" + session],
                          env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as process:
        try:
            yield process
        finally:
            # EOF detaches our control client only. Never signal the pane or its session.
            process.stdin.close()
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                process.kill()


def screen(state, lines, initial):
    """Restore ANSI attributes, cursor and active TUI modes before streaming deltas."""
    cols, rows, x, y, cursor, _, alternate, keypad, mouse, button, motion, sgr, top, bottom = state
    prefix = b"\x1bc" if initial else b"\x1b[0m\x1b[r\x1b[2J\x1b[H"
    if initial and alternate:
        prefix += b"\x1b[?1049h"
    suffix = "\x1b[0m"
    if 0 <= top < bottom < rows:
        suffix += f"\x1b[{top+1};{bottom+1}r"
    suffix += f"\x1b[{min(y+1, rows)};{min(x+1, cols)}H"
    for mode, enabled in ((1, keypad), (25, cursor), (1000, mouse), (1002, button),
                          (1003, motion), (1006, sgr)):
        suffix += f"\x1b[?{mode}" + ("h" if enabled else "l")
    return prefix + b"\r\n".join(lines) + suffix.encode()


class Control:
    """Only generated commands enter tmux. Only this pane's bytes leave it."""
    def __init__(self, process, session, target, identity):
        self.reader = process.stdout
        self.writer = process.stdin
        os.set_blocking(self.writer.fileno(), False)
        self.session, self.target = session, target
        self.match = "#{==:" + terminal.IDENTITY + "_#{client_session}," + identity + "_" + session + "}"
        self.buffer = bytearray()
        self.output = bytearray()
        self.size = None
        self.layout = False
        self.attached = False
        self.deadline = time.monotonic() + 3
        self.reply(0)
        while not self.attached:
            self.event(self.line())

    def available(self):
        return b"\n" in self.buffer

    def read(self):
        data = self.reader.read(65536)
        if not data or len(data) + len(self.buffer) > LIMIT:
            raise terminal.Unavailable(CHANGED)
        self.buffer.extend(data)

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def line(self):
        while not self.available():
            if not select.select([self.reader], [], [], self.remaining())[0]:
                raise TimeoutError
            self.read()
        end = self.buffer.index(b"\n")
        line = bytes(self.buffer[:end])
        del self.buffer[:end+1]
        return line

    def event(self, line):
        if line.startswith(b"%output "):
            pane, sep, value = line[8:].partition(b" ")
            if pane != self.target.encode() or not sep:
                raise terminal.Unavailable(CHANGED)
            if self.size is not None:
                self.output.extend(re.sub(rb"\\([0-3][0-7]{2})", lambda m: bytes([int(m[1], 8)]), value))
                if len(self.output) > LIMIT:
                    raise terminal.Unavailable("Terminal output exceeded the stream buffer. Reconnect to refresh.")
        elif line.startswith(b"%session-changed "):
            if self.attached or line.split(b" ", 2)[-1] != self.session.encode():
                raise terminal.Unavailable(CHANGED)
            self.attached = True
        elif line.startswith(b"%layout-change "):
            self.layout = True
        elif line.startswith((b"%exit", b"%error", b"%session-renamed ", b"%pane-mode-changed ",
                              b"%window-pane-changed ", b"%window-add ", b"%window-close ",
                              b"%session-window-changed ", b"%begin ")):
            raise terminal.Unavailable(CHANGED)
        # All other notifications, including other sessions' names, stay private.

    def reply(self, count):
        # A pane can print text resembling %output, %end or any other notification.
        # Consume exactly the advertised rows before interpreting protocol lines again.
        start = self.line()
        while not start.startswith(b"%begin "):
            self.event(start)
            start = self.line()
        if not re.fullmatch(rb"%begin \d+ \d+ \d+", start):
            raise terminal.Unavailable(CHANGED)
        lines = []
        total = 0
        for _ in range(count):
            line = self.line()
            total += len(line)
            if total > LIMIT:
                raise terminal.Unavailable("Terminal screen is too large.")
            lines.append(line)
        if self.line() != b"%end " + start[7:]:
            raise terminal.Unavailable(CHANGED)
        return lines

    def command(self, command):
        # The client has no command channel to the browser. Input is only hex bytes
        # addressed directly to a verified pane, never tmux key bindings or paste buffers.
        self.deadline = time.monotonic() + 2
        data = f"if-shell -F -t {self.target} '{self.match}' {{ {command} }} {{ display-message -p changed }}\n"
        pending = memoryview(data.encode())
        while pending:
            if not select.select([], [self.writer], [], self.remaining())[1]:
                raise TimeoutError
            pending = pending[self.writer.write(pending) or 0:]
        self.reply(0)  # if-shell itself

    def send(self, data):
        if not isinstance(data, bytes) or not 1 <= len(data) <= 4096:
            raise terminal.Unavailable("Invalid terminal input size.")
        self.command(f"send-keys -H -t {self.target} " + data.hex(" "))
        self.reply(0)

    def dimensions(self):
        self.command(f"display-message -p -t {self.target} '#{{pane_width}} #{{pane_height}}'")
        width, height = map(int, self.reply(1)[0].split())
        return width, height

    def snapshot(self, size=None):
        initial = self.size is None
        history = terminal.HISTORY if initial else 0
        resize = "" if size is None else f"refresh-client -C {size[0]}x{size[1]}; "
        self.command(resize + f"display-message -p -t {self.target} '{STATE}'; "
                     f"capture-pane -ep -S -{history} -t {self.target}")
        if size is not None:
            self.reply(0)
        state = tuple(map(int, self.reply(1)[0].split()))
        cols, rows = state[:2]
        self.size = wire.dimensions(dict(cols=cols, rows=rows))
        lines = self.reply(rows + min(history, state[5]))
        self.output = bytearray(screen(state, lines, initial))


def linux_attachment(store, task, generation):
    attempt = terminal.active(store, task, generation)
    session, run, mib = attempt
    target, identity = terminal.pane(*attempt)
    pid = identity.split("_")[3]

    def verify():
        if terminal.active(store, task, generation) != attempt or not terminal.supervised(pid, run, mib):
            raise terminal.Unavailable(CHANGED)

    return ("tmux", "-N"), session, target, identity, verify


def stream(store, task, generation, sock, size):
    if platform.system() == "Darwin":
        from .darwin_terminal import attachment
    elif platform.system() == "Linux":
        attachment = linux_attachment
    else:
        raise terminal.Unavailable("Unsupported terminal platform.")
    prefix, session, target, identity, verify = attachment(store, task, generation)
    with client(prefix, session) as process:
        control = Control(process, session, target, identity)
        with store.write():
            verify()
            control.snapshot(size)
        sent = None
        check = time.monotonic() + 1
        while True:
            remaining = check - time.monotonic()
            if remaining <= 0 or control.layout:
                control.layout = False
                verify()
                if control.dimensions() != control.size:
                    control.snapshot()
                check = time.monotonic() + 1
            if control.output:
                verify()
                if control.size != sent:
                    message = dict(cols=control.size[0], rows=control.size[1])
                    if sent is None:
                        message["ready"] = True
                    wire.send(sock, message)
                    sent = control.size
                for offset in range(0, len(control.output), CHUNK):
                    wire.send(sock, bytes(control.output[offset:offset+CHUNK]))
                control.output.clear()
            ready = select.select([sock, control.reader], [], [],
                                  0 if control.available() else max(0, check - time.monotonic()))[0]
            if control.reader in ready:
                control.read()
            while control.available():
                control.event(control.line())
            if sock in ready:
                data = wire.receive(sock)
                with store.write():
                    verify()
                    if isinstance(data, dict):
                        control.snapshot(wire.dimensions(data))
                    else:
                        control.send(data)


def serve(store, task: str, generation: int, cols: int, rows: int, sock: socket.socket):
    """Run on an authenticated dashboard connection with a dedicated worker store."""
    try:
        terminal.validate(dict(action="terminal", task=task, generation=generation))
        stream(store, task, generation, sock, wire.dimensions(dict(cols=cols, rows=rows)))
    except EOFError:
        return
    except terminal.Unavailable:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            StopIteration, sqlite3.Error, subprocess.SubprocessError):
        raise terminal.Unavailable("Terminal disconnected. Reopen the task to check its current screen.") from None
