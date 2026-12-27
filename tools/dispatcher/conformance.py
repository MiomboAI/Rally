"""Read-only deployment checks using current worker evidence and the dispatcher store."""
from __future__ import annotations

import json
import sqlite3

from . import desktop, hygiene, routes, scope, supervision, sync
from .placement import availability, check_capabilities, number, policy_rejections


def _policy(node):
    if (not number(node["ttl"]) or node["ttl"] <= 0 or type(node["slots"]) is not int
            or node["slots"] <= 0 or type(node["light_only"]) is not bool):
        return False
    if node["os"] == "Darwin" and not desktop.enabled(node):
        return (node["role"] == "probe" and node["light_only"] and node["slots"] == 1
                and not node.get("launcher") and not node.get("launch_helper"))
    return ((node["os"] == "Linux" or desktop.enabled(node)) and node["role"] in ("worker", "probe")
            and number(node["max_load"]) and node["max_load"] > 0
            and number(node["reserve_mib"]) and number(node["max_mib"]) and node["max_mib"] > 0)


def _live(node, sample, now):
    return (sample["os"] == node["os"] and sync.fresh(sample["at"], now, node["ttl"])
            and number(sample["load"]) and number(sample["available_mib"])
            and isinstance(sample["sessions"], list)
            and all(isinstance(name, str) for name in sample["sessions"])
            and (node["os"] != "Darwin" or sample.get("session_policy") == desktop.SESSION_POLICY)
            and (not desktop.enabled(node) or desktop.ready(node, sample))
            and (node["role"] == "probe" or not sample.get("error")))


def _registered(node, sample, now):
    views = node.get("sync", {})
    reports = sample.get("sync", {})
    return (isinstance(views, dict) and isinstance(reports, dict) and views.keys() == reports.keys()
            and all(sync.ready(reports[h], view, now, node["ttl"]) for h, view in views.items()))


def _accepted(row):
    job, result, evidence = (json.loads(row[name]) for name in ("job", "result", "evidence"))
    run = row["run"]
    if (row["claimed"] != "done" or json.loads(row["receipt"]) != run or result["run"] != run
            or evidence["run"] != run or evidence.get("failure") or not evidence["limits"]):
        return False
    if job.get("harness") and row["consumed"] is None:
        return False
    if job.get("harness") and not scope.matches(evidence, run, row["mib"], json.loads(row["sample"] or "{}")):
        return False
    if job.get("order_id"):
        version = json.loads(row["sample"])["harness_versions"][job["harness"]]
        if evidence.get("verification") != dict(settings=routes.settings(job), version=version,
                                                scope=job["scope"], input_digest=job.get("input_digest")):
            return False
    # A verified interactive proof answer can arrive while its scope still drains.
    proof = job.get("proof") is True
    if proof and (result["answer"] != 42 or evidence["answer"] != 42):
        return False
    return evidence["code"] == 0 if evidence.get("ended") else proof


def _history(store):
    """Read task, attempt and effect together so completion cannot race an audit."""
    rows = store.db.execute("""
        SELECT t.state, t.generation, t.result, t.job, a.generation AS attempt, a.run, a.mib, a.sample,
               a.finished, a.failure, a.evidence, e.state AS claimed, e.receipt, f.consumed
        FROM task t LEFT JOIN attempt a ON t.id=a.task
        LEFT JOIN forwarded f ON f.run=a.run
        LEFT JOIN effect e ON e.task=t.id AND e.generation=a.generation
          AND e.key='launch/' || a.generation
    """)
    for row in rows:
        state = row["state"]
        if state not in ("queued", "running", "succeeded", "failed", "held", "cancelled"):
            return False
        if state != "succeeded" and row["result"] not in (None, "null"):
            return False
        if row["attempt"] is None:
            # Older stores can contain retired tasks without attempts.
            if row["generation"] != 0 or state not in ("queued", "cancelled", "failed"):
                return False
            continue
        current = row["generation"] == row["attempt"]
        if not 1 <= row["attempt"] <= row["generation"]:
            return False
        if row["finished"] is None:
            if not current or state not in ("running", "cancelled"):
                return False
        elif current and state == "running":
            return False
        elif not row["failure"]:
            if not current or state != "succeeded" or not _accepted(row):
                return False
        elif current and state == "succeeded":
            return False
    return not store.rows("""SELECT id FROM task LEFT JOIN attempt ON task.id=attempt.task
                             GROUP BY id HAVING count(attempt.run) != task.generation""")


