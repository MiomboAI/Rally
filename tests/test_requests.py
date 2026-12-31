"""Direct order intake and automated report collection with isolated local transports."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.conformance_fixture import deployment
from tools.dispatcher import intake, mailbox, orders, relay, reports, routes, worker
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store

TOOLS = Path(__file__).resolve().parents[1] / "tools"
KEY = "a" * 32


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config, self.samples = deployment(self.root)
        self.nodes = self.config["nodes"]
        self.nodes["node-c"] = dict(self.nodes["node-a"])
        for node in self.nodes.values():
            node["requests"] = True
        self.job = self.config["jobs"]["sample"]
        del self.config["jobs"]
        self.job["targets"]["node-c"] = "/home/operator/projects/sample/worktrees/sample-c"
        self.db = self.root / "dispatcher.sqlite"
        self.store = Store(self.db)
        self.addCleanup(self.store.db.close)
        self.body = dict(action="submit", task="private purpose", project="sample", target="node-a",
                         harness=self.job["harness"], model="sample")

    def ask(self, body=None, *, source="node-b", project="", key=KEY, age=0):
        item = dict(at=time.time() - age, body=body or self.body)
        return intake.respond(self.store, self.config, source, project, key, item)

    def test_direct_order_exact_target_and_fleet_visibility(self):
        reply = self.ask()
        task = reply["id"]
        row = self.store.get(task)
        self.assertEqual(row["state"], "queued")
        self.store.plan(task, orders.destinations(row["job"], self.nodes, self.samples))
        self.assertEqual(list(self.store.get(task)["job"]["targets"]), ["node-a"])
        summary = self.ask(dict(action="list"), source="node-c")
        self.assertEqual(summary, intake.view(self.store))
        task_view, = summary["tasks"]
        self.assertEqual((task_view["source"], task_view["target"]), ("node-b", "node-a"))
        self.assertIsNone(task_view["machine"])
        self.assertNotIn("private purpose", json.dumps(summary))
        self.assertNotIn("worktrees", json.dumps(summary))
        attempt = self.store.reserve(task, self.nodes, self.samples)
        self.assertEqual(attempt["machine"], "node-a")
        response = self.ask(dict(action="status", task=task), source="node-c")
        self.assertEqual(response["task"]["state"], "running")
        self.assertEqual(response["attempts"][0]["machine"], "node-a")
        self.store.finish(attempt, failure="private diagnostic")
        self.assertEqual(intake.view(self.store)["tasks"], [])
        summary = self.ask(dict(action="list", all=True))
        self.assertEqual(summary["tasks"][0]["state"], "failed")
        self.assertNotIn("private diagnostic", json.dumps(summary))

    def test_envelope_and_identity_refusals(self):
        for index, bad in enumerate([dict(target="../worker"), dict(project="../other"), dict(fast=0),
                                     dict(command="other"), dict(source="node-a"), dict(profile="missing"),
                                     dict(target=None), dict(agents=0), dict(agents=True), dict(worktree="/tmp")]):
            self.assertIn("error", self.ask({**self.body, **bad}, key=f"{index:032x}"))
        self.assertIn("error", self.ask(project="other"))
        self.assertIn("error", self.ask(source="unknown"))
        self.assertIn("error", self.ask(key="c"*32, age=-1000))
        self.assertIn("error", self.ask(dict(action="cancel")))
        self.assertIn("error", self.ask(dict(action="status", task="not-an-id")))
        self.assertEqual(self.store.queue(), [])

    def test_six_members_are_atomic_private_and_idempotent(self):
        order = dict(self.body, agents=6, scope="read-only", effort="ultra", fast=True, persistent=True)
        receipt = self.ask(order)
        self.assertEqual(self.ask(order)["ids"], receipt["ids"])
        self.assertEqual(len(set(receipt["ids"])), 6)
        for i, identity in enumerate(receipt["ids"], 1):
            job = self.store.get(identity)["job"]
            self.assertEqual((job["member"], job["group"]), (i, receipt["id"]))
            self.assertTrue(job["owner_order"] and job["ultra_authorization"])
            self.assertTrue(job["persistent"] and job["fast"])
        self.assertEqual(len(self.store.queue()), 6)
        self.assertNotIn("private purpose", json.dumps(intake.view(self.store)))

    def test_all_origins_can_target_any_worker(self):
        for source in self.nodes:
            for i, target in enumerate(self.job["targets"]):
                receipt = self.ask(dict(self.body, target=target), source=source, key=f"{i:032x}")
                self.assertEqual(receipt["target"], target)
        self.assertEqual(len(self.store.queue()), 6)

    def test_configuration_and_route_identity(self):
        adapter = routes.Routes(self.config)
        for response in [dict(worker="node-c", os="Darwin", messages=[]),
                         dict(worker="node-b", os="Linux", messages=[]),
                         dict(worker="node-b", os="Darwin", messages=[{"source": "node-c"}])]:
            with patch.object(adapter, "request", return_value=response), self.assertRaises(ValueError):
                relay.poll(adapter, "node-b", [])
        self.nodes["node-a"]["worker_name"] = "node-b"
        with self.assertRaises(ValueError):
            routes.Routes(self.config)

    def test_idempotent_after_lost_receipt_expiration_and_changed_arguments(self):
        task = self.ask()["id"]
        self.assertEqual(self.ask(age=300)["id"], task)
        self.assertIn("error", self.ask(dict(self.body, target="node-c")))
        self.assertEqual(len(self.store.queue()), 1)
        self.assertNotEqual(self.ask(source="node-a")["id"], task)
        self.assertIn("id", self.ask(key="b"*32, age=3600))

    def test_concurrent_calls_and_transaction_rollback(self):
        def send(_):
            store = Store(self.db)
            try:
                return intake.submit(store, self.config, "node-b", "", KEY, self.body, time.time())["id"]
            finally:
                store.db.close()
        with ThreadPoolExecutor(max_workers=5) as pool:
            ids = set(pool.map(send, range(10)))
        self.assertEqual(len(ids), 1)
        self.store.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON submission
                              BEGIN SELECT RAISE(ABORT,'simulated interruption'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.ask(key="b"*32)
        self.assertEqual(len(self.store.queue()), 1)

    def test_unavailable_worker_preserves_original_order(self):
        task = self.ask()["id"]
        adapter = routes.Routes(self.config)
        with patch.object(adapter, "probe", return_value=self.samples | {"node-a": {"error": "offline"}}):
            Engine(self.store, adapter, self.root).cycle()
        self.assertEqual(self.store.get(task)["state"], "queued")
        self.assertIn("blocker", self.ask(dict(action="status", task=task))["task"])

    def test_pagination_includes_every_task_and_desk_jobs(self):
        tasks = [self.store.submit(dict(self.job, profile="sample")) for _ in range(43)]
        found, before = [], None
        while True:
            page = intake.view(self.store, before=before)
            found.extend(t["id"] for t in page["tasks"])
            self.assertTrue(all(t["source"] == "coordinator" for t in page["tasks"]))
            before = page["before"]
            if before is None:
                break
        self.assertEqual(found, list(reversed(tasks)))

    def test_retired_mailbox_does_not_create_new_tasks(self):
        item = dict(at=time.time(), body=self.body)
        message = dict(request=KEY, project="", item=item)
        reply, = relay.answers(self.store, self.config, "node-b", [message])
        self.assertIn("tools/rally submit", reply["reply"]["error"])
        self.assertFalse(self.store.queue())
        self.assertFalse(self.store.rows("SELECT * FROM submission"))

    def test_mailbox_recovery_and_path_handling(self):
        home = self.root / "home"
        home.mkdir()
        with patch.dict(os.environ, {"XDG_STATE_HOME":str(home / ".cache/rally-sandbox/sample/state")}):
            self.assertTrue(mailbox.send(home, KEY, self.body, 0)["pending"])
            with self.assertRaises(ValueError):
                mailbox.send(home, KEY, dict(self.body, profile="different"), 0)
            self.assertFalse(list(mailbox.pending(home, "", 1)))
            message, = mailbox.pending(home, "sample", 1)
            task = self.ask(project="sample")["id"]
            replies = relay.answers(self.store, self.config, "node-b", [message])
            self.assertEqual(replies[0]["reply"]["id"], task)
            changed = dict(message, item=dict(message["item"], body=dict(self.body, target="node-c")))
            refusal, = relay.answers(self.store, self.config, "node-b", [changed])
            self.assertIn("different arguments", refusal["reply"]["error"])
            params = dict(worker="node-b", os="Darwin", projects=["sample"], replies=replies)
            with patch.object(mailbox, "WAIT", 0), patch("platform.node", return_value="node-b"), \
                    patch("platform.system", return_value="Darwin"), patch.object(Path, "home", return_value=home):
                for _ in range(2):
                    self.assertEqual(worker.execute("exchange", params)["messages"], [])
                with self.assertRaises(ValueError):
                    worker.execute("exchange", dict(params, worker="node-c"))
            self.assertEqual(mailbox.send(home, KEY, None, 0)["id"], self.store.queue()[0]["id"])
        (home / ".local").symlink_to(self.root)
        with self.assertRaises(OSError), mailbox.directory(home, create=True):
            self.fail("followed redirected state")
        with self.assertRaises(ValueError):
            mailbox.send(home, "../other", self.body, 0)

    def test_stalled_report_deliveries_cannot_starve_new_acknowledgements(self):
        folder = self.root / "projects/rally/reports"
        folder.mkdir(parents=True)
        for i in range(reports.BATCH):
            (folder / f"sample-{i}.md").write_text("before")
        receipts, _ = reports.register(self.store, "node-b", reports.exchange(self.root, []))
        self.assertEqual(len(receipts), reports.BATCH)
        for report in folder.glob("*.md"):
            report.write_text("after")
        (folder / "sample-next.md").write_text("new")
        changed = reports.exchange(self.root, receipts)
        fresh, alerts = reports.register(self.store, "node-b", changed)
        self.assertEqual(len(alerts), reports.BATCH)
        self.assertEqual(fresh[0]["id"], "sample-next")
        reports.exchange(self.root, fresh)
        self.assertTrue((folder / "sample-next.ack").is_file())
        self.assertFalse((folder / "sample-0.ack").exists())
        self.assertEqual(self.store.rows("SELECT body FROM finding WHERE id='sample-0'")[0]["body"], "before")

    def test_registration_is_enough_to_initiate(self):
        for node in self.nodes.values():
            node.pop("requests", None)
        self.assertIn("id", self.ask())


# Each source has a separate home. Transport supports both registered protocols.
# No placement evidence or launch helper is supplied, so no attempt can run.
HELPER = """
import json, os, platform, shlex, sys
tools, home, identity, system = sys.argv[1:5]
framed = len(sys.argv) == 5
line = sys.stdin.readline().removeprefix('RUN ') if framed else sys.argv[5]
cmd = shlex.split(line)
if cmd[3] != "exchange":
    raise SystemExit(1)
