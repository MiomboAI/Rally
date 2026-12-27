#!/usr/bin/env python3
"""Rally automation, private report collection and legacy task supervision."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatcher import (client, conformance, desktop, hygiene, intake, mailbox, maintenance, mesh,
                        orders, packets, real_proof, rollout, supervision, sync)
from dispatcher.relay import Relay
from dispatcher.engine import Engine, ERRORS
from dispatcher.placement import rank
from dispatcher.proof import rehearse
from dispatcher.routes import Routes, desk_only
from dispatcher.scope import atomic
from dispatcher.store import Store


def _interval(config):
    interval = config.get("interval", 15)
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("invalid cycle interval")
    return interval


def _stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def serve(config, store, root, once, config_path=None):
    desk_only(config)
    interval = _interval(config)
    stamp = _stamp(config_path) if config_path else None
    reloaded_at = None
    reload_error = None
    with supervision.owner(root, once) as service, Relay(root) as relay:
        routes = Routes(config)
        if not once:
            relay.configure(routes)
        engine = Engine(store, routes, root)
        history_error = None
        try:
            findings = hygiene.previous(root / "latest.json")
        except (ValueError, OSError) as exc:
            # A damaged monitoring snapshot must not prevent reconciliation.
            findings, history_error = {}, type(exc).__name__
        while True:
            # Keep the last good configuration on a malformed edit.
            if config_path and not once:
                try:
                    current = _stamp(config_path)
                except OSError:
                    current = stamp
                if current != stamp:
                    stamp = current
                    try:
                        fresh = json.loads(config_path.read_text())
                        desk_only(fresh)
                        fresh_interval = _interval(fresh)
                        if Path(fresh["state"]) != root:
                            raise ValueError("state path cannot change while serving")
                        fresh_routes = Routes(fresh)
                    except (*ERRORS, sqlite3.Error) as exc:
                        reload_error = f"{type(exc).__name__}: {exc}"[-600:]
                    else:
                        config, interval = fresh, fresh_interval
                        routes = fresh_routes
                        relay.configure(routes)
                        engine = Engine(store, routes, root)
                        reloaded_at, reload_error = time.time(), None
            if store.active() or store.queue():
                # Drain previous deployments and explicitly requested proof runs.
                report = engine.cycle(service.heartbeat)
            else:
                # Execution hosts maintain their own harnesses independently.
                # Keep the desk's observation and automation data current.
                service.heartbeat()
                samples = routes.probe()
                service.heartbeat()
                report = dict(at=time.time(), samples=samples, repairs={}, errors={},
                              harness_updates={}, alerts={})
            if not once:
                report["requests"] = relay.report()
            report["config_reloaded_at"] = reloaded_at
            report["config_reload_error"] = reload_error
            findings = hygiene.track(routes.nodes, report.get("samples", {}), findings, time.time())
            report["home_findings"] = findings
            if history_error:
                report["home_history_error"] = history_error
            atomic(root / "latest.json", report)
            last = root / "hygiene.json"
            if not last.exists() or time.time() - last.stat().st_mtime >= 86400:
                atomic(last, hygiene.collect(routes, store=store))
            if once:
                return report
            if service.sleep(interval):
                return report


def execute(config, args, store, root):
    if args.action == "submit":
        return submit(config, args)
    if args.action in ("rollout", "conformance", "real-proof", "probe", "hygiene"):
        desk_only(config)
    if args.action == "hygiene":
        reports = hygiene.collect(Routes(config), plan=args.plan, store=store)
        return maintenance.collect(config, reports, store) if args.plan else reports
    if args.action == "conformance":
        return conformance.audit(config, store, root)
    if args.action == "rollout":
        if args.apply or args.stage:
            state = supervision.status(root)
            if state["enabled"] or state["running"]:
                raise ValueError("stop and drain the dispatcher before rollout")
        return rollout.run(config, args.revision, args.apply, stage=args.stage)
    if args.action == "real-proof":
        if args.task:
            return real_proof.verify(store, args.task, root)
        return real_proof.submit(config, store, root, args.project, args.target)
    if args.action == "reports":
        return store.rows("SELECT source,id,digest,created,registered,delivered FROM finding ORDER BY registered")
    if args.action == "history":
        return [dict(row, job=json.loads(row["job"]), evidence=json.loads(row["evidence"] or "null"))
                for row in store.report()]
    if args.action == "repairs":
        return sync.history(store)
    if args.action == "inspect":
        desk_only(config)
        routes = Routes(config)
        samples = routes.probe(local=True)
        checks = {}
        for name, node in routes.nodes.items():
            if node["os"] == "Linux" or desktop.enabled(node):
                try:
                    check = routes.request(name, "verify")
                    if desktop.enabled(node):
                        if (check.get("native") != desktop.policy(node) or check.get("compiler_verified") is not True
                                or not desktop.limits_match(check.get("native"), check.get("verified_limits"))):
                            raise ValueError("native toolchain verification failed")
                    elif not check.get("members"):
                        raise ValueError("missing scope members")
                    checks[name] = check
                except ERRORS as exc:
                    checks[name] = {"error": type(exc).__name__}
        job = dict(kind="counter", targets=list(routes.nodes), heavy=False, mib=128, replayable=False)
        ranked, rejected = rank(job, routes.nodes, samples, store.active(), [], time.time())
        report = dict(samples=samples, scopes=checks, ranked=ranked, rejected=rejected, at=time.time())
        atomic(root / "inspection.json", report)
        if (not ranked or any("error" in item and not desktop.verified(routes.nodes[name], item)
                              for name, item in samples.items())
                or any("error" in item for item in checks.values())):
            raise ValueError("incomplete worker inspection, see inspection.json")
        return report
    if args.action == "proof":
        desk_only(config)
        return rehearse(config, root, args.first, args.second)
    if args.action == "fleet":
        return intake.view(store, before=args.before, include_finished=args.all)
    if args.action == "queue":
        return [dict(item, why=json.loads(item["why"])) for item in store.queue()]
    if args.action == "why":
        task = store.get(args.task)
        return {key: task[key] for key in ("state", "due", "why")}
    if args.action == "status":
        if not args.task:
            return store.rows("SELECT id,state,generation,due FROM task ORDER BY created")
        return dict(store.get(args.task), attempts=store.history(args.task),
                    recorder=store.rows("""SELECT p.*,f.consumed FROM projection p
                        JOIN attempt a ON p.run=a.run LEFT JOIN forwarded f ON f.run=p.run
                        WHERE a.task=?""", args.task),
                    effects=store.rows("SELECT * FROM effect WHERE task=?", args.task))
    if args.action == "cancel":
        return {"cancelled": store.cancel(args.task)}
    if args.action == "probe":
        return Routes(config).probe()
    if args.action in ("serve", "once"):
        return serve(config, store, root, args.action == "once", args.config)
    raise ValueError("unknown automation action")


def submit(config, args):
    """Scheduled tasks use exactly the same peer outbox as interactive ones."""
    key = uuid.uuid4().hex if args.key is None else args.key
    if not mailbox.KEY.fullmatch(key):
        raise ValueError("expected a stable 32-character lowercase hex request ID")
    home = Path.home()
    order = orders.body(vars(args))
    project = mailbox.local_project(home)
    if project:
        order.setdefault("project", project)
    orders.validate(order)
    print("Request ID " + key, file=sys.stderr, flush=True)
    registry = mesh.registry(Path(config.get("rally_config", mesh.ROOT / "config.json")))
    if args.input:
        order["input_digest"] = packets.stage(home, key, args.input)
    return client.send(mesh.Mesh(registry), home, key, dict(action="submit", **order))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    supervision.commands(commands)
    proof = commands.add_parser("proof")
    proof.add_argument("first")
    proof.add_argument("second")
    order = commands.add_parser("submit", allow_abbrev=False)
    orders.arguments(order)
    order.add_argument("--key", help="stable request ID for retries (32 lowercase hex digits)")
    order.add_argument("--input", type=Path, help="private input directory")
    fleet = commands.add_parser("fleet", help="desk history only, use tools/rally list for fleet tasks")
    fleet.add_argument("--before", type=int)
    fleet.add_argument("--all", action="store_true")
    real = commands.add_parser("real-proof")
    real.add_argument("--task", help="verify a previous proof task")
    real.add_argument("--project")
    real.add_argument("--target")
    release = commands.add_parser("rollout")
    release.add_argument("revision")
    changes = release.add_mutually_exclusive_group()
    changes.add_argument("--apply", action="store_true")
    changes.add_argument("--stage", metavar="BRANCH")
    commands.add_parser("status").add_argument("task", nargs="?")
    for name in ("cancel", "why"):
        commands.add_parser(name).add_argument("task")
    view = commands.add_parser("hygiene").add_mutually_exclusive_group()
    view.add_argument("--summary", action="store_true", help="show a table with one row per worker")
    view.add_argument("--plan", action="store_true", help="list migration candidates and dependencies without changes")
    for name in ("queue", "serve", "once", "probe", "inspect", "history", "repairs", "reports",
                 "conformance"):
        commands.add_parser(name)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        config = json.loads(args.config.read_text())
        if args.action == "submit":
            result = execute(config, args, None, None)
            print(json.dumps(result, allow_nan=False, indent=2))
            return 2 if result.get("pending") else int("error" in result)
        root = Path(config["state"])
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if args.action in supervision.ACTIONS:
            response = supervision.control(args.action, args.config, config, root)
            print(json.dumps(response, allow_nan=False, indent=2))
            return 0
        store = Store(root / "dispatcher.sqlite")
        try:
            result = execute(config, args, store, root)
            if args.action == "hygiene" and args.summary:
                print(hygiene.table(result))
            else:
                print(json.dumps(result, allow_nan=False, indent=2))
            if args.action == "hygiene" and (not result or not all(r["passed"] for r in result.values())):
                return 1
            if args.action == "rollout" and not result["verified"]:
                return 1
            if args.action == "conformance" and result["passed"] != result["total"]:
                return 1
        finally:
            store.db.close()
        return 0
    except (*ERRORS, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
