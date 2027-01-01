"""Origin-side cancellation. Never redirect a mutation or discard evidence."""
from __future__ import annotations

from . import mailbox, mesh


def task(network, key, project, task_id):
    """Discover the task by a read, then mutate only its owning worker."""
    if not isinstance(task_id, str) or not mailbox.KEY.fullmatch(task_id):
        raise ValueError("expected a committed task ID, or use cancel --request KEY for an order")
    query = dict(request=key, project=project, body=dict(action="status", task=task_id))
    reports = network.gather(query)
    missing = {name: r["reason"] for name, r in reports.items() if r.get("unreachable")}
    owners = [n for n, r in reports.items() if r.get("task", {}).get("id") == task_id]
    if not owners:
        return dict(error="no matching task on reachable workers", unavailable=missing,
                    fallback="retry cancel with the task ID, or withdraw the original order with cancel --request KEY")
    if len(owners) != 1:
        return dict(error="task identity is ambiguous, no cancellation sent")
    target = owners[0]
    message = dict(query, target=target, body=dict(action="cancel", task=task_id))
    if revision := reports[target]["task"].get("owner_revision"):
        message["body"]["owner_revision"] = revision
    try:
        result = network.call(target, message)
        if result.get("request") != key or result.get("destination") != target or result.get("pending"):
            raise ValueError("worker did not confirm cancellation")
        if result.get("error") or (result.get("task") == task_id and result.get("cancelled")):
            return result
        raise ValueError("invalid cancellation receipt")
    except mesh.ERRORS as exc:
        return dict(pending=True, task=task_id, target=target, blocker=str(exc)[:240],
                    fallback="check status and repeat cancel with the same task ID")


def _save(fd, name, value, limit):
    try:
        mailbox.publish(fd, name, value, limit)
        return value
    except FileExistsError:
        return mailbox.read(fd, name, limit)


def requested(fd, key):
    try:
        mailbox.read(fd, key + ".withdraw", mailbox.MAX_REQUEST)
    except FileNotFoundError:
        return False
    try:
        mailbox.read(fd, key + ".denied", mailbox.MAX_REPLY)
        return False
    except FileNotFoundError:
        return True


def withdraw(network, fd, key, project):
    """Persist withdrawal before any RPC. A lost reply can only retry withdrawal."""
    _save(fd, key + ".withdraw", dict(request=key), mailbox.MAX_REQUEST)
    try:
        return mailbox.read(fd, key + ".withdrawn", mailbox.MAX_REPLY)
    except FileNotFoundError:
        pass
    # Exclusive publication also fences a concurrent placement lookup. If a sender
    # pinned a route first, the worker may already have committed the whole group.
    route = _save(fd, key + ".route", dict(withdrawn=True), mailbox.MAX_REQUEST)
    if route.get("withdrawn"):
        result = dict(request=key, withdrawn=True, ids=[], cancelled_ids=[], draining_ids=[],
                      notice="withdrawn before a destination was selected")
    else:
        target, device = route["order"]["target"], route["device"]
        # The withdrawal intent was persisted first. Any send past a release
        # must have observed it or already published the new device here.
        step = 1
        while True:
            try:
                moved = mailbox.read(fd, key + f".move{step}.released", mailbox.MAX_REPLY)
            except FileNotFoundError:
                break
            target, device = moved["target"], moved["device"]
            step += 1
        try:
            if network.members.get(target) != device:
                raise ValueError("destination identity changed")
            if target not in network.workers:
                raise ValueError("original destination is no longer a worker")
            result = network.call(target, dict(request=key, project=project, target=target,
                                               body=dict(action="withdraw")))
            # Only an explicitly confirmed, already committed order can reject
            # withdrawal. Keep its receipt readable, without a perpetual retry.
            if (result.get("request") == key and result.get("destination") == target
                    and result.get("withdrawn") is False and result.get("error") and not result.get("pending")):
                return _save(fd, key + ".denied", result, mailbox.MAX_REPLY)
            if (result.get("request") != key or result.get("destination") != target
                    or result.get("withdrawn") is not True or result.get("pending")):
                raise ValueError(result.get("error") or "worker did not confirm withdrawal")
        except mesh.ERRORS as exc:
            return dict(pending=True, request=key, target=target, blocker=str(exc)[:240],
                        fallback="local delivery stopped, retrying withdrawal only via receipt " + key)
    return _save(fd, key + ".withdrawn", result, mailbox.MAX_REPLY)