sys.path.insert(0, tools)
os.environ["HOME"] = home
from dispatcher import worker, mailbox
platform.node = lambda: identity
platform.system = lambda: system
mailbox.WAIT = .5
result = worker.execute(cmd[3], json.loads(cmd[4]))
print("RC=0\\nSTDOUT:" if framed else "", json.dumps(result), "__END__" if framed else "")
"""


class RelayProcessTests(unittest.TestCase):
    def test_report_pull_and_ack_on_every_registered_node_across_reload(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        desk = tmp / "workspace/rally"
        desk.mkdir(parents=True)
        root = desk / ".dispatcher"
        path = desk / "dispatcher.json"
        config, _ = deployment(desk)
        config.update(desk_root=str(desk), state=str(root), desk_name=os.uname().nodename, interval=.4)
        config["nodes"]["node-c"] = dict(config["nodes"]["node-a"])
        config.pop("jobs")
        config["nodes"]["node-b"]["protocol"] = "run"
        for name, node in config["nodes"].items():
            (tmp / name).mkdir()
            node.update(helper=[sys.executable, "-I", "-B", "-c", HELPER,
                                               str(TOOLS), str(tmp / name), name, node["os"]])
        inboxes = {name: tmp / name / "projects/rally/reports" for name in config["nodes"]}
        for name, inbox in inboxes.items():
            inbox.mkdir(parents=True)
            (inbox / "sample.md").write_text("private review request " + name)
        old = tmp / "node-b"
        mailbox.send(old, KEY, dict(action="submit", profile="retired"), 0)
        path.write_text(json.dumps(config))

        def command(home, *args, expected=0):
            run = subprocess.run([sys.executable, "-I", "-B", *args], capture_output=True,
                                 cwd=tmp, env=dict(os.environ, HOME=str(home), XDG_STATE_HOME=""),
                                 timeout=12, text=True)
            self.assertEqual(run.returncode, expected, (run.stdout, run.stderr))
            return json.loads(run.stdout)

        def control(*args):
            return command(tmp, TOOLS / "dispatch.py", "--config", path, *args)

        def await_records(count):
            deadline = time.monotonic() + 12
            while True:
                records = control("reports")
                if len(records) == count and all(r["delivered"] for r in records):
                    return records
                self.assertLess(time.monotonic(), deadline, records)
                time.sleep(.1)

        try:
            pid = control("start")["pid"]
            records = await_records(len(inboxes))
            self.assertEqual({r["source"] for r in records}, set(inboxes))
            for record in records:
                name = record["source"]
                ack = json.loads((inboxes[name] / "sample.ack").read_text())
                self.assertEqual((ack["id"], ack["source"], ack["status"]), ("sample", name, "registered"))
                digest = hashlib.sha256(("private review request " + name).encode()).hexdigest()
                self.assertEqual(ack["digest"], digest)
                self.assertEqual(record["digest"], digest)
                self.assertNotIn("private review request", json.dumps([ack, record]))
                self.assertLess(record["delivered"] - record["created"], 120)
            self.assertIn("tools/rally submit", mailbox.send(old, KEY, None, 2)["error"])
            self.assertFalse(control("queue"))
            self.assertFalse(control("history"))
            config["default_mib"] = 512
            path.write_text(json.dumps(config))
            deadline = time.monotonic() + 8
            latest = root / "latest.json"
            while not latest.exists() or not json.loads(latest.read_text()).get("config_reloaded_at"):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.1)
            self.assertEqual(control("service-status")["pid"], pid)
            (inboxes["node-b"] / "later.md").write_text("fresh report")
            records = await_records(len(inboxes) + 1)
            self.assertTrue((inboxes["node-b"] / "later.ack").is_file())
            self.assertEqual(sum(r["id"] == "later" for r in records), 1)
            self.assertFalse(control("history"))
        finally:
            control("stop")
            deadline = time.monotonic() + 8
            while control("service-status")["running"]:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.1)
