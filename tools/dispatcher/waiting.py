"""Read-only task observation with a single wall-clock budget."""
from __future__ import annotations

from pathlib import Path
import queue
import threading
import time
import uuid

from . import mailbox, mesh, queue_reasons


FINISHED = frozenset(("succeeded", "failed", "held", "cancelled"))


def _poll(network, task, owner, deadline, *, movable=False):
    """Find a task once. An unrelated slow peer must not delay an answer."""
    request = dict(request=uuid.uuid4().hex, project=mailbox.local_project(Path.home()),
                   body=dict(action="status", task=task))
    replies = queue.Queue()

    def read(name):
        try:
            row = network.query(name, request)
            if row.get("unreachable"):
                raise ValueError(row.get("reason") or "worker did not confirm status")
            if row.get("destination") != name or row.get("request") != request["request"]:
                raise ValueError(row.get("error") or "unconfirmed status reply")
            if row.get("redirect"):
                raise ValueError("task has moved to another worker")
            if row.get("error") == "unknown task" and name != owner:
                row = None
            elif (row.get("error") or not isinstance(row.get("task"), dict)
                  or row["task"].get("id") != task):
                raise ValueError(row.get("error") or "worker returned a different task")
        except (AttributeError, *mesh.ERRORS) as exc:
            replies.put((name, None, str(exc)[:200] or type(exc).__name__))
        else:
            replies.put((name, row, None))

    # Use only bounded, read-only RPCs. A late reply can never commit or
    # resend work. Never join a stalled peer beyond the caller's deadline.
    def start(workers):
        for name in workers:
            threading.Thread(target=read, args=(name,), daemon=True).start()
        return set(workers)

    pending = start({owner} if owner else network.workers)
    unavailable = {}
    while pending:
        try:
            remaining = max(0, deadline - time.monotonic())
            name, row, error = replies.get(timeout=min(threading.TIMEOUT_MAX, remaining))
        except queue.Empty:
            unavailable.update({name: "status lookup timed out" for name in pending})
            break
        pending.remove(name)
        if row is not None:
            return row
        if error:
            unavailable[name] = error
            if name == owner and movable and time.monotonic() < deadline:
                # A release may precede adoption. Only a matching status from
                # an enrolled worker can establish the new owner.
                pending = start(set(network.workers) - {owner})
    return dict(unavailable=unavailable)


def wait(config, task, *, timeout, interval, peer_wait, progress=None):
    """Return an exit code and one JSON object. Never write to the outbox."""
    deadline = time.monotonic() + timeout
    owner = last = None
    unavailable = {}
    try:
        while (remaining := deadline - time.monotonic()) > 0:
            # Refresh the address map between polls so a disconnected worker
            # can return on another address under the same enrolled identity.
            network = mesh.Mesh(config, min(peer_wait, remaining))
            if not network.workers:
                return 1, dict(task_id=task, error="no workers in this roster", fallback="check rally doctor")
            movable = last is not None and last.get("state") == "queued" and last.get("automatic") is True
            reply = _poll(network, task, owner, deadline, movable=movable)
            unavailable = reply.get("unavailable", {})
            if "task" in reply:
                last = queue_reasons.progress(reply["task"])
                reply = dict(reply, task=last)
                state = last.get("state")
                owner = reply["destination"]
                if state in FINISHED:
                    return int(state != "succeeded"), reply
                if state not in ("running", "queued"):
                    return 1, dict(reply, task_id=task, error=f"unknown worker task state {state!r}")
            elif not unavailable:
                return 1, dict(task_id=task, error="no matching task on any worker",
                               fallback="check the task ID or use rally receipt with a request ID")
            if progress:
                progress(reply)
            time.sleep(max(0, min(interval, deadline - time.monotonic(), threading.TIMEOUT_MAX)))
        code, error = 124, "timed out waiting for task"
    except KeyboardInterrupt:
        code, error = 130, "stopped waiting for task"
    result = dict(error=error, task_id=task, unavailable=unavailable,
                  fallback="check rally status " + task + " or repeat rally wait with the same ID")
    if last:
        result["last_known"] = last
    return code, result
