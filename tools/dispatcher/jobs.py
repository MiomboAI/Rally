"""Follow an original sender key without placing, replaying or moving an order."""
from __future__ import annotations

import json
from pathlib import Path
import queue
import sys
import threading
import time
import uuid

from . import cancel, cli_views, client, mailbox, mesh, queue_reasons, rebalance, receipt_history, result_file, waiting


def arguments(sub, seconds):
    cmd = sub.add_parser("job", allow_abbrev=False,
                         help="look up an original request and all its tasks without retrying delivery")
    cmd.add_argument("key", metavar="REQUEST_ID")
    cmd.add_argument("--human", action="store_true", help="show every member and the confirmed route")
    cmd.add_argument("--follow", action="store_true", help="observe until all members finish")
    cmd.add_argument("--timeout", type=seconds, default=300, help="seconds to follow status (default 300)")
    cmd.add_argument("--interval", type=seconds, default=2, help="seconds between observations (default 2)")
    result = cmd.add_mutually_exclusive_group()
    result.add_argument("--output", type=Path, metavar="NEW_FILE",
                        help="save a published, verified review in a new private file")
    result.add_argument("--changes", action="store_true", help="read a coding result or question as JSON")
    cmd.add_argument("--member", type=int, metavar="N", help="which review to save with --output (starts at 1)")


def _pending(key, delivery, detail):
    return dict(version=1, job_id=key, delivery=delivery, pending=True, blocker=detail,
                fallback=f"Use rally receipt {key} on the sender to resume recovery of this order.")


def _saved(fd, key):
    """Return public delivery facts and a private device binding, without outbox writes."""
    saved, intent = client._saved(fd, key)
    order = saved["order"] if intent else saved
    if (order.get("action") != "submit" or type(order.get("agents", 1)) is not int
            or not 1 <= order.get("agents", 1) <= 256):
        raise ValueError("invalid local order")
    if cancel.requested(fd, key):
        try:
            row = mailbox.read(fd, key + ".withdrawn", mailbox.MAX_REPLY)
        except FileNotFoundError:
            return _pending(key, "withdrawing", "Withdrawal is not confirmed."), None
        if row.get("request") != key or row.get("withdrawn") is not True:
            raise ValueError("inconsistent withdrawal record")
        sets = {}
        for name in ("ids", "cancelled_ids", "draining_ids"):
            items = row[name]
            if (not isinstance(items, list) or len(items) > 256
                    or not all(isinstance(i, str) and mailbox.KEY.fullmatch(i) for i in items)
                    or len(set(items)) != len(items)):
                raise ValueError("inconsistent withdrawal members")
            sets[name] = items
        if not set(sets["draining_ids"]) <= set(sets["cancelled_ids"]) <= set(sets["ids"]):
            raise ValueError("inconsistent withdrawal states")
        return dict(version=1, job_id=key, delivery="withdrawn", **sets), None
    try:
        first = mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
    except FileNotFoundError:
        return _pending(key, "pending", "The sender has no confirmed acceptance."), None
    if "error" in first:
        if first.get("request") != key or first.get("pending") or "id" in first:
            raise ValueError("inconsistent refusal")
        return dict(version=1, job_id=key, delivery="rejected", error="Worker declined the original order.",
                    fallback=f"See rally receipt {key} for the saved refusal."), None
    _, current, device, _, prefix = rebalance._current(fd, key, first)
    if rebalance._read(fd, prefix + ".released") is not None:
        return _pending(key, "transferring", "The next worker has not confirmed acceptance."), None
    history = receipt_history.confirmed(fd, key, order, current)
    shared = {}
    if "work_id" in order:
        shared.update(work_id=order["work_id"], source=first["source"], reused=first.get("reused", False))
    return dict(version=1, job_id=key, delivery="accepted", destination=current["destination"],
                ids=history["ids"], history=history, **shared), device


