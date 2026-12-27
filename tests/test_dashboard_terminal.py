"""Exercise the browser and peer boundaries without reaching a running session."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tools.dispatcher import dashboard, dashboard_demo, mesh, peer, terminal


class BrowserTerminal(unittest.TestCase):
    def setUp(self):
        self.views = dashboard.Snapshots(None, 10, 1)
        self.http = dashboard.server(0, self.views)
        thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.http.shutdown)
        self.host = "%s:%d" % self.http.server_address
        self.headers = {"Host": self.host, "Origin": "http://" + self.host, "Sec-Fetch-Site": "same-origin",
                        "Content-Type": "application/json", "X-Rally-Dashboard": "1"}
        task = dashboard_demo.sample(False)["tasks"][0]
        self.target = dict(machine=task["machine"], task=task["id"], generation=1)

    def send(self, payload, status, **changes):
        headers = dict(self.headers, **changes)
        conn = HTTPConnection(*self.http.server_address, timeout=3)
        try:
            conn.request("POST", "/api/terminal", body=json.dumps(payload), headers=headers)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return json.loads(response.read())
        finally:
            conn.close()

    def test_demo_is_bounded_and_never_uses_mesh(self):
        with patch.object(mesh, "Mesh") as network:
            self.send(self.target, 200)
            self.send(dict(self.target, text="some literal input"), 200)
            self.assertIn("some literal input", self.send(self.target, 200)["screen"])
            self.send(dict(self.target, generation=2), 409)
            for extra in (dict(generation=True), dict(text="x", key="Enter"), dict(action="submit"),
                          dict(text="\n"), dict(key="C-c"), dict(command="abc")):
                self.send(dict(self.target, **extra), 409)
            self.send(dict(self.target, text="x"*26000), 400)
            network.assert_not_called()
        view = json.loads(self.views.read(False))
        self.assertTrue(view["tasks"][0]["harness_label"])
        self.assertNotIn("some literal input", str(view))

    def test_terminal_hint_is_per_viewer_even_on_identical_cached_metadata(self):
        self.views.config = {}
        self.http.operator = "operator"
        private = "viewer.example.invalid"
        self.http.origins[private] = "https://" + private
        # A same-origin browser GET can omit Origin. Terminal POSTs still require it.
        with patch.object(self.views, "read", return_value=b"{}"):
            for host, login, owner, allowed in ((private, "operator", "operator", "1"),
                                                (private, "someone", "operator", "0"),
                                                (self.host, "operator", "operator", "0"),
                                                (private, "operator", None, "no-owner")):
                self.http.operator = owner
                with self.subTest(host=host, login=login, owner=owner):
                    conn = HTTPConnection(*self.http.server_address, timeout=3)
                    try:
                        headers = dict(self.headers, Host=host, **{"Tailscale-User-Login": login})
                        headers.pop("Origin")
                        conn.request("GET", "/api/active", headers=headers)
                        reply = conn.getresponse()
                        self.assertEqual(reply.status, 200)
                        self.assertEqual(reply.getheader("X-Rally-Terminals"), allowed)
                        self.assertEqual(reply.read(), b"{}")
                    finally:
                        conn.close()
            self.send(self.target, 403, Host=private, Origin=self.http.origins[private],
                      **{"Tailscale-User-Login": "operator"})
            self.http.operator = "operator"
            self.headers.pop("Origin")
            self.send(self.target, 403, Host=private, **{"Tailscale-User-Login": "operator"})

    def test_owner_origin_and_peer_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mesh.Mesh, "call") as call, \
                patch.object(terminal, "exchange") as exchange:
            name = self.target["machine"]
            config = self.views.config = dict(members={"browser": "A", name: "B"}, workers=[name])
            receiver = peer.Destination(config, name, Path(tmp), object())
            call.side_effect = lambda machine, msg: receiver.accept("browser", msg)
            self.send(self.target, 403)
            self.http.operator = "operator"
            self.send(self.target, 403, **{"Tailscale-User-Login": "operator"})
            host = "viewer.example.invalid"
            self.http.origins[host] = "https://" + host
            self.headers.update(Host=host, Origin=self.http.origins[host])
            self.send(self.target, 403)
            self.headers["Tailscale-User-Login"] = "operator"
            for invalid in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "null"}, {"Host": self.host},
                            {"X-Rally-Dashboard": "0"}, {"Tailscale-User-Login": "other"}):
                self.send(self.target, 403, **invalid)
            call.assert_not_called()
            self.send(self.target, 409)
            exchange.assert_not_called()
            config["terminal_hosts"] = ["browser"]
            exchange.return_value = dict(screen="safe", cols=80, rows=25, cursor_x=0, cursor_y=3,
                                         cursor_visible=True, hidden="private")
            result = self.send(dict(self.target, key="Tab"), 200)
            self.assertEqual(result["screen"], "safe")
            self.assertNotIn("hidden", result)
            exchange.assert_called_once()
            self.assertEqual(exchange.call_args.args[1]["key"], "Tab")
            call.reset_mock()
            call.side_effect = TimeoutError("private")
            self.assertNotIn("private", str(self.send(dict(self.target, text="hello"), 503)))
            call.assert_called_once()
            call.side_effect = None
            call.return_value = dict(request="wrong", destination=name, terminal=exchange.return_value)
            self.send(self.target, 409)

    def test_roster_only_accepts_distinct_enrolled_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "roster.json"
            for hosts in ("viewer", ["absent"], ["viewer", "viewer"]):
                path.write_text(json.dumps(dict(members={"viewer":"A"}, terminal_hosts=hosts)))
                with self.assertRaises(ValueError):
                    mesh.registry(path)
