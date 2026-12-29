"""Exercise owner-only dispatch over loopback and inert test receivers."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import test_peers
from tools.dispatcher import client, dashboard, dashboard_dispatch, mesh, peer


class DashboardAccess(unittest.TestCase):
    def setUp(self):
        views = dashboard.Snapshots({"members": {"laptop-a": "fixture"}}, 10, 2)
        self.http = dashboard.server(0, views, allow_submit=True)
        self.addCleanup(self.http.server_close)
        self.http.origins["example.invalid"] = "https://example.invalid"
        self.http.operator = "operator"
        self.headers = {"Host": "example.invalid", "Origin": "https://example.invalid",
                        "Tailscale-User-Login": "operator", "Sec-Fetch-Site": "same-origin",
                        "X-Rally-Dashboard": "1", "Content-Type": "application/json"}
        self.enterContext(patch.object(views, "read", return_value=b"{}"))
        self.enterContext(patch.object(mesh, "Mesh", side_effect=AssertionError("unexpected network call")))
        thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.http.shutdown)

    def request(self, action, status, headers=None, body=b"{}"):
        conn = HTTPConnection(*self.http.server_address, timeout=3)
        try:
            if action:
                conn.request("POST", "/api/dispatch/" + action, body=body, headers=headers or self.headers)
            else:
                conn.request("GET", "/api/active", headers=headers or self.headers)
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw[:180])
            self.assertIn("no-store", response.getheader("Cache-Control"))
            if status == 503:
                self.assertNotIn(b"private", raw)
            if not action:
                self.assertEqual(raw, b"{}")
                return response.getheader("X-Rally-Dispatch")
            return json.loads(raw)
        finally:
            conn.close()

    def test_owner_hint_is_per_viewer_and_both_endpoints_are_gated(self):
        self.assertEqual(self.request(None, 200), "1")
        other = {**self.headers, "Tailscale-User-Login": "viewer"}
        self.assertEqual(self.request(None, 200, other), "0")
        for action in ("preflight", "submit"):
            for key in self.headers.keys() - {"Content-Type"}:
                self.request(action, 403, {**self.headers, key: "other"})
            local = "localhost:" + str(self.http.server_port)
            local_headers = dict(self.headers, Host=local, Origin="http://" + local)
            self.request(action, 403, local_headers)
            self.request(action, 400, {**self.headers, "Content-Type": "text/plain"})
            self.request(action, 400, body=b"x" * 52000)
            self.request(action, 400, body=b"{")
            with patch.object(self.http, "operator", None):
                self.assertEqual(self.request(None, 200), "0")
                self.request(action, 403)
            with patch.object(self.http, "dispatch", None):
                self.assertEqual(self.request(None, 200), "0")
                self.request(action, 403)
            with patch.object(self.http.snapshots, "config", None):
                self.request(action, 403, local_headers)

    def test_owner_posts_reach_only_their_handler_and_hide_exception_details(self):
        with patch.object(self.http.dispatch, "preview", return_value=(200, {"ready": True})), \
                patch.object(self.http.dispatch, "submit", side_effect=OSError("private detail")):
            self.assertTrue(self.request("preflight", 200)["ready"])
            self.request("submit", 503)
            self.request("unknown", 405)

    def test_opt_in_is_explicit_and_requires_private_https(self):
        with dashboard.server(0, dashboard.Snapshots({}, 10, 2)) as default:
            self.assertIsNone(default.dispatch)
        for config, local in ((None, False), ({}, True)):
            with self.assertRaisesRegex(ValueError, "--allow-submit"):
                dashboard.run(config, port=0, interval=10, wait=2, local=local, allow_submit=True)
        entry = Path(__file__).resolve().parents[1] / "tools/rally"
        for option in ("--allow-submit", "--allow"):
            result = subprocess.run([sys.executable, "-B", "-S", entry, "dashboard", "--demo", option],
                                    capture_output=True, timeout=8, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn(option, json.loads(result.stderr)["error"])

    def test_owner_is_checked_again_after_preview(self):
        preview = dict(request=test_peers.key(), ready=True)
        with patch.object(self.http.dispatch, "preview", return_value=(200, preview)), \
                patch.object(self.http.dispatch, "submit", return_value=(202, {"pending": True})) as submit:
            key = self.request("preflight", 200, body=b'{"project":"sample"}')["request"]
            data = dict(request=key, task="private review")
            payload = json.dumps(data)
            for login in ("viewer", ""):
                self.request("submit", 403, {**self.headers, "Tailscale-User-Login": login}, payload)
            submit.assert_not_called()
            self.assertTrue(self.request("submit", 202, body=payload)["pending"])
            submit.assert_called_once_with(data)


class DashboardOrders(unittest.TestCase):
    query = test_peers.PeerOrders.query

    def setUp(self):
        test_peers.PeerOrders.setUp(self)
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(peer, "repository", return_value=Path("sample")))
        self.enterContext(patch.object(mesh, "Mesh", return_value=self.network))
        self.dispatch = dashboard_dispatch.Dispatch(SimpleNamespace(config=self.config, wait=1))
        self.options = dict(project="sample", harness=self.harness)

    def preview(self, **options):
        code, result = self.dispatch.preview(dict(self.options, **options))
        self.assertEqual(code, 200)
        self.assertEqual(result["source"], self.source)
        return result

    def test_preview_does_not_send_brief_reserve_or_pin_automatic_placement(self):
        with patch.object(self.network, "call", wraps=self.network.call) as calls:
            result = self.preview()
        self.assertTrue(result["ready"], result)
        self.assertEqual(result["target"], "node-a")
        self.assertEqual(set(result["workers"]), set(self.nodes))
        self.assertFalse(list(self.home.iterdir()))
        for call in calls.call_args_list:
            self.assertEqual(call.args[1]["body"]["action"], "load")
            self.assertNotIn("task", call.args[1]["body"])
        self.workers["node-a"].report["samples"]["node-a"]["load"] = 999
        data = dict(request=result["request"], task="private review")
        code, receipt = self.dispatch.submit(data)
        self.assertEqual(code, 200, receipt)
        self.assertEqual(receipt["target"], "node-b")
        self.assertNotIn("private", str(receipt))
        item = self.query("status", task=receipt["id"])["task"]
        self.assertTrue(item["automatic"])
        self.assertEqual(item["scope"], "read-only")
        self.assertEqual(item["source"], self.source)

    def test_blocked_preview_offers_no_submission_and_hides_transport_errors(self):
        self.workers["node-a"].report["samples"]["node-a"].update(available_mib=128, load=999)
        result = self.preview(target="node-a")
        self.assertNotIn("request", result)
        self.assertFalse(result["ready"])
        self.assertIn("memory", str(result["workers"]))
        self.assertIn("load", str(result["workers"]))
        with patch.object(self.network, "call", side_effect=OSError("private path")):
            offline = self.preview()
            self.assertNotIn("request", offline)
            self.assertNotIn("private", str(offline))
            self.assertIn("unreachable", str(offline))

    def test_provider_blockers_explain_quota_and_login_without_forwarding_worker_details(self):
        row = {"ready": False, "reasons": [
            "pool exhausted", f"{self.harness} active login or quota not verified, check rally collect",
            "provider observation stale", f"{self.harness} provider observation stale",
            f"{self.harness} provider signed out in worker runtime, private detail",
        ]}
        reasons = dashboard_dispatch._worker(row, False)["reasons"]
        self.assertIn("quota exhausted", reasons[0])
        self.assertIn("rally collect", reasons[1])
        self.assertIn("fresh provider", reasons[2])
        self.assertEqual(len(reasons), 4)
        self.assertNotIn("private", str(reasons))

    def test_recovery_messages_are_local_and_do_not_repeat_worker_paths(self):
        row = {"ready": False, "reasons": [
            f"{self.harness} active login changed during collection",
            "canonical clone missing for project",
            f"{self.harness} registration conflict needs local review /private/item",
        ]}
        reasons = dashboard_dispatch._worker(row, False)["reasons"]
        self.assertIn("Login changed", reasons[0])
        self.assertIn("Checkout missing", reasons[1])
        self.assertIn("registration", reasons[2])
        self.assertNotIn("private", str(reasons))

    def test_invalid_and_expired_confirmations_do_not_create_orders(self):
        for bad in (None, {}, [], dict(project="sample", agents=3), dict(project="sample", task="brief"),
                    dict(self.options, repo="../bad"), dict(self.options, scope="other"),
                    dict(self.options, target=self.source), dict(self.options, resume_id="session"),
                    dict(self.options, owner_order=True), dict(self.options, action="submit")):
            self.assertEqual(self.dispatch.preview(bad)[0], 400, bad)
        key = self.preview()["request"]
        confirmation = dict(request=key, task="private")
        for bad in (None, {}, dict(confirmation, target="node-b"), dict(confirmation, scope="worktree"),
                    dict(confirmation, task=" "), dict(confirmation, task="é" * 8200),
                    dict(confirmation, task="\0"), dict(confirmation, request="invalid")):
            self.assertEqual(self.dispatch.submit(bad)[0], 400)
        self.assertEqual(self.dispatch.submit(dict(confirmation, request=test_peers.key()))[0], 409)
        with patch.object(dashboard_dispatch, "time") as clock:
            clock.monotonic.return_value = float("inf")
            self.assertEqual(self.dispatch.submit(confirmation)[0], 409)
        self.assertFalse(list(self.home.iterdir()))

    def test_lost_reply_and_concurrent_retries_keep_one_task(self):
        preview = self.preview(target="node-b", scope="worktree", repo="sample")
        data = dict(request=preview["request"], task="private edits")
        call = self.network.call

        def lost(name, message):
            call(name, message)
            raise OSError("private evidence")

        with patch.object(self.network, "call", side_effect=lost):
            code, pending = self.dispatch.submit(data)
            self.assertEqual(code, 202)
            self.assertTrue(pending["pending"])
            self.assertNotIn("private", str(pending))
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, again = pool.map(self.dispatch.submit, [data, data])
        self.assertEqual(first[0], 200)
        self.assertEqual(first, again)
        self.assertEqual(first[1]["target"], "node-b")
        self.assertEqual(self.dispatch.submit(dict(data, task="changed"))[0], 409)
        receipt = client.send(self.network, self.home, data["request"], None)
        self.assertEqual(receipt["ids"], [first[1]["id"]])
        self.assertEqual(receipt["scope"], "worktree")
        self.assertEqual(len(self.query("list")["tasks"]), 1)

    def test_changed_source_and_unverified_replies_never_report_success(self):
        key = self.preview()["request"]
        data = dict(request=key, task="private review")
        with patch.object(self.network, "name", "node-b"), patch.object(client, "send") as send:
            self.assertEqual(self.dispatch.submit(data)[0], 409)
            send.assert_not_called()
        reply = dict(id=test_peers.key(), state="queued", request=key, destination="node-a", note=data["task"])
        for change in (dict(id="unknown"), dict(request=test_peers.key()), dict(destination=self.source),
                       dict(error="private error"), dict(state={"task": "private"})):
            with patch.object(client, "send", return_value=dict(reply, **change)):
                status, result = self.dispatch.submit(data)
                self.assertEqual(status, 409)
                self.assertNotIn("private", str(result))
                self.assertNotIn("id", result)
