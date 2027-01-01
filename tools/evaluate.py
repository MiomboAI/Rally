#!/usr/bin/env python3
"""Score dispatcher behavior on isolated local fixtures. No deployment input or agent launch."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import rollback_fixture
from tests.conformance_fixture import deployment, write_meter
from tools import job_lint
from tools.dispatcher import (conformance, hygiene as checks, inventory, observations, record, restart_proof,
                              routes, scope, supervision, sync_proof)
from tools.dispatcher.engine import Engine
from tools.dispatcher.placement import rank
from tools.dispatcher.store import Store


class ScenarioFailure(ValueError):
    def __init__(self, reason, evidence):
        super().__init__(reason)
        self.evidence = evidence


def require(ok, reason, evidence=None):
    if not ok:
        raise ScenarioFailure(reason, evidence)


def audit(root):
    """Check an enabled desk, one worker, one advisory target and a direct order."""
    config, _ = deployment(root)
    write_meter(config)
    store = Store(root / "dispatcher.sqlite")
    (root / "watchdog.json").write_text("true")
    with closing(store.db), supervision.owner(root) as service:
        service.sleep(0.001)
        report = conformance.audit(config, store, root)
    require(report["total"] > 0 and report["passed"] == report["total"], "incomplete fixture conformance", report)
    return report


def admission(root):
    config, _ = deployment(root)
    adapter = routes.Routes(config)
    job = config["jobs"]["sample"]
    denied = []
    for name, changes in (("stale", {"age": 180}), ("capped", {"remaining": 0}),
                          ("auth", {"auth_verified": False}), ("model", {"model": "other"})):
        write_meter(config, **changes)
        sample = adapter.sample("node-a")
        order, _ = rank(job, adapter.nodes, {"node-a": sample}, [], [], time.time())
        require(not order, "admitted invalid provider evidence")
        denied.append(name)
    write_meter(config)
    order, rejected = rank(job, adapter.nodes, adapter.probe(), [], [], time.time())
    require(order == ["node-a"] and "not a worker" in rejected["node-b"], "incorrect placement")
    return dict(denied=denied, eligible=order, advisory_excluded=True)


def intake(root):
    config, _ = deployment(root)
    job = config["jobs"]["sample"]
    routes.check_job(job, config)
    command = job_lint.arguments(json.dumps(dict(task="Check documentation", project="sample")))
    require("--project=sample" in command, "missing scope")
    blocked = []
    for label, call in (
        ("direct", lambda: job_lint.arguments("rally-run")),
        ("chained", lambda: job_lint.arguments('{"task":"sample"} && true')),
        ("effort", lambda: routes.check_job(dict(job, effort="invalid"), config)),
        ("fast", lambda: routes.check_job(dict(job, fast=1), config)),
    ):
        try:
            call()
        except ValueError:
            blocked.append(label)
        else:
            raise ValueError("invalid order accepted")
    return dict(blocked=blocked)


def handoff(root):
    """Intercept the private recorder and worker boundary. Keep the real desk checks."""
    config, samples = deployment(root)
    write_meter(config)
    adapter = routes.Routes(config)
    job = dict(config["jobs"]["sample"])
    store = Store(root / "dispatcher.sqlite")
    prepared = []
    status = {}

    def worker(name, operation, args, **kwargs):
        if operation == "probe":
            return dict(samples[name])
        if operation == "verify-workspace":
            return dict(verified=True, workspace=args["workspace"], branch=args["branch"], mounts=args["mounts"])
        if operation == "prepare":
            require(store.report()[0]["recorded"] is not None, "worker contacted before record")
            prepared.append(args["run"])
            return {"prepared": args["run"]}
        if operation == "status":
            return status
        raise ValueError("unexpected worker operation")

    adapter.request = worker
    engine = Engine(store, adapter, root)
    with closing(store.db), patch.object(routes, "invoke") as recorder:
        task = store.submit(job)
        # The recorder consumes the exact request before returning to the dispatcher.
        recorder.side_effect = lambda argv, **kw: record.guard(config, store, argv[1:], adapter)
        require(not engine.cycle()["errors"], "fixture launch failed")
        attempt, = store.history(task)
        run = attempt["run"]
        require(prepared == [run], "missing worker preparation")
        status.update(run=run, admitted=True, entered=True, code=0, ended=time.time(),
                      unit=scope.unit(run), cgroup="/" + scope.unit(run), limits={})
        require(run in engine.cycle()["errors"] and store.current(attempt), "missing scope evidence accepted")
        status["limits"] = scope.limits(job["mib"])
        require(not engine.cycle()["errors"] and store.get(task)["state"] == "succeeded", "result lost")
        require(recorder.call_count == 1 and not store.finish(attempt, result="duplicate"), "duplicate accepted")
        return dict(sends=recorder.call_count, prepared=len(prepared), unconfined_rejected=True,
                    accepted=1, duplicate_accepted=False)


def cancellation(root):
    config, samples = deployment(root)
    store = Store(root / "dispatcher.sqlite")
    with closing(store.db):
        task, other = (store.submit(config["jobs"]["sample"]) for _ in range(2))
        attempt = store.reserve(task, config["nodes"], samples)
        require(attempt and store.cancel(task), "failed to cancel active task")
        require(not store.finish(attempt, result="late"), "late completion accepted")
        require(not store.reserve(other, config["nodes"], samples), "capacity released prematurely")
        reasons = store.get(other)["why"]["rejected"]["node-a"]
        require({"workspace reserved", "pool slots full (1/1 reserved)"}.issubset(reasons), "reservation missing")
        store.retired(attempt)
        require(store.reserve(other, config["nodes"], samples), "verified exit did not release capacity")
        return dict(held_for=reasons, late_accepted=False, reused_after_exit=True)


def hygiene(root):
    now = time.time()
    entry = dict(machine="node-a", session="sample-task", created=now - 14 * 86400, identity="example")
    owner = dict(entry, creator="coordinator")
    outcomes = dict(older=observations.expiry(entry, owner, now),
                    younger=observations.expiry(entry, owner, now - 1),
                    other=observations.expiry(entry, dict(owner, identity="other"), now),
                    unknown=observations.expiry(entry, {}, now))
    require(outcomes == dict(older="review", younger="protected", other="protected", unknown="protected"),
            "unsafe session disposition")
    home = root / "fixture"
    (home / "projects").mkdir(parents=True)
    node = {"ttl": 60}
    require(checks.home_status(inventory.home(home, {}), node, time.time())[0], "clean home rejected")
    (home / "loose.py").touch()
    (home / "work").mkdir()
    (home / "misplaced/.git").mkdir(parents=True)
    passed, detail = checks.home_status(inventory.home(home, {}), node, time.time())
    require(not passed and detail["strays"] == 3, "home drift was not reported")
    require((home / "loose.py").exists() and (home / "work").is_dir()
            and (home / "misplaced/.git").is_dir(), "inspection modified the home")
    return dict(outcomes, home=detail)


def registrations(root):
    proof = sync_proof.rehearse()
    return dict(harnesses=len(proof["verified"]), links=proof["repaired_links"],
                repairs=len(proof["repairs"]), conflict_preserved=proof["preserved"])


def recovery(root):
    proof = restart_proof.rehearse(root)
    return {key: proof[key] for key in ("pending_at_crash", "acknowledged", "launches", "accepted",
                                        "duplicate_accepted", "stopped")}


def private_plan(root):
    """Exercise the actual order and receipt path. A failed edit cannot trigger its reviewer."""
    from tools.dispatcher import mesh, peer, workflow
    config, samples = deployment(root)
    config.update(node=config["nodes"]["node-a"], members={"node-a": "local", "node-b": "sender"},
                  workers=["node-a"])
    with patch.object(peer.setup_cli, "version", return_value="local"):
        worker = peer.Destination(config, "node-a", root, object())
    network = mesh.Mesh(config)
    network.name = "node-b"
    network.call = lambda _, message: worker.accept(network.name, message)
    plan = dict(version=1, source=network.name, project="sample", repo="sample", base_commit="2" * 40,
                target="node-a", harness=samples["node-a"]["pool"]["harness"], model="sample",
                fast=True, effort="high", steps=[
                    dict(id="page", kind="coding", task="Private page assignment"),
                    dict(id="data", kind="coding", task="Private data assignment"),
                    dict(id="review", kind="review", task="Read both changes", after=["page", "data"])])
    flow = "b" * 32
    with patch.object(worker, "assess", return_value={}):
        initial = workflow.dispatch(network, root, "start", flow, payload=plan)
        again = workflow.dispatch(network, root, "start", flow, payload=plan)
    require(initial == again and "Private" not in str(again), "unsafe order replay")
    steps = again["steps"]
    require([s["state"] for s in steps] == ["queued", "queued", "waiting"]
            and steps[0]["task"] != steps[1]["task"], "incorrect dependency order")
    store = Store(worker.db)
    with closing(store.db):
        store.cancel(steps[0]["task"])
        final = workflow.dispatch(network, root, "advance", flow, plan_digest=again["digest"])
        count = len(store.rows("SELECT id FROM task"))
    require(count == 2 and final["steps"][-1]["state"] == "skipped", "review launched with missing input")
    return dict(orders=count, replayed_once=True, incomplete_review_blocked=True)


def quota_windows(root):
    from tools.dispatcher import meter, resources
    now = time.time()
    readings = [dict(status="ok", pct_remaining=18, resets_at=now+300, window_minutes=300),
                dict(status="ok", pct_remaining=81, resets_at=now+7200, window_minutes=10080)]
    sample = meter._quota_summary(readings, now, now+90, now)
    fresh = resources.public_quota(sample, now=now)
    require((fresh["quota_pct"], fresh["weekly_pct"]) == (18, 81), "window labels swapped")
    expired = resources.public_quota(sample, now=now+90)
    require("weekly_pct" not in expired and "quota_pct" not in expired, "stale window exposed")
    readings[0]["window_minutes"] = 10080
    require("weekly_pct" not in meter._quota_summary(readings, now, now+90, now), "ambiguous weekly reading")
    return dict(distinct_windows=True, expired_hidden=True, ambiguous_hidden=True)


def desks(root):
    """Two independent senders converge on one order, then transfer management."""
    from tools.dispatcher import client, mesh, peer
    config, samples = deployment(root)
    write_meter(config)
    config.update(node=config["nodes"]["node-a"], workers=["node-a"],
                  members={"node-a": "local", "laptop-a": "first", "laptop-b": "second"})
    with patch.object(peer.setup_cli, "version", return_value="local"):
        worker = peer.Destination(config, "node-a", root, object())
    sample = samples["node-a"]
    sample["pools"] = {"pool-a": sample["pool"]}
    worker.report = dict(samples={"node-a": sample})

    def send(source, action, **fields):
        home = root / source
        home.mkdir(exist_ok=True)
        network = mesh.Mesh(config)
        network.name = source
        network.call = lambda _, message: worker.accept(source, message)
        return client.send(network, home, uuid.uuid4().hex, dict(action=action, **fields))

    options = dict(project="sample", scope="read-only", harness=sample["pool"]["harness"], model="sample")
    with patch.object(peer, "checkout_problem", return_value=None):
        work = send("laptop-a", "preflight", share=True, **options)["work_id"]
        order = dict(options, task="Private review", work_id=work)
        first = send("laptop-a", "submit", **order)
        again = send("laptop-b", "submit", **order)
    task = first["id"]
    require(again.get("reused") and again["ids"] == [task], "second desk did not recover the group")
    offer = send("laptop-a", "handoff", task=task, to="laptop-b")["handoff"]["id"]
    send("laptop-b", "handoff", task=task, accept=offer)
    visible = send("laptop-b", "work", work_id=work)
    require(visible["owner"] == "laptop-b" and visible["source"] == "laptop-a" and "Private" not in str(visible),
            "handoff lost the original source or exposed private work")
    require("error" in send("laptop-a", "cancel", task=task), "earlier owner retained control")
    require(send("laptop-b", "cancel", task=task).get("cancelled"), "new owner cannot manage work")
    store = Store(worker.db)
    with closing(store.db):
        require(store.rows("SELECT state FROM task") == [{"state": "cancelled"}], "unexpected task count")
    return dict(desks=2, tasks=1, ownership_transferred=True, original_source_preserved=True)


def sender_inbox(root):
    """A current verified publication is visible before exit only to its sender."""
    import base64
    import hashlib
    from tools.dispatcher import client, inbox, mesh, orders, peer
    config, samples = deployment(root)
    write_meter(config)
    node = config["nodes"]["node-a"]
    config.update(node=node, workers=["node-a"], members={"node-a": "local", "laptop-a": "first", "laptop-b": "other"})
    with patch.object(peer.setup_cli, "version", return_value="local"):
        worker = peer.Destination(config, "node-a", root, object())
    sample = samples["node-a"]
    sample["pools"] = {"pool-a": sample["pool"]}
    worker.report = dict(samples={"node-a": sample})

    def sender(source):
        home = root / source
        home.mkdir(exist_ok=True)
        network = mesh.Mesh(config)
        network.name = source
        network.call = lambda _, message: worker.accept(source, message)
        return network, home

    first, other = sender("laptop-a"), sender("laptop-b")
    order = dict(action="submit", project="sample", scope="read-only", target="node-a",
                 harness=sample["pool"]["harness"], model="sample", task="Private review")
    key = uuid.uuid4().hex
    with patch.object(peer, "checkout_problem", return_value=None):
        task = client.send(*first, key, order)["id"]
    store = Store(worker.db)
    with closing(store.db):
        nodes = {"node-a": node}
        store.plan(task, orders.destinations(store.get(task)["job"], nodes, samples))
        attempt = store.reserve(task, nodes, samples)
        require(attempt, "fixture reservation refused")
        store.verified(attempt, dict(confined=True, scope="read-only"))
        content = base64.b64encode(b"not public").decode()
        store.output(attempt, dict(content=content, sha256=hashlib.sha256(b"not public").hexdigest()))
        item, = inbox.inspect(*first)["items"]
        require(item["topic"] == "review" and item["job_id"] == key and content not in str(item),
                "review discovery lost its binding or included private content")
        require(not inbox.inspect(*other)["items"], "second sender inherited the inbox")
        status = client.send(*other, uuid.uuid4().hex, dict(action="status", task=task))
        require(status["task"]["activity"]["state"] == "result_ready" and key not in str(status)
                and content not in str(status) and store.current(attempt), "public progress altered the attempt")
        with patch.object(first[0], "call", side_effect=OSError("fixture offline")):
            partial = inbox.inspect(*first)
        require(not partial["ready"] and "node-a" in partial["unavailable"], "outage mistaken for an empty inbox")
        require(store.finish(attempt) and inbox.inspect(*first)["items"][0]["state"] == "succeeded",
                "review lost on completion")
        inbox.inspect(*first, ack=task)
        archived, = inbox.inspect(*first, archived=True)["items"]
        require(archived["id"] == task and not inbox.inspect(*first)["items"]
                and not inbox.inspect(*other, archived=True)["items"] and len(store.history(task)) == 1,
                "acknowledging a review changed its history or visibility")
    return dict(early_review=True, private_to_sender=True, partial_reported=True, local_archive=True, attempts=1)


def resource_signals(root):
    """Pressure and inactivity are advisory, expire, and cannot turn into capacity."""
    from tools.dispatcher import activity, resource_diagnostics, resources
    now = time.time()
    row = dict(state="busy", at=now, probe_until=now+60, load=2, max_load=4, occupied=1,
               slots=2, cpu_pct=95, available_mib=2048, reserve_mib=512, spare_mib=1536)
    window = resource_diagnostics.Window()
    for offset in (-30, -15, 0):
        observed = window.observe(dict(row, at=now+offset), now+offset)
    signals = resource_diagnostics.describe(row, observed, now=now)
    require(signals["sustained"] == ["cpu_busy"] and resources.host_gate(row, now=now)["state"] == "open",
            "high CPU alone closed admission")
    full = dict(row, occupied=2, load=5, spare_mib=0)
    reasons = resources.host_gate(full, now=now)["reason_codes"]
    require(set(reasons) == {"load", "memory", "session_limit"}, "missing host refusal")
    task = dict(state="running", verification=dict(confined=True), activity=dict(version=1, signal="terminal",
                observed_at=now, last_activity_at=now-4200, valid_until=now+60))
    require(activity.public(task, now=now)["state"] == "possibly_stalled", "missing long silence")
    require(activity.public(task, now=now+60)["state"] == "unknown" and task["state"] == "running"
            and not resource_diagnostics.describe(row, observed, now=now+60), "expired evidence retained")
    return dict(probes=signals["samples"], reasons=reasons, expiry_checked=True, admission_unchanged=True)


SCENARIOS = {
    "conformance": audit, "intake": intake, "admission": admission, "handoff": handoff,
    "cancellation": cancellation, "hygiene": hygiene, "registrations": registrations,
    "restart": recovery, "rollback": rollback_fixture.rehearse,
    "private_plan": private_plan, "quota_windows": quota_windows, "desks": desks,
    "sender_inbox": sender_inbox, "resource_signals": resource_signals,
}


def evaluate():
    results = {}
    for name, scenario in SCENARIOS.items():
        try:
            with tempfile.TemporaryDirectory() as temp:
                evidence = scenario(Path(temp).resolve())
            results[name] = dict(passed=True, evidence=evidence)
        except Exception as exc:
            # Finish every independent scenario and keep failures machine-readable.
            results[name] = dict(passed=False, error=type(exc).__name__, reason=str(exc),
                                 evidence=getattr(exc, "evidence", None))
    return dict(mode="offline", passed=sum(row["passed"] for row in results.values()),
                total=len(results), scenarios=results)


def main():
    report = evaluate()
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["total"] and report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
