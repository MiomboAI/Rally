"""Dispatcher maintenance queue. Only additive registrations may run automatically."""
from __future__ import annotations

import json
import math
import subprocess
import uuid

from . import desktop
from .sync_local import fingerprint


SCHEMA = """
CREATE TABLE IF NOT EXISTS repair (
 id TEXT PRIMARY KEY, machine TEXT NOT NULL, declaration TEXT NOT NULL, actions TEXT NOT NULL,
 state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, outcome TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_repair ON repair(machine)
 WHERE state IN ('queued','running');
"""


WORKER_CLOCK_SKEW_SECONDS = 120


def fresh(at, now, ttl, *, desk_local=False):
    """Allow bounded clock skew only for timestamps supplied by workers."""
    min_age = 0 if desk_local else -WORKER_CLOCK_SKEW_SECONDS
    return (type(at) in (int, float) and math.isfinite(at) and at > 0
            and type(ttl) in (int, float) and math.isfinite(ttl) and ttl > 0
            and min_age <= now - at <= ttl)


def discovery_issue(report, view, now, ttl):
    if not isinstance(report, dict):
        return "missing"
    if not fresh(report.get("at"), now, ttl):
        return "stale"
    if report.get("declaration") != fingerprint(view):
        return "does not match the current declaration"
    if not all(isinstance(report.get(field), list) and all(isinstance(s, str) for s in report[field])
               for field in ("issues", "missing")):
        return "malformed"


def current(report, view, now, ttl):
    return discovery_issue(report, view, now, ttl) is None


def ready(report, view, now, ttl):
    return current(report, view, now, ttl) and not report["missing"] and not report["issues"]


def registration_blocker(harness, node, sample, now):
    """Explain failed discovery without exposing skill paths or server names."""
    views = node.get("sync", {})
    if not views:
        return None
    if not isinstance(views, dict) or harness not in views:
        return f"{harness} registration missing from node.sync"
    reports = sample.get("sync")
    report = reports.get(harness) if isinstance(reports, dict) else None
    if issue := discovery_issue(report, views[harness], now, node["ttl"]):
        return f"{harness} registration discovery {issue}"
    if report["issues"]:
        if any(issue.startswith("conflict") for issue in report["issues"]):
            return f"{harness} registration conflict needs local review"
        return f"{harness} registration issues need local review"
    if report["missing"]:
        count = len(report["missing"])
        return f"{harness} missing {count} declared registration" + ("s" if count != 1 else "")


def history(store):
    store.db.executescript(SCHEMA)
    return [dict(row, actions=json.loads(row["actions"]))
            for row in store.rows("SELECT * FROM repair ORDER BY created,id")]


def transition(store, task, state, outcome=None):
    with store.write():
        store.db.execute("""UPDATE repair SET state=?,updated=?,outcome=?
            WHERE id=? AND state IN ('queued','running')""", (state, store.clock(), outcome, task))


def enqueue(store, name, declaration, actions):
    task = uuid.uuid4().hex
    with store.write():
        now = store.clock()
        store.db.execute("INSERT INTO repair VALUES (?,?,?,?,'queued',?,?,NULL)",
                         (task, name, declaration, json.dumps(actions), now, now))
    return task


def reconcile_node(store, routes, name, node, sample, previous):
    views = node["sync"]
    reports = sample.get("sync", {})
    ttl = node["ttl"]
    now = store.clock()
    if (not isinstance(views, dict) or not isinstance(reports, dict)
            or sample.get("worker") != node.get("worker_name", name) or sample.get("os") != node["os"]
            or not fresh(sample.get("at"), now, ttl)
            or not all(current(reports.get(h), v, now, ttl) for h, v in views.items())):
        return {"state": "unknown"}
    declaration = fingerprint(views)
    actions = {h: reports[h]["missing"] for h in views if reports[h]["missing"] and not reports[h]["issues"]}
    review = {h: reports[h]["issues"] for h in views if reports[h]["issues"]}
    if node["os"] == "Darwin" and not desktop.supports_additions(sample):
        if previous:
            transition(store, previous["id"], "superseded", "desktop additions not confirmed")
        return dict(state="review" if actions or review else "clean", read_only=True,
                    missing=actions, review=review)
    if previous:
        # Resolve an interrupted send from fresh discovery, even when the reply was lost.
        same = previous["declaration"] == declaration
        old = json.loads(previous["actions"])
        if same and all(ready(reports[h], views[h], now, ttl) for h in old):
            transition(store, previous["id"], "succeeded", "verified after interruption")
            previous = None
        elif not same or old != actions:
            transition(store, previous["id"], "superseded", "declaration or drift changed")
            previous = None
    if not actions:
        return {"state": "review" if review else "clean", "review": review}
    task = previous["id"] if previous else enqueue(store, name, declaration, actions)
    transition(store, task, "running")
    request = dict(worker=sample["worker"], sync=views)
    routes.request(name, "sync-repair", dict(request, actions=actions))
    verified = routes.request(name, "sync-inspect", request)
    if not isinstance(verified, dict):
        raise ValueError("missing verification")
    sample["sync"] = verified
    now = store.clock()
    success = all(ready(verified.get(h), views[h], now, ttl)
                  and verified[h]["at"] > reports[h]["at"] for h in actions)
    state = "succeeded" if success else "failed"
    transition(store, task, state, "verified" if success else "unverified after repair")
    return {"state": state, "task": task, "actions": actions, "review": review}


def reconcile(store, routes, samples):
    """Called only inside the serialized dispatcher cycle. This queue never starts a lane."""
    reports = {}
    nodes = {name: node for name, node in routes.nodes.items() if node.get("sync")}
    if not nodes:
        return reports
    store.db.executescript(SCHEMA)
    pending = store.rows("SELECT * FROM repair WHERE state IN ('queued','running')")
    previous = {row["machine"]: row for row in pending}
    for name in previous.keys() - nodes.keys():
        transition(store, previous[name]["id"], "superseded", "no declaration")
    for name, node in nodes.items():
        try:
            reports[name] = reconcile_node(store, routes, name, node, samples.get(name, {}), previous.get(name))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError,
                subprocess.SubprocessError) as exc:
            # Keep ambiguous sends open until a new probe can establish the actual state.
            reports[name] = {"state": "unknown", "error": type(exc).__name__}
    return reports
