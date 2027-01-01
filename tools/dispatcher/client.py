"""Peer selection, fleet reads and durable same-target delivery."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import stat
import time

from . import (amend, cancel, handover, mailbox, mesh, orders, packets, preflight, queue_reasons,
               rebalance, receipt_history, resource_diagnostics, shared_work)
from .preflight import _budget, placement
from .resources import host_gate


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
        if "owner" in body:
            owner = body.pop("owner")
            if not isinstance(owner, str) or not mailbox.SLUG.fullmatch(owner):
                raise ValueError("expected a desk peer name for --owner")
            filters["owner"] = owner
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
        for machine in reports.values():
            machine["host_gate"] = host_gate(machine)
            details = resource_diagnostics.describe(machine, machine.pop("diagnostics", None))
            if details:
                machine["diagnostics"] = details
        try:
            remember(home, request["project"], reports)
        except (OSError, ValueError):
            pass
        return dict(machines=reports, unavailable=missing)
    if action == "list":
        # Workers may still be running a revision without reason codes.
        tasks = [queue_reasons.progress(task) for r in reports.values() for task in r.get("tasks", [])
                 if all(task.get(k, task.get("source") if k == "owner" else None) == value
                        for k, value in filters.items())]
        before = None
        more = {name: r["before"] for name, r in reports.items() if r.get("before")}
        if body.get("all") and more:
            raw = json.dumps([history_scope(network, filters), more], separators=(",", ":")).encode()
            before = base64.urlsafe_b64encode(raw).decode()
        return dict(tasks=sorted(tasks, key=lambda t: (t["created"], t["id"]), reverse=True),
                    unavailable=missing, before=before)
    for result in reports.values():
        if action == "status" and "task" in result:
            return dict(result, task=queue_reasons.progress(result["task"]))
        if action == "result" and "result" in result:
            return result
    task = request["body"].get("task")
    if action == "status" and any(row.get("redirect") for row in reports.values()):
        return dict(error="task is changing workers, check the original receipt", unavailable=missing)
    if action in ("status", "result") and _local_request(home, request.get("project", ""), task):
        return dict(error=f"{task} is a local request ID. Use a task ID for rally {action}.",
                    fallback=f"Run rally receipt {task} to recover the task IDs or retry pending delivery.",
                    unavailable=missing)
    error = "no verified result for this origin" if action == "result" else "no matching task on reachable workers"
    return dict(error=error, unavailable=missing)


def send(network, home, key, body, *, batch=None):
    withdrawing = body is not None and body["action"] == "cancel" and set(body) == {"action", "order"}
    if withdrawing:
        key, body = body["order"], None
    if not isinstance(key, str) or not mailbox.KEY.fullmatch(key):
        raise ValueError("expected a stable 32-character lowercase hex request ID")
    project = mailbox.local_project(home)
    if body is not None and body["action"] == "preflight":
        if body.get("share"):
            return shared_work.preview(network, home, key, orders.body(body))
        return preflight.inspect(network, home, key, orders.body(body))
    if body is not None and body["action"] == "work":
        return shared_work.lookup(network, key, project, body.get("work_id"))
    if body is not None and body["action"] == "handoff":
        return handover.send(network, key, project, body)
    if body is not None and body["action"] == "amend":
        return amend.send(network, key, project, body)
    if body is not None and body["action"] in ("changes", "answer"):
        from . import coding
        return coding.send(network, home, key, body)
    if body is not None and body["action"] == "cancel":
        if set(body) != {"action", "task"}:
            raise ValueError("specify one task or request ID")
        return cancel.task(network, key, project, body["task"])
    if body is not None and body["action"] != "submit":
        return live(network, home, dict(request=key, project=project, body=body))
    if body is not None and "work_id" in body:
        body = shared_work.pin(network, body)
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
            accepted = mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
        except FileNotFoundError:
            pass
        else:
            return rebalance.advance(network, home, project, fd, key, accepted)
        try:
            route = mailbox.read(fd, key + ".route", mailbox.MAX_REQUEST)
        except FileNotFoundError:
            selected = original
            target = original.get("target")
            hint = preflight.hint(key, project, original)
            if target and "device" in saved and network.members.get(target) != saved["device"]:
                return dict(request=key, target=target, pending=True, blocker="destination identity changed",
                            fallback="retaining the original destination to prevent delivery to another device")
            if not target:
                if body is None and original.get("workflow"):
                    from . import workflow_batch
                    if workflow_batch.placing(fd, original["workflow"]):
                        return dict(request=key, pending=True, blocker="workflow placement in progress")
                try:
                    load = preflight.probe(network, hint, original)
                    if batch:
                        # Only narrow this query. The saved order remains automatic.
                        load = batch.candidates(key, load, original, floor_mib)
                    selected = placement(load, original, floor_mib)
                except ValueError as exc:
                    result = dict(request=key, pending=True, blocker=str(exc),
                                  fallback="saved for placement retry, use receipt " + key)
                    if isinstance(exc, preflight.NoPlacement):
                        result["reason_codes"] = exc.reason_codes
                    return result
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
        if not original.get("target") and not original.get("worktree") and original.get("project"):
            message["automatic"] = True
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
        if ("work_id" in original and "error" not in result and
                (result.get("work_id") != original["work_id"] or result.get("source") not in network.members)):
            return dict(request=key, target=target, pending=True, blocker="unconfirmed shared work receipt",
                        fallback="use rally work with the same ID to check the original worker")
        if message.get("automatic"):
            rebalance.track(fd, key, result)
        try:
            mailbox.publish(fd, key + ".accepted", result, mailbox.MAX_REPLY)
        except FileExistsError:
            return mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
        return result


def receipt(network, home, key, *, history=False):
    """Recover through the usual outbox before reporting a sender-confirmed route."""
    reply = send(network, home, key, None)
    if not history:
        return reply
    # The history is local evidence. Never pass through a worker's own claim.
    reply = dict(reply)
    reply.pop("history", None)
    if "error" in reply or reply.get("pending") or reply.get("withdrawn"):
        return reply
    with mailbox.directory(home, mailbox.local_project(home)) as fd:
        saved, intent = _saved(fd, key)
        order = saved["order"] if intent else saved
        reply["history"] = receipt_history.confirmed(fd, key, order, reply)
    return reply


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
                  and (k + ".accepted" not in names or k + ".withdraw" in names and k + ".denied" not in names))