def _route(network, home, key):
    if not isinstance(key, str) or not mailbox.KEY.fullmatch(key):
        raise ValueError("expected a request ID")
    try:
        with mailbox.directory(home, mailbox.local_project(home)) as fd:
            report, device = _saved(fd, key)
    except FileNotFoundError:
        raise ValueError("no matching local job records in this sender and project context") from None
    except (AttributeError, KeyError, TypeError, RecursionError):
        raise ValueError("inconsistent local job records") from None
    if device is not None:
        worker = report["destination"]
        if worker not in network.workers or network.members.get(worker) != device:
            raise ValueError("confirmed worker identity changed or is no longer enrolled")
    return report


def _query(network, home, job, task, action):
    worker = job["destination"]
    message = dict(request=uuid.uuid4().hex, project=mailbox.local_project(home), body=dict(action=action, task=task))
    reply = network.query(worker, message)
    if (not isinstance(reply, dict) or reply.get("request") != message["request"]
            or reply.get("destination") != worker or reply.get("redirect") or "error" in reply
            or reply.get("pending") or reply.get("unreachable")
            or not job.get("reused") and reply.get("job_id", job["job_id"]) != job["job_id"]):
        raise ValueError("worker could not confirm the requested " + action)
    return reply


def _statuses(network, home, job, deadline):
    """Bound concurrent read-only RPCs and return a row or a gap for every member."""
    todo, done = queue.Queue(), queue.Queue()
    ids, worker = job["ids"], job["destination"]
    for entry in enumerate(ids, 1):
        todo.put(entry)

    def read():
        while deadline is None or time.monotonic() < deadline:
            try:
                member, identity = todo.get_nowait()
            except queue.Empty:
                return
            try:
                task = _query(network, home, job, identity, "status")["task"]
                moves = job["history"]["moves"]
                if (task.get("id") != identity or task.get("target") != worker
                        or task.get("machine") not in (None, worker) or task.get("source") != job.get("source", network.name)
                        or task.get("work_id") != job.get("work_id")
                        or task.get("moved_from") != (moves[-1]["from"] if moves else None)
                        or task.get("group") != ids[0] or type(task.get("member")) is not int
                        or task["member"] != member or task.get("state") not in queue_reasons.TASK_STATES):
                    raise ValueError("inconsistent worker status")
                done.put((identity, queue_reasons.progress(task)))
            except (AttributeError, *mesh.ERRORS):
                done.put((identity, None))

    for _ in range(min(4, len(ids))):
        threading.Thread(target=read, daemon=True).start()
    rows = {}
    while len(rows) < len(ids):
        remaining = None if deadline is None else max(0, min(threading.TIMEOUT_MAX, deadline-time.monotonic()))
        try:
            identity, row = done.get(timeout=remaining)
        except queue.Empty:
            break
        rows[identity] = row
    return [rows[i] for i in ids if rows.get(i)], [i for i in ids if not rows.get(i)]


def inspect(network, home, key, *, deadline=None):
    job = _route(network, home, key)
    if job["delivery"] != "accepted":
        return job
    tasks, missing = _statuses(network, home, job, deadline)
    if _route(network, home, key) != job:
        return _pending(key, "changing", "The sender's records changed during this observation.")
    return dict(job, tasks=tasks, unavailable=missing, pending=bool(missing))


