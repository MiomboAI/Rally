"""Read-only fleet history, task lookups and explicit partial coverage."""
from collections import Counter
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import client, dashboard, intake, mesh
from tools.dispatcher.store import Store


class FleetHistory(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.network = mesh.Mesh(dict(members={"node-a": "first", "node-b": "second", "laptop-a": "third"},
                                      workers=["node-a", "node-b"]))
        self.network.call = self.call
        self.calls = []

    def call(self, name, request):
        body = request["body"]
        if body["action"] == "load":
            return dict(machine=name, state="busy", slots=1, occupied=1)
        self.calls.append((name, body.copy()))
        store = Store(self.home / name)
        try:
            return intake.view(store, before=body.get("before"), include_finished=body.get("all"))
        finally:
            store.db.close()

    def seed(self, name, size, *, active=False):
        store = Store(self.home / name)
        try:
            with store.write():
                ids = [store.submit(dict(project="sample", workflow="first" if i == 0 else "second",
                                         request_origin=dict(source="laptop-a", target=name)))
                       for i in range(size)]
                if not active:
                    store.db.execute("UPDATE task SET state='succeeded'")
            return ids
        finally:
            store.db.close()

    def listing(self, **options):
        return client.send(self.network, self.home, "a"*32, dict(action="list", **options))

    def test_dashboard_history_walks_each_worker_independently_without_losing_rows(self):
        limit = mesh.HISTORY_PAGES * intake.PAGE
        ids = self.seed("node-a", 2 * limit + 5) + self.seed("node-b", limit + 6)
        self.assertFalse(self.listing()["tasks"])
        self.calls.clear()
        view = dashboard.snapshot(self.network, self.home, True)
        self.assertEqual(Counter(n for n, _ in self.calls), {"node-a": mesh.HISTORY_PAGES,
                                                          "node-b": mesh.HISTORY_PAGES})
        found = [t["id"] for t in view["tasks"]]
        self.assertEqual(len(found), 2 * limit)
        view = dashboard.snapshot(self.network, self.home, True, before=view["before"])
        found.extend(t["id"] for t in view["tasks"])
        self.calls.clear()
        view = dashboard.snapshot(self.network, self.home, True, before=view["before"])
        self.assertEqual([n for n, _ in self.calls], ["node-a"])
        found.extend(t["id"] for t in view["tasks"])
        self.assertCountEqual(found, ids)
        self.assertIsNone(view["before"])

    def test_active_view_is_complete_and_history_cursor_survives_empty_filtered_page(self):
        size = mesh.HISTORY_PAGES * intake.PAGE + 1
        ids = self.seed("node-a", size, active=True)
        self.seed("node-b", 0)
        self.assertCountEqual([t["id"] for t in self.listing()["tasks"]], ids)
        first = self.listing(all=True, workflow="first")
        self.assertFalse(first["tasks"])
        cursor = first["before"]
        last = self.listing(all=True, workflow="first", before=cursor)
        self.assertEqual([t["id"] for t in last["tasks"]], ids[:1])
        self.assertIsNone(last["before"])
        self.calls.clear()
        with self.assertRaisesRegex(ValueError, "requires list --all"):
            self.listing(before=cursor)
        for bad in (cursor, "40", "0", "", -3):
            with self.assertRaisesRegex(ValueError, "invalid --before"):
                self.listing(all=True, before=bad)
        self.network.members["node-a"] = "changed"
        with self.assertRaisesRegex(ValueError, "invalid --before"):
            self.listing(all=True, before=cursor, workflow="first")
        self.assertFalse(self.calls)

    def test_failed_later_page_retains_rows_and_original_reason(self):
        task = {"id": "c"*32, "created": 1}
        for pending in (True, False):
            def call(name, request):
                if name == "node-b":
                    return dict(error="wrong destination")
                if "before" in request["body"]:
                    return dict(error="worker unavailable", pending=pending)
                return dict(tasks=[task], before=80)
            self.network.call = call
            listing = self.listing(all=True)
            self.assertEqual(listing["tasks"], [task])
            self.assertEqual(listing["unavailable"], {"node-a": "worker unavailable",
                                                      "node-b": "wrong destination"})
            self.assertIsNotNone(listing["before"])

    def test_error_replies_and_offline_state_do_not_depend_on_cache_permissions(self):
        self.network.call = lambda *args: dict(error="wrong destination")
        with patch.object(client.mailbox, "directory", side_effect=PermissionError):
            view = dashboard.snapshot(self.network, self.home, False)
        for name in self.network.workers:
            self.assertEqual(view["unavailable"][name], dict(tasks="wrong destination", load="wrong destination"))
            self.assertEqual(view["machines"][name]["state"], "offline")
        self.assertNotIn("laptop-a", view["unavailable"])

    def test_individual_lookups_skip_history_and_never_return_private_status(self):
        task_id = "d"*32
        def call(name, request):
            self.assertEqual(request["body"], dict(action="status", task=task_id))
            return dict(task=dict(id=task_id, state="succeeded", session="private-only"),
                        resume=dict(id="private-only"), attempts=[dict(session="private-only")])
        self.network.call = call
        view = dashboard.snapshot(self.network, self.home, True, task=task_id)
        self.assertEqual(view["tasks"], [dict(id=task_id, state="succeeded", guidance=dict(
            version=1, state="complete", actor="none", action="none", next="The task finished.", reason=None))])
        self.assertNotIn("private-only", json.dumps(view))
