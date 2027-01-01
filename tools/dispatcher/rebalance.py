"""Durable sender-side transfers of automatic orders that have never launched.

Keep the original device, intent and acceptance immutable. Each hop publishes a
single candidate, then a release receipt, then an acceptance. Retrying a lost
reply repeats the same operation. Neither timeouts nor missing status permit
changing a worker. A device cannot be visited twice for the same request.
"""
from __future__ import annotations

import json
import os

from . import cancel, mailbox, mesh, packets, preflight, reassignment


def _read(fd, name):
    try:
        return mailbox.read(fd, name, mailbox.MAX_REPLY)
    except FileNotFoundError:
        return None


def _save(fd, name, record):
    try:
        mailbox.publish(fd, name, record, mailbox.MAX_REPLY)
        return record
    except FileExistsError:
        return mailbox.read(fd, name, mailbox.MAX_REPLY)


def watched(home):
    with mailbox.directory(home, create=True) as fd:
        names = set(os.listdir(fd))
    return sorted(k for name in names if name.endswith(".watch") and mailbox.KEY.fullmatch(k := name[:-6])
                  and k + ".accepted" in names and k + ".settled" not in names and k + ".withdraw" not in names)


def track(fd, key, reply):
    if reply.get("movable") and reply.get("state") == "queued":
        _save(fd, key + ".watch", dict(id=reply["id"]))


def _confirmed(network, target, key, project, **parts):
    result = network.call(target, dict(request=key, project=project, target=target, **parts))
    if (not isinstance(result, dict) or result.get("pending") or result.get("request") != key
            or result.get("destination") != target):
        raise ValueError("unconfirmed queue transfer")
    return result


def _current(fd, key, receipt):
    route = mailbox.read(fd, key + ".route", mailbox.MAX_REQUEST)
    visited = {receipt["destination"]}
    device = route["device"]
    while True:
        prefix = key + ".move" + str(len(visited))
        landed = _read(fd, prefix + ".accepted")
        if landed is None:
            return route["order"], receipt, device, visited, prefix
        receipt = landed["receipt"]
        if receipt["destination"] in visited:
            raise ValueError("invalid repeated destination in request history")
        device = landed["device"]
        visited.add(receipt["destination"])


def _destination(network, key, project, order, current, visited, saved=None):
    """Only a currently blocked owner and a ready, compatible peer justify release."""
    reports = preflight.probe(network, preflight.hint(key, project, order), order)
    if not reports.get(current, {}).get("can_reassign"):
        return None
    plan = preflight.assess(reports, order)
    if plan["workers"].get(current, {}).get("ready"):
        return None
    available = {n: r for n, r in reports.items() if n not in visited and r.get("can_reassign")
                 and plan["workers"].get(n, {}).get("ready")}
    if saved:
        return saved if saved["target"] in available else None
    if available:
        name = preflight.placement(available, order)["target"]
        return dict(target=name, device=network.members[name])


def advance(network, home, project, fd, key, original):
    if not _read(fd, key + ".watch"):
        return original
    order, receipt, device, visited, prefix = _current(fd, key, original)
    if _read(fd, key + ".settled") or cancel.requested(fd, key):
        return receipt
    current = receipt["destination"]
    pinned = reassignment.pinned(order, receipt, current)
    candidate = _read(fd, prefix + ".next")
    try:
        released = _read(fd, prefix + ".released")
        if not released:
            if network.members.get(current) != device or current not in network.workers:
                raise ValueError("original destination unavailable")
            status = _confirmed(network, current, key, project, body=dict(action="status", task=receipt["id"]))
            task = status.get("task", {})
            if status.get("redirect"):
                # The release committed but its reply or local publication was lost.
                if not candidate or status["redirect"] != candidate["target"]:
                    raise ValueError("unconfirmed successor")
            else:
                if not isinstance(task, dict) or task.get("id") != receipt["id"]:
                    raise ValueError("owner could not confirm task")
                if (task.get("state") != "queued" or task.get("generation") or task.get("revisions")
                        or task.get("owner_revision")):
                    _save(fd, key + ".settled", dict(destination=current))
                    return receipt
                proposed = _destination(network, key, project, pinned, current, visited, candidate)
                if not proposed:
                    return receipt
                candidate = _save(fd, prefix + ".next", proposed)
                if candidate != proposed:
                    return receipt
        target = candidate["target"]
        if (target in visited or network.members.get(target) != candidate["device"]
                or target not in network.workers):
            raise ValueError("proposed destination identity changed")
        ids = receipt["ids"]
        parts = dict(body=dict(pinned, action="adopt", target=target), transfer={"from": current, "ids": ids})
        if "input_digest" in order:
            data = packets.fetch(home, project, key)
            if packets.digest(data) != order["input_digest"]:
                raise ValueError("staged input changed")
            parts["bundle"] = json.loads(data)
        if not released:
            if cancel.requested(fd, key):
                return cancel.withdraw(network, fd, key, project)
            reply = _confirmed(network, current, key, project, body=dict(action="release", successor=target))
            if reply.get("error"):
                # A launch, amendment or cancellation won the transaction.
                if reply.get("retained") is True:
                    _save(fd, key + ".settled", dict(destination=current))
                    return receipt
                raise ValueError("release not confirmed")
            if reply.get("released") is not True or reply.get("successor") != target or reply.get("ids") != ids:
                raise ValueError("incorrect release receipt")
            _save(fd, prefix + ".released", candidate)
        # Publication of the release precedes this check. A concurrent
        # withdrawal either stops this send or fences it at its new owner.
        if cancel.requested(fd, key):
            return cancel.withdraw(network, fd, key, project)
        landed = _confirmed(network, target, key, project, **parts)
        if landed.get("ids") != ids or landed.get("id") != receipt["id"]:
            raise ValueError("new worker did not confirm original IDs")
        result = _save(fd, prefix + ".accepted", dict(receipt=landed, device=candidate["device"]))
        return result["receipt"]
    except mesh.ERRORS:
        if not candidate:
            return receipt
        return dict(request=key, pending=True, id=receipt["id"], ids=receipt["ids"], target=candidate["target"],
                    blocker="automatic transfer not yet confirmed",
                    fallback="reconciling the saved destination with the original request ID")
