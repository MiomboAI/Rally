"""Worker half of queue transfer. Reservation and release take the same database lock."""
from __future__ import annotations

import json

from . import handover, intake, mailbox, mesh, packets


def release(store, source, project, key, target, *, config):
    """An ambiguous delivery or an earlier attempt never confers permission to move."""
    with store.write():
        prior = store.rows("SELECT task,body FROM submission WHERE source=? AND request=?", source, key)
        if not prior or not prior[0]["task"] or json.loads(prior[0]["body"])[0] != project:
            return dict(error="no accepted request in this context")
        group = prior[0]["task"]
        first = store.get(group)["job"]
        state = handover.current(store, first)
        if state["version"]:
            return dict(error="a handoff keeps this group on its current worker", retained=True)
        if not handover.authorized(state, config, first, source, project):
            return dict(error="original sender identity changed", retained=True)
        rows = store.rows("""SELECT id,state,generation,job,why FROM task
                             WHERE json_extract(job,'$.group')=? ORDER BY rowid""", group)
        if not rows or len(rows) != json.loads(rows[0]["job"]).get("agents", 1):
            return dict(error="incomplete task group")
        ids = [r["id"] for r in rows]
        for row in rows:
            job = json.loads(row["job"])
            if (not job.get("automatic") or job.get("worktree") or job.get("resume_id")
                    or job.get("revisions") or row["generation"] != 0):
                return dict(error="this group must stay on its current worker", retained=True)
        if all(r["state"] == "moved" and json.loads(r["why"]).get("destination") == target for r in rows):
            return dict(released=True, successor=target, ids=ids)
        if any(r["state"] != "queued" for r in rows):
            return dict(error="group no longer queued", retained=True)
        # Only virgin jobs can move, including all siblings of a multi-agent request.
        # A duplicate submit at this worker can only recover the original receipt.
        store.db.executemany("UPDATE task SET state='moved',why=? WHERE id=?",
                             [(json.dumps(dict(destination=target)), task) for task in ids])
        return dict(released=True, successor=target, ids=ids)


def valid(transfer, order, workers):
    if not isinstance(transfer, dict) or set(transfer) != {"from", "ids"}:
        return False
    old, ids = transfer["from"], transfer["ids"]
    return (isinstance(old, str) and old in workers and old != order.get("target")
            and not order.get("worktree") and not order.get("resume_id")
            and isinstance(ids, list) and len(ids) == order.get("agents", 1)
            and all(isinstance(i, str) and mailbox.KEY.fullmatch(i) for i in ids)
            and len(set(ids)) == len(ids))


def pinned(order, receipt, target):
    """Reproduce the approved settings across hosts, including implicit choices."""
    next_order = dict(order, mib=receipt["mib"], target=target)
    for field in ("model", "harness", "effort", "provider"):
        if receipt.get(field):
            next_order[field] = receipt[field]
    return next_order


def fingerprint(body, ids):
    return packets.digest(json.dumps([body, ids], sort_keys=True, allow_nan=False).encode())


def confirm(store, successor, project, key, body):
    """Only the named successor can check a completed release. No prompt travels here."""
    origin = body.get("origin")
    if set(body) != {"action", "origin", "fingerprint"} or not isinstance(origin, str):
        return False
    rows = store.rows("SELECT task,body FROM submission WHERE source=? AND request=?", origin, key)
    if not rows or not rows[0]["task"]:
        return False
    context, order = json.loads(rows[0]["body"])
    receipt = intake.receipt(store, rows[0]["task"])
    if context != project or receipt["state"] != "moved" or not receipt.get("movable"):
        return False
    # All siblings are released by a single transaction, and can never leave moved.
    if store.get(receipt["id"])["why"].get("destination") != successor:
        return False
    expected = pinned(order, receipt, successor)
    return body["fingerprint"] == fingerprint(expected, receipt["ids"])


def approved(config, store, source, project, key, order, transfer):
    """After a lost acceptance, recover the local receipt even if the old worker is offline."""
    prior = store.rows("SELECT task FROM submission WHERE source=? AND request=?", source, key)
    if prior:
        # intake.submit separately enforces the exact immutable submission body.
        task = prior[0]["task"]
        return bool(task and intake.receipt(store, task)["ids"] == transfer["ids"]
                    and store.get(task)["job"].get("moved_from") == transfer["from"])
    old = transfer["from"]
    check = dict(action="confirm-release", origin=source, fingerprint=fingerprint(order, transfer["ids"]))
    try:
        reply = mesh.Mesh(config, timeout=4).call(old, dict(request=key, project=project, target=old, body=check))
        return (reply.get("request") == key and reply.get("destination") == old and reply.get("confirmed") is True)
    except mesh.ERRORS:
        return False