def _service(root, clock, interval):
    if not (root / "dispatcher.lock").exists():
        return False
    status = supervision.status(root)
    return (status["enabled"] and status["running"] and status["mode"] == "serve"
            and number(interval) and interval > 0 and status["since"] <= status["last_cycle"]
            and sync.fresh(status["last_cycle"], clock(), max(120, interval * 3), desk_local=True))


def _exchange(root, name, identity, now, interval):
    # Relay publishes exchange health to requests.json on every poll;
    # latest.json only snapshots it at cycle end. Prefer the live file,
    # fall back to the snapshot for deployments predating it.
    try:
        sample = json.loads((root / "requests.json").read_text())[name]
    except (OSError, ValueError, KeyError, TypeError):
        sample = json.loads((root / "latest.json").read_text())["requests"][name]
    return ("error" not in sample and not sample.get("report_alerts") and sample["worker"] == identity
            and type(sample["received"]) is int and sample["received"] >= 0
            and sync.fresh(sample["at"], now, max(120, interval * 3), desk_local=True))


def audit(config, store, root):
    """Return one item per check. Never submit work, repair drift or expose private briefs."""
    checks = []
    nodes = config["nodes"]
    samples = routes.Routes(config).probe(inventory=True)
    now = store.clock()

    def check(subject, label, test):
        detail = {}
        try:
            outcome = test()
            if isinstance(outcome, tuple):
                passed, detail = bool(outcome[0]), outcome[1]
            else:
                passed = bool(outcome)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError,
                sqlite3.Error):
            passed = False
        checks.append(dict(subject=subject, check=label, passed=passed, **detail))

    check("desk", "service enabled, running and cycled",
          lambda: _service(root, store.clock, config.get("interval", 15)))
    check("desk", "database integrity", lambda: store.db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
          and not store.rows("PRAGMA foreign_key_check"))
    check("desk", "task and result history", lambda: _history(store))
    check("desk", "worker inventory", lambda: nodes.keys() == samples.keys()
          and any(node["role"] == "worker" for node in nodes.values()))
    check("desk", "recorder and meter", lambda: routes.vector(config["lane_record"]) and config["pool_cache"])
    identities = [node.get("worker_name", name) for name, node in nodes.items()]
    for name, node in nodes.items():
        sample = samples.get(name, {})
        subject = "node/" + name
        identity = node.get("worker_name", name)
        check(subject, "unique identity", lambda: identity and identity != config["desk_name"]
              and identities.count(identity) == 1 and sample["worker"] == identity)
        check(subject, "role and limits", lambda: _policy(node))
        check(subject, "current probe", lambda: _live(node, sample, now))
        check(subject, "request exchange", lambda: _exchange(root, name, identity, now, config.get("interval", 15)))
        check(subject, "home layout", lambda: hygiene.home_status(sample.get("home"), node, now))
        check(subject, "project inventory", lambda: hygiene.project_status(
            sample.get("projects"), node, now, hygiene.active_targets(store, name)))
        check(subject, "capabilities", lambda: isinstance(node.get("capabilities", {}), dict)
              and not check_capabilities({"requires": list(node.get("capabilities", {}))}, node, sample, now))
        check(subject, "skills and MCP", lambda: _registered(node, sample, now))
        if node.get("role") == "worker":
            check(subject, "guarded launch route", lambda: routes.recorded(config, node))
            def provider():
                unavailable = []
                for harness in routes.currency.ADAPTERS.keys() & node.get("capabilities", {}).keys():
                    pools = list(sample.get("pools", {}).values()) or [sample.get("pool") or {}]
                    matches = [row for row in pools if row.get("harness") == harness]
                    job = dict(harness=harness, kind="coding", heavy=False, targets=[name], mib=64,
                               replayable=False, model=matches[0]["model"] if matches else "",
                               provider=matches[0].get("provider") if matches else None)
                    reasons = policy_rejections(job, name, node, sample, now)
                    if any(not availability(r) for r in reasons):
                        return False
                    unavailable.extend(reasons)
                return True, ({"unavailable": unavailable} if unavailable else {})
            check(subject, "policy and provider access", provider)
    unavailable = [dict(subject=item["subject"], reasons=item["unavailable"])
                   for item in checks if item.get("unavailable")]
    return dict(at=now, passed=sum(item["passed"] for item in checks), total=len(checks),
                unavailable=unavailable, checks=checks)
