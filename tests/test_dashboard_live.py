"""Loopback tests for the HTTP upgrade, browser framing and opt-in peer stream."""
import base64
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from tools.dispatcher import dashboard, dashboard_demo, dashboard_live, dashboard_socket as ws
from tools.dispatcher import mesh, peer, terminal, terminal_stream, terminal_wire as wire


def masked(data, opcode=2, final=True):
    mask = os.urandom(4)
    length = len(data)
    header = bytes([opcode | (128 if final else 0), 128 | min(length, 126)])
    if length >= 126:
        header += struct.pack("!H", length)
    return header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def read(sock):
    code, length = wire.read_exact(sock, 2)
    if length == 126:
        length, = struct.unpack("!H", wire.read_exact(sock, 2))
    data = wire.read_exact(sock, length)
    return json.loads(data) if code == 129 else data


class FrameTests(unittest.TestCase):
    def test_masking_fragmentation_control_and_bounds(self):
        a, b = socket.socketpair()
        with a, b:
            a.settimeout(1)
            b.settimeout(1)
            a.sendall(masked(b"ab", final=False) + masked(b"ping", 9) + masked(b"x"*4094, 0))
            self.assertEqual(ws.receive(b), b"ab" + b"x"*4094)
            self.assertEqual(read(a), b"ping")
            a.sendall(masked(b"{}", 1))
            self.assertEqual(ws.receive(b), {})
        for data in (b"\x82\x01x", masked(b"x", 0), masked(b"a", 9, False), masked(b"x", 3),
                     masked(b"x"*4097), masked(b"a", final=False) + masked(b"b"),
                     masked(b"a"*2048, final=False) + masked(b"a"*2049, 0), masked(b"[]", 1)):
            a, b = socket.socketpair()
            with self.subTest(size=len(data)), a, b, self.assertRaises(ValueError):
                b.settimeout(1)
                a.sendall(data)
                ws.receive(b)

    def test_no_caller_selected_commands_or_tmux_names(self):
        target = dict(machine="node-a", task="b"*32, generation=2, cols=80, rows=24)
        for change in (dict(action="submit"), dict(command="attach"), dict(session="sample"),
                       dict(rows=False), dict(cols=1000), dict(generation=False)):
            with self.assertRaises(terminal.Unavailable):
                dashboard_live.request(target | change)


class LiveTerminal(unittest.TestCase):
    def start(self, server):
        self.enterContext(server)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        self.views = dashboard.Snapshots(None, 10, 2)
        self.http = self.start(dashboard.server(0, self.views))
        self.host = "%s:%d" % self.http.server_address
        self.headers = {"Host": self.host, "Origin": "http://" + self.host, "Connection": "Upgrade", "Upgrade": "websocket",
                        "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(),
                        "Sec-WebSocket-Version": "13", "Sec-WebSocket-Protocol": ws.PROTOCOL}
        task = dashboard_demo.sample(False)["tasks"][0]
        self.target = dict(machine=task["machine"], task=task["id"], generation=1, cols=80, rows=24)

    def connect(self, expected=101, **changes):
        sock = self.enterContext(socket.create_connection(self.http.server_address, timeout=3))
        headers = self.headers | changes
        lines = ["GET /api/terminal/live HTTP/1.1"] + [f"{k}: {v}" for k, v in headers.items() if v is not None]
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        response = b""
        while not response.endswith(b"\r\n\r\n"):
            response += wire.read_exact(sock, 1)
        self.assertEqual(int(response.split()[1]), expected)
        if expected == 101:
            self.assertIn(b"Sec-WebSocket-Protocol: rally.terminal.v1", response)
            sock.sendall(masked(json.dumps(self.target).encode(), 1))
        return sock

    def test_demo_and_browser_authentication(self):
        with patch.object(mesh, "Mesh") as network:
            self.connect(400, **{"Sec-WebSocket-Protocol": "wrong"})
            self.connect(400, **{"Sec-WebSocket-Key": "bad"})
            demo = self.connect()
            self.assertTrue(read(demo)["ready"])
            self.assertIn(b"Demo terminal", read(demo))
            demo.sendall(masked(b"abc"))
            self.assertEqual(read(demo), b"abc")
            demo.close()
            self.views.config = {}
            self.http.operator = "operator"
            self.connect(403, **{"Tailscale-User-Login": "operator"})
            self.https()
            for invalid in ({"Origin": None}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"},
                            {"Host": "other.example.invalid"}, {"Tailscale-User-Login": "other"},
                            {"Tailscale-User-Login": None}):
                self.connect(403, **invalid)
            network.assert_not_called()

    def https(self):
        host = "viewer.example.invalid"
        self.http.origins[host] = "https://" + host
        self.http.operator = "operator"
        self.headers.update(Host=host, Origin="https://" + host)
        self.headers["Tailscale-User-Login"] = "operator"

    def test_duplex_worker_only_after_opt_in(self):
        self.https()
        name = self.target["machine"]
        config = self.views.config = dict(members={"viewer": "A", name: "B"}, workers=[name])
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        receiver = peer.Destination(config, name, root, object())
        listener = self.start(mesh.Listener(("localhost", 0), mesh.Handler))
        listener.members = config["members"]
        listener.accept_stream = receiver.stream
        stopped = threading.Event()

        def exchange(store, task, generation, cols, rows, sock):
            wire.send(sock, dict(ready=True, cols=cols, rows=rows))
            wire.send(sock, b"\033[31mhello")
            try:
                while True:
                    wire.send(sock, wire.receive(sock))
            except EOFError:
                stopped.set()

        def local(target):
            return socket.create_connection(listener.server_address, timeout=2)

        with patch.object(mesh, "identity", return_value="viewer"), \
                patch.object(mesh.Mesh, "open_peer", side_effect=local) as connect, \
                patch.object(terminal_stream, "serve", side_effect=exchange) as serve:
            self.assertIn("not enabled", read(self.connect())["error"])
            serve.assert_not_called()
            config["terminal_hosts"] = ["viewer"]
            browser = self.connect()
            self.assertTrue(read(browser)["ready"])
            self.assertEqual(read(browser), b"\033[31mhello")
            for data in (b"test", b"\x03", b"\x1b[A", b"z"*4096):
                browser.sendall(masked(data))
                self.assertEqual(read(browser), data)
            browser.sendall(masked(b'{"cols":91,"rows":33}', 1))
            self.assertEqual(read(browser), dict(cols=91, rows=33))
            browser.sendall(masked(b'{"action":"submit"}', 1))
            self.assertIn("error", read(browser))
            self.assertTrue(stopped.wait(1))
            serve.assert_called_once()
            self.assertEqual(serve.call_args.args[1:5], (self.target["task"], 1, 80, 24))
            self.assertEqual(connect.call_count, 2)  # No new connection for keys or resize.
