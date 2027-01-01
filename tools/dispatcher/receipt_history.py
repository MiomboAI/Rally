"""Validate the sender's write-once transfers without exporting private routing data."""
from __future__ import annotations

import os

from . import mailbox, shared_work


SETTINGS = ("harness", "model", "provider", "effort", "fast", "persistent", "scope", "mib",
            "orchestrator", "workflow", "capture_changes")


def _require(condition):
    if not condition:
        raise ValueError("inconsistent transfer history")


def _acceptance(row, key, ids, worker, previous):
    _require(isinstance(worker, str) and mailbox.SLUG.fullmatch(worker))
    _require(row["request"] == key and row["id"] == ids[0] and row["ids"] == ids
             and row["destination"] == row["target"] == worker and row.get("moved_from") == previous
             and not row.get("pending") and "error" not in row and not row.get("withdrawn")
             and row.get("state") != "moved")


def confirmed(fd, key, order, reply):
    """Only a matched candidate, release and acceptance establish a hop."""
    try:
        route = mailbox.read(fd, key + ".route", mailbox.MAX_REQUEST)
        initial = route["order"]["target"]
        first = mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
        ids = first["ids"]
        _require(isinstance(ids, list) and ids and len(ids) == order.get("agents", 1)
                 and all(isinstance(i, str) and mailbox.KEY.fullmatch(i) for i in ids)
                 and len(set(ids)) == len(ids))
        _acceptance(first, key, ids, initial, None)
        _require(not order.get("target") or order["target"] == initial)
        moves = []
        visited = {initial}
        _require(isinstance(route["device"], str) and route["device"])
        if "work_id" in order:
            _require(order["work_id"] == route["order"].get("work_id") == first.get("work_id")
                     and order.get("target") == initial and mailbox.SLUG.fullmatch(first["source"])
                     and type(first.get("reused", False)) is bool and not first.get("movable"))
            shared_work.destination(order["work_id"], {initial: route["device"]}, [initial])
        devices = {route["device"]}
        current = first
        # A gap before a later acceptance must not look like a shorter chain.
        # A proposal alone can remain on disk after a reservation wins.
        names = {name for name in os.listdir(fd) if name.startswith(key + ".move")
                 and name.endswith((".accepted", ".released"))}
        while names:
            prefix = key + ".move" + str(len(visited))
            names.remove(prefix + ".accepted")
            names.remove(prefix + ".released")
            landed = mailbox.read(fd, prefix + ".accepted", mailbox.MAX_REPLY)
            _require(not order.get("target") and not order.get("worktree") and not order.get("resume_id")
                     and current.get("movable") is True and current["state"] == "queued")
            candidate = mailbox.read(fd, prefix + ".next", mailbox.MAX_REPLY)
            released = mailbox.read(fd, prefix + ".released", mailbox.MAX_REPLY)
            before, after = current["destination"], candidate["target"]
            current = landed["receipt"]
            _acceptance(current, key, ids, after, before)
            _require(candidate == released and isinstance(candidate["device"], str) and candidate["device"]
                     and candidate["device"] == landed["device"]
                     and candidate["device"] not in devices and after not in visited)
            _require(all(current.get(k) == first.get(k) and type(current.get(k)) is type(first.get(k))
                         for k in SETTINGS))
            moves.append({"from": before, "to": after, "confirmed": True})
            visited.add(after)
            devices.add(candidate["device"])
        # A concurrent advance can finish between the receipt read and this
        # walk. Do not combine different snapshots or expose a partial path.
        _require(current == reply)
        return dict(version=1, request=key, ids=ids, initial=initial, moves=moves)
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        raise ValueError("could not confirm transfer history, retry the original receipt") from exc