def _retrieve(network, home, job, member, path, changes):
    if job.get("source") and job["source"] != network.name:
        raise ValueError("private results stay on the original submitting peer")
    ids = job["ids"]
    if member is None and len(ids) != 1:
        raise ValueError("choose one review with --member N")
    if member is not None and not 1 <= member <= len(ids):
        raise ValueError("no such member in this job")
    task = job["tasks"][(member or 1) - 1]
    key, identity = job["job_id"], task["id"]
    if changes:
        from . import coding
        if task.get("capture_changes") is not True or task["state"] not in ("running", "succeeded"):
            raise ValueError("no current coding result or question")
        query = dict(action="changes", task=identity, order=key, target=job["destination"],
                     generation=task["generation"])
        reply = coding.send(network, home, uuid.uuid4().hex, query)
        if revision := reply.get("latest_revision"):
            # Direct changes reads stay revision-specific. The job view follows
            # the current round, even when the initial result is still frozen.
            reply = coding.send(network, home, uuid.uuid4().hex, dict(query, revision=revision))
        if reply.get("latest_revision") or reply.get("latest") is False:
            raise ValueError("The coding revision changed. Check the sender inbox again.")
    else:
        ready = task["state"] == "running" and (task.get("activity") or {}).get("signal") == "review"
        if not (ready or task["state"] == "succeeded") or (task.get("verification") or {}).get("confined") is not True:
            raise ValueError("no completed verified review for this member")
        reply = _query(network, home, job, identity, "result")
    current = _route(network, home, key)
    if any(job.get(k) != value for k, value in current.items()):
        raise ValueError("job changed while retrieving a result")
    if changes:
        job["coding"] = reply
    else:
        job["review"] = result_file.save(path, identity, reply)


def render(job):
    text = cli_views._text
    lines = ["Job  " + text(job["job_id"]), "Delivery  " + text(job["delivery"])]
    if job.get("work_id"):
        lines += ["Work ID  " + text(job["work_id"]), "Submitted by  " + text(job["source"])]
    if job.get("history"):
        history = job["history"]
        lines.append("Route  " + " → ".join([history["initial"], *(hop["to"] for hop in history["moves"])]))
        by_id = {task["id"]: task for task in job["tasks"]}
        rows = []
        for n, identity in enumerate(job["ids"], 1):
            task = by_id.get(identity)
            rows.append((n, identity, cli_views._phase(task) if task else "unconfirmed",
                         cli_views._blocker(task) if task else None, cli_views._next(task) if task else None))
        lines.extend(cli_views._table(("MEMBER", "TASK ID", "PHASE", "BLOCKER", "NEXT"), rows))
    if job["delivery"] == "withdrawn":
        for identity in job["ids"]:
            state = ("cancelled, draining" if identity in job["draining_ids"] else
                     "cancelled" if identity in job["cancelled_ids"] else "unchanged at withdrawal")
            lines.append(identity + "  " + state)
    if "review" in job:
        lines.append("Saved  " + text(job["review"]["output"]))
    lines.extend(text(job[k]) for k in ("blocker", "error", "fallback") if job.get(k))
    return "\n".join(lines)


def run(config, home, key, *, peer_wait, human, output, member, changes, follow, timeout, interval):
    if member is not None and (output is None or member < 1):
        raise ValueError("--member requires --output and a positive member number")
    if changes and human:
        raise ValueError("omit --human for private coding JSON")
    deadline = time.monotonic() + timeout if follow else None
    last = None
    try:
        while True:
            network = mesh.Mesh(config, peer_wait)
            job = inspect(network, home, key, deadline=deadline)
            code = 2 if job.get("pending") else int("error" in job)
            if not follow or job["delivery"] in ("withdrawn", "rejected"):
                if follow and job["delivery"] == "withdrawn":
                    code = 1
                break
            if not code and all(t["state"] in waiting.FINISHED for t in job["tasks"]):
                code = int(any(t["state"] != "succeeded" for t in job["tasks"]))
                break
            remaining = deadline - time.monotonic()
            if human and (line := render(job)) != last:
                print(line, file=sys.stderr, flush=True)
                last = line
            if remaining > 0:
                time.sleep(min(interval, remaining, threading.TIMEOUT_MAX))
            if time.monotonic() >= deadline:
                code = 124
                job["error"] = "timed out following this job"
                break
    except KeyboardInterrupt:
        code = 130
        job = dict(version=1, job_id=key, delivery="unconfirmed", error="stopped following this job")
    if (output or changes) and code not in (124, 130) and not job.get("pending") and not job.get("error"):
        if job["delivery"] != "accepted":
            raise ValueError("no result for this delivery")
        _retrieve(network, home, job, member, output, changes)
    print(render(job) if human else json.dumps(job, indent=2))
    return code
