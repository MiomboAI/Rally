"""Peer selection, fleet reads and durable same-target delivery."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import stat
import time

from . import cancel, mailbox, mesh, orders, packets, scope


def _budget(order, report, floor_mib):
    """Older workers advertise just their default. Never shrink it to the floor."""
    if "mib" in order:
        return order["mib"]
    if report.get("memory_blocker"):
        raise ValueError(report["memory_blocker"])
    worker_mib = report.get("order_mib", report.get("default_mib", 1024))
    scope.validate_mib(worker_mib)
    return max(worker_mib, floor_mib)


def _pool_exclusion(pool):
    """Unlike a busy pool, this pool cannot recover as current tasks finish."""
    if reason := pool.get("capability_blocker") or pool.get("capacity_error"):
        return reason
    if pool.get("worker_share") == 0:
        reason = pool.get("blocker") or ""
        return reason if reason.startswith("worker share is zero") else "worker share is zero"


def placement(load, order, floor_mib=0):
    """Choose the model first, even when all pools offering it are full."""
    candidates = {name: row for name, row in load.items() if row.get("state") in ("idle", "busy", "full")}
    compatible = orders.compatible_harnesses(order)
    choices = [(name, pool) for name, row in candidates.items() for pool in row.get("pools", [])
               if pool["harness"] in compatible
               and (not order.get("provider") or pool.get("provider") == order["provider"])
               and (not order.get("model") or pool["model"] == order["model"])]
    if not candidates:
        reasons = [name + ": " + str(row.get("reason") or row.get("blocker") or row.get("state"))
                   for name, row in load.items()]
        raise ValueError("no reachable execution worker (" + ", ".join(reasons) + ")")
    harnesses = {p["harness"] for _, p in choices}
    harness = order.get("harness") or (orders.DEFAULT_HARNESS if orders.DEFAULT_HARNESS in harnesses
                                       else min(harnesses, default=None))
    models = {p["model"] for _, p in choices if p["harness"] == harness}
    preferred = {row["best_models"][harness] for row in candidates.values() if harness in row.get("best_models", {})}
    if order.get("provider"):
        preferred.clear()
    model = order.get("model") or (orders.default_model(models, preferred) if preferred or models else None)

    # Once saved, a route is immutable. Exclude incompatible workers
    # before ranking transient load, so an idle peer cannot strand work.
    eligible, rejected = {}, {}
    for name, row in candidates.items():
        matching = [p for n, p in choices if n == name and (p["harness"], p["model"]) == (harness, model)]
        exclusions = [_pool_exclusion(pool) for pool in matching]
        try:
            memory = _budget(order, row, floor_mib)
        except ValueError as exc:
            rejected[name] = str(exc)
            continue
        if not matching:
            reason = (row.get("provider_blockers", {}).get(harness) or row.get("blocker")
                      or "no pool for the selected harness and model")
        elif all(exclusions):
            reason = ", ".join(dict.fromkeys(exclusions))
        elif not row.get("project_available", True):
            reason = "project checkout unavailable"
        elif row.get("os") == "Darwin" and (order.get("input_digest")
                or order.get("resume_id") or order.get("scope") == "read-only" or order.get("persistent")):
            reason = "native worker cannot serve this workspace or mode"
        elif row.get("max_mib", memory) < memory:
            reason = f"requested {memory} MiB exceeds worker limit of {row['max_mib']} MiB"
        elif order.get("kind", "coding").casefold() in {k.casefold() for k in row.get("deny", [])}:
            reason = "work kind unavailable"
        elif order.get("heavy") and row.get("light_only") is not False:
            reason = "light work only"
        elif missing := set(order.get("requires", [])) - set(row.get("capabilities", [])):
            reason = "missing capabilities " + ", ".join(sorted(missing))
        else:
            ready = any(not blocked and p["free"] > 0 and not p.get("blocker")
                        for p, blocked in zip(matching, exclusions))
            capacity = (row["occupied"] < row["slots"] and not row.get("blocker")
                        and row.get("spare_mib", 0) >= memory)
            eligible[name] = (not (ready and capacity), not ready, not capacity,
                              row["queued"], row["occupied"], row.get("load") or 0, name)
            continue
        rejected[name] = reason
    if not eligible:
        reasons = [name + ": " + str(reason) for name, reason in rejected.items()]
        reasons.extend(name + ": " + str(row.get("reason") or row.get("blocker") or row.get("state"))
                       for name, row in load.items() if name not in candidates and row.get("role") != "initiator-only")
        raise ValueError("no compatible worker (" + ", ".join(reasons) + ")")
    result = dict(order, target=min(eligible, key=eligible.get))
    if floor_mib:
        result["mib"] = _budget(order, candidates[result["target"]], floor_mib)
    if harness:
        result["harness"] = harness
    if model:
        result["model"] = model
    return result


def remember(home, project, reports):
    """An offline machine may show a dated observation, never live capacity."""
    with mailbox.directory(home, project, create=True) as directory:
        for name, row in reports.items():
            if not mailbox.SLUG.fullmatch(name):
                continue
            filename = name + ".load"
            if row.get("unreachable"):
                try:
                    row["last_known"] = mailbox.read(directory, filename, mailbox.MAX_REPLY)
                except (OSError, ValueError):
                    pass
            elif row.get("state") in ("idle", "busy", "full"):
                try:
                    fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
                    with os.fdopen(fd, "w") as stream:
                        info = os.fstat(fd)
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                            continue
                        fcntl.flock(fd, fcntl.LOCK_EX)
                        stream.truncate()
                        print(json.dumps(row, allow_nan=False), file=stream)
                except (OSError, ValueError):
                    pass  # A read-only client can still display live measurements.


def history_scope(network, filters):
    # The token is a position only. Never include device IDs in browser responses.
    roster = {name: network.members[name] for name in network.workers}
    return hashlib.sha256(json.dumps([roster, filters], sort_keys=True).encode()).hexdigest()


def history_positions(network, filters, token):
    try:
        raw = base64.b64decode(token, altchars=b"-_", validate=True)
        scope, cursors = json.loads(raw)
        if (scope == history_scope(network, filters) and isinstance(cursors, dict) and cursors
                and all(name in network.workers and type(value) is int and 0 < value < 2**63
                        for name, value in cursors.items())):
            return cursors
    except (TypeError, ValueError, RecursionError):
        pass
    raise ValueError("invalid --before cursor, use the returned cursor with the same roster and filters")


def _saved(fd, key):
    """A plain order is also readable by older clients. New intents are private until routed."""
    try:
        return mailbox.read(fd, key + ".intent", mailbox.MAX_REQUEST), True
    except FileNotFoundError:
        return mailbox.read(fd, key + ".order", mailbox.MAX_REQUEST), False


def _local_request(home, project, key):
    if isinstance(key, str) and mailbox.KEY.fullmatch(key):
        try:
            with mailbox.directory(home, project) as fd:
                _saved(fd, key)
            return True
        except (OSError, ValueError):
            pass
    return False


def live(network, home, request):
    action = request["body"]["action"]
    cursors = None
    if action == "list":
        # Match labels locally so that older workers only see their own integer cursor.
        body = dict(request["body"])
        filters = orders.lineage({k: body.pop(k) for k in ("workflow", "orchestrator") if k in body})
        if "before" in body:
            if not body.get("all"):
                raise ValueError("--before requires list --all")
            cursors = history_positions(network, filters, body.pop("before"))
        request = dict(request, body=body)
    reports = network.gather(request) if cursors is None else network.gather(request, cursors=cursors)
    missing = {name: r["reason"] for name, r in reports.items() if r.get("unreachable")}
    if action == "load":
        for name in missing:
            reports[name]["state"] = "offline"
        try:
            remember(home, request["project"], reports)
        except (OSError, ValueError):
            pass
        return dict(machines=reports, unavailable=missing)
    if action == "list":
        tasks = [task for r in reports.values() for task in r.get("tasks", [])
                 if all(task.get(k) == value for k, value in filters.items())]
        before = None
        more = {name: r["before"] for name, r in reports.items() if r.get("before")}
        if body.get("all") and more:
            raw = json.dumps([history_scope(network, filters), more], separators=(",", ":")).encode()
            before = base64.urlsafe_b64encode(raw).decode()
        return dict(tasks=sorted(tasks, key=lambda t: (t["created"], t["id"]), reverse=True),
                    unavailable=missing, before=before)
    for result in reports.values():
        if action == "status" and "task" in result or action == "result" and "result" in result:
            return result
    task = request["body"].get("task")
    if action in ("status", "result") and _local_request(home, request.get("project", ""), task):
        return dict(error=f"{task} is a local request ID. Use a task ID for rally {action}.",
                    fallback=f"Run rally receipt {task} to recover the task IDs or retry pending delivery.",
                    unavailable=missing)
    error = "no verified result for this origin" if action == "result" else "no matching task on reachable workers"
    return dict(error=error, unavailable=missing)


def send(network, home, key, body):
    withdrawing = body is not None and body["action"] == "cancel" and set(body) == {"action", "order"}
    if withdrawing:
        key, body = body["order"], None
    if not isinstance(key, str) or not mailbox.KEY.fullmatch(key):
        raise ValueError("expected a stable 32-character lowercase hex request ID")
    project = mailbox.local_project(home)
    if body is not None and body["action"] == "cancel":
        if set(body) != {"action", "task"}:
            raise ValueError("specify one task or request ID")
        return cancel.task(network, key, project, body["task"])
    if body is not None and body["action"] != "submit":
        return live(network, home, dict(request=key, project=project, body=body))
    with mailbox.directory(home, project, create=True) as fd:
        try:
            saved, intent = _saved(fd, key)
        except FileNotFoundError:
            if body is None:
                raise ValueError("no such local order") from None
            target = body.get("target")
            if target and target not in network.members:
                return dict(request=key, target=target, error=f"{target} is absent from the fleet roster",
                            workers=sorted(network.workers))
            if target in network.members and target not in network.workers:
                # A known non-receiver cannot ever accept this order. Do not
                # create pending work that might launch after a role change.
                return dict(request=key, target=target, error=f"{target} is initiator-only and cannot receive work",
                            workers=sorted(network.workers))
            # Freeze the matching floor before the first network call. A later
            # retry may read a different config, even before a route exists.
            config = getattr(network, "config", {})
            floor_mib = orders.memory_floor_mib(config if isinstance(config, dict) else {}, body, project)
            # All submitters race on the same write-once filename, even if they
            # read different floor policies. Only this reader understands it.
            saved = dict(order=body, floor_mib=floor_mib, device=network.members.get(target))
            try:
                mailbox.publish(fd, key + ".intent", saved, mailbox.MAX_REQUEST)
                intent = True
            except FileExistsError:
                saved, intent = _saved(fd, key)
        original = saved.get("order", saved)
        floor_mib = saved.get("floor_mib", 0)
        if body is not None and original != body:
            raise ValueError("request ID already used with different arguments")
        if withdrawing or cancel.requested(fd, key):
            return cancel.withdraw(network, fd, key, project)
        try:
            return mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
        except FileNotFoundError:
            pass
        try:
            route = mailbox.read(fd, key + ".route", mailbox.MAX_REQUEST)
        except FileNotFoundError:
            selected = original
            target = original.get("target")
            fields = ("project", "repo", "kind", "requires", "heavy", "mib")
            query = {k: original[k] for k in fields if k in original}
            hint = dict(request=key, project=project, body=dict(action="load", placement=True, **query))
            if target and "device" in saved and network.members.get(target) != saved["device"]:
                return dict(request=key, target=target, pending=True, blocker="destination identity changed",
                            fallback="retaining the original destination to prevent delivery to another device")
            if not target:
                try:
                    selected = placement(network.gather(hint), original, floor_mib)
                except ValueError as exc:
                    return dict(request=key, pending=True, blocker=str(exc),
                                fallback="saved for placement retry, use receipt " + key)
            elif floor_mib:
                # A pinned order only asks its destination for its implicit memory
                # default. Capacity and registration checks stay with that worker.
                try:
                    if target not in network.workers:
                        raise ValueError("destination is now initiator-only")
                    report = network.query(target, hint)
                    if report.get("unreachable"):
                        raise ValueError(report["reason"])
                    selected = dict(original, mib=_budget(original, report, floor_mib))
                except ValueError as exc:
                    return dict(request=key, target=target, pending=True, blocker=str(exc),
                                fallback="saved for same-target delivery, use receipt " + key)
            target = selected["target"]
            if target not in network.members:
                return dict(request=key, pending=True, target=target, blocker="target absent from fleet roster",
                            fallback="order saved for receipt retry when the roster is updated")
            route = dict(order=selected, device=network.members[target])
            try:
                mailbox.publish(fd, key + ".route", route, mailbox.MAX_REQUEST)
            except FileExistsError:
                route = mailbox.read(fd, key + ".route", mailbox.MAX_REQUEST)
        if route.get("withdrawn"):
            return cancel.withdraw(network, fd, key, project)
        # Previous receivers scan *.order and can select a route themselves.
        # Expose only the original body, and only after the immutable route
        # (including any raised budget) is durable. A crash here is replayable.
        if intent:
            try:
                mailbox.publish(fd, key + ".order", original, mailbox.MAX_REQUEST)
            except FileExistsError:
                if mailbox.read(fd, key + ".order", mailbox.MAX_REQUEST) != original:
                    raise ValueError("request ID already used with different arguments") from None
        selected = route["order"]
        target = selected["target"]
        if network.members.get(target) != route["device"]:
            return dict(request=key, pending=True, target=target, blocker="destination identity changed",
                        fallback="retaining the original route to prevent duplicate execution")
        if target not in network.workers:
            return dict(request=key, pending=True, target=target, blocker="destination is now initiator-only",
                        fallback="preserving the original route until its receipt can be recovered")
        message = dict(request=key, project=project, target=target, body=selected)
        if "input_digest" in selected:
            message["bundle"] = json.loads(packets.fetch(home, project, key))
        # The worker commits (source, key) with the entire group. Retrying after a
        # lost response can only recover that group, even after a service restart.
        for attempt in range(2):
            if cancel.requested(fd, key):
                return cancel.withdraw(network, fd, key, project)
            try:
                result = network.call(target, message)
                if not result.get("pending"):
                    break
            except mesh.ERRORS as exc:
                result = dict(pending=True, blocker=str(exc)[:240])
            if not attempt:
                time.sleep(0.1)
        if result.get("pending"):
            return dict(result, request=key, target=target,
                        fallback="retried same target, retained for receipt " + key)
        if result.get("request") != key or result.get("destination") != target:
            return dict(result, request=key, target=target, error=result.get("error", "invalid receipt"))
        if "id" not in result and "error" not in result:
            raise ValueError("missing task ID from destination")
        try:
            mailbox.publish(fd, key + ".accepted", result, mailbox.MAX_REPLY)
        except FileExistsError:
            return mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
        return result


def pending(home):
    """Only the interactive account outbox is replayed by its own local service."""
    with mailbox.directory(home, create=True) as fd:
        names = set(os.listdir(fd))
    keys = set()
    for name in names:
        key, _, suffix = name.rpartition(".")
        if suffix in ("order", "intent") and mailbox.KEY.fullmatch(key):
            keys.add(key)
    return sorted(k for k in keys if k + ".withdrawn" not in names
                  and (k + ".accepted" not in names or k + ".withdraw" in names))
