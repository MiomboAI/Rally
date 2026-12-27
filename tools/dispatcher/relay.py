"""Collect private reports and resolve historical mailbox requests on the automation cycle."""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time

from . import intake, mailbox, reports, scope, supervision
from .engine import ERRORS
from .store import Store


def poll(routes, name, replies, acks=None):
    node = routes.nodes[name]
    identity = node.get("worker_name", name)
    args = dict(worker=identity, os=node["os"], projects=[], replies=replies, acks=acks or [])
    result = routes.request(name, "exchange", args, timeout=mailbox.WAIT + 9)
    if (not isinstance(result, dict) or result.get("worker") != identity or result.get("os") != node["os"]
            or not isinstance(result.get("messages"), list) or len(result["messages"]) > mailbox.BATCH):
        raise ValueError("unverified request exchange")
    for entry in result["messages"]:
        if (not isinstance(entry, dict) or set(entry) != {"request", "project", "item"}
                or not isinstance(entry["request"], str) or not mailbox.KEY.fullmatch(entry["request"])
                or not isinstance(entry["project"], str)
                or entry["project"] and not mailbox.SLUG.fullmatch(entry["project"])
                or len(json.dumps(entry["item"], separators=(",", ":"))) > mailbox.MAX_REQUEST):
            raise ValueError("invalid worker message")
    return result["messages"], result.get("reports")


def historical(store, config, name, project, key, item):
    """Only recover an existing submission. A legacy mailbox cannot launch work."""
    body = item.get("body") if isinstance(item, dict) else None
    action = body.get("action") if isinstance(body, dict) else None
    if action in ("list", "status"):
        return dict(intake.respond(store, config, name, project, key, item),
                    notice="Historical desk tasks only, use tools/rally list for all peers")
    if action == "submit":
        rows = store.rows("SELECT body,task,refusal FROM submission WHERE source=? AND request=?", name, key)
        if rows:
            row = rows[0]
            if row["body"] != json.dumps([project, body], sort_keys=True):
                return dict(error="request ID already used with different arguments")
            if row["refusal"]:
                return dict(error=row["refusal"])
            return intake.receipt(store, row["task"])
    return dict(error="Legacy requests cannot start work. Use tools/rally submit --project PROJECT --task TASK")


def answers(store, config, name, messages):
    replies = []
    for message in messages:
        project, key = message["project"], message["request"]
        reply = historical(store, config, name, project, key, message["item"])
        reply["request"] = key
        if len(json.dumps(reply, separators=(",", ":"))) >= mailbox.MAX_REPLY:
            reply = dict(request=key, error="response too large")
        replies.append(dict(project=project, reply=reply))
    return replies


class Relay:
    """One bounded long poll per enabled origin. Each thread owns a separate SQLite connection."""

    def __init__(self, root):
        self.root = root
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.threads = {}
        self.health = {}
        self.routes = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stopped.set()
        for thread in self.threads.values():
            thread.join()

    def configure(self, routes):
        with self.lock:
            self.routes = routes
            self.health.clear()
            for name in routes.nodes:
                if name not in self.threads:
                    thread = threading.Thread(target=self._run, args=(name,), name="request-" + name)
                    self.threads[name] = thread
                    thread.start()

    def report(self):
        with self.lock:
            return {k: self.health.get(k, {"starting": True}) for k in self.routes.nodes}

    def publish(self):
        # Exchange health is evidence on its own clock: relay threads poll
        # independently of placement latency, so publish each update to
        # requests.json instead of only snapshotting into latest.json at
        # cycle end, where a long cycle aged fresh exchanges past the
        # conformance bound on every node.
        try:
            with self.write_lock:
                scope.atomic(self.root / "requests.json", self.report())
        except OSError:
            pass  # Evidence file only; the exchange itself already happened.

    def _run(self, name):
        while not self.stopped.is_set():
            try:
                if supervision._enabled(self.root) is False:
                    return
                store = Store(self.root / "dispatcher.sqlite")
                try:
                    self._exchange(name, store)
                finally:
                    store.db.close()
            except (*ERRORS, sqlite3.Error, OverflowError, AttributeError) as exc:
                with self.lock:
                    alerts = [["exchange", "report pickup failed, retrying in three seconds"]]
                    self._health(name, alerts, error=type(exc).__name__)
                self.publish()
                self.stopped.wait(3)

    def _health(self, name, alerts, **details):
        if alerts and self.health.get(name, {}).get("report_alerts") != alerts:
            print(json.dumps(dict(source=name, report_alerts=alerts)), file=sys.stderr, flush=True)
        self.health[name] = dict(at=time.time(), report_alerts=alerts, **details)

    def _exchange(self, name, store):
        replies, routes, acks = [], None, []
        while not self.stopped.is_set():
            with self.lock:
                if routes is not self.routes:
                    replies, acks = [], []
                routes = self.routes
            if name not in routes.nodes:
                self.stopped.wait(1)
                replies = []
                continue
            messages, findings = poll(routes, name, replies, acks)
            with self.lock:
                replies = []
                if self.stopped.is_set() or supervision._enabled(self.root) is False:
                    return
                if routes is not self.routes:
                    continue  # The next exchange will reread unacknowledged requests under current policy.
                replies = answers(store, routes.config, name, messages)
                if findings is None:
                    acks, alerts = [], [["exchange", "worker lacks report pickup"]]
                else:
                    acks, alerts = reports.register(store, name, findings)
                self._health(name, alerts, worker=routes.nodes[name].get("worker_name", name),
                             received=len(messages))
            self.publish()
            if alerts:
                self.stopped.wait(1)  # Bound retries for a permanently conflicting report.
