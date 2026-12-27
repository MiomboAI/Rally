"""Inventory HTTP, dashboard fan-out and receiver integration, with local fixtures."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from tools.dispatcher import dashboard, mesh, peer


class InventoryAPI(unittest.TestCase):
    def setUp(self):
        # Fixture libraries and registries are private even with a shared default mask.
        self.addCleanup(os.umask, os.umask(0o077))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        state = self.home / ".local/state/rally"
        state.mkdir(mode=0o700, parents=True)
        self.skill = self.home / ".agents/skills/outline"
        self.skill.parent.mkdir(mode=0o700, parents=True)
        library = ".local/share/rally-library/outline"
        source = self.home / library
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("private-content")
        catalog = state / "inventory-catalog.json"
        catalog.write_text(json.dumps([dict(kind="skill", harness="shared", name="outline", source=library)]))
        catalog.chmod(0o600)
        config = mesh.validate_registry(dict(members={"ui": "a", "worker": "b", "absent": "c"},
                                             workers=["worker", "absent"], inventory_hosts=["ui"],
                                             node={"os": "Linux"}))
        self.receiver = peer.Destination(config, "worker", state, {"sample": {}})
        self.enterContext(patch.object(Path, "home", return_value=self.home))

        def route(network, name, message):
            if name == "absent":
                raise OSError("private-connection")
            return self.receiver.accept("ui", message)

        self.enterContext(patch.object(mesh.Mesh, "call", route))
        views = dashboard.Snapshots(config, interval=10, wait=1)
        self.addCleanup(views.close)
        http = self.http = dashboard.server(0, views)
        self.addCleanup(http.server_close)
        http.origins["example.invalid"] = "https://example.invalid"
        http.operator = "operator"
        self.headers = {"Host": "example.invalid", "Origin": "https://example.invalid",
                        "Sec-Fetch-Site": "same-origin", "Tailscale-User-Login": "operator",
                        "X-Rally-Dashboard": "1", "Content-Type": "application/json"}
        thread = threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(http.shutdown)

    def request(self, body=None, code=200, headers=None):
        conn = HTTPConnection(*self.http.server_address, timeout=5)
        try:
            conn.request("GET" if body is None else "POST", "/api/inventory",
                         None if body is None else json.dumps(body), headers or self.headers)
            reply = conn.getresponse()
            raw = reply.read()
            self.assertEqual(reply.status, code, raw[:200])
            self.assertIn("no-store", reply.getheader("Cache-Control"))
            for private in (str(self.home), "private-", "rally-library"):
                self.assertNotIn(private.encode(), raw)
            return json.loads(raw) if code == 200 else None
        finally:
            conn.close()

    def selection(self, action="install"):
        data = self.request()
        self.assertEqual(list(data["unavailable"]), ["absent"])
        row = next(r for r in data["machines"]["worker"]["rows"] if r["name"] == "outline")
        self.assertIn(action, row["actions"])
        return dict(machine="worker", action=action, request=uuid.uuid4().hex,
                    **{k: row[k] for k in ("kind", "name", "harness", "token")})

    def test_read_change_and_receipt(self):
        self.enterContext(patch("tools.dispatcher.inventory_catalog.sys.platform", "linux"))
        selection = self.selection()
        result = self.request(selection)
        self.assertTrue(result["ok"])
        self.assertTrue(self.skill.is_symlink())
        self.assertEqual(self.request(selection), result)
        self.assertTrue(self.request(self.selection("uninstall"))["ok"])
        self.assertFalse(self.skill.is_symlink())
        data = self.request()
        self.assertEqual([r["action"] for r in data["changes"]], ["uninstall", "install"])
        self.assertNotIn("token", json.dumps(data["changes"]))

    def test_independent_access_and_read_only_local(self):
        for key in ("Tailscale-User-Login", "X-Rally-Dashboard", "Origin", "Sec-Fetch-Site"):
            headers = {**self.headers, key: "other"}
            self.request(code=403, headers=headers)
            self.request({}, 403, headers)
        headers = {"X-Rally-Dashboard": "1"}
        self.request(code=403, headers=headers)
        self.http.inventory_local = True
        local = self.request(headers=headers)
        self.assertFalse(local["writable"])
        self.assertNotIn("token", json.dumps(local))
        self.request({}, 403, headers)
        self.receiver.config.update(terminal_hosts=["ui"], inventory_hosts=[])
        self.assertIn("worker", self.request()["unavailable"])
        with self.assertRaises(ValueError):
            mesh.validate_registry(dict(members={"ui": "a"}, inventory_hosts=["unknown"]))

    def test_cannot_forward_paths_or_send_to_an_initiator(self):
        selection = self.selection()
        for extra in (dict(command="example"), dict(source="example"), dict(machine="ui"),
                      dict(name="../example"), dict(token="bad"), dict(request="bad")):
            self.request(dict(selection, **extra), 409)
        self.assertFalse(self.skill.is_symlink())
        self.assertFalse(self.request()["changes"])
