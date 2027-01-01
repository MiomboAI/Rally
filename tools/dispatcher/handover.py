"""Worker-owned, two-party changes of desk management for a whole task group."""
from __future__ import annotations

import hashlib

from . import mailbox, mesh

LIFETIME = 15 * 60


def arguments(sub):
    parser = sub.add_parser("handoff", allow_abbrev=False,
                            help="offer, accept or revoke management of a task group")
    parser.add_argument("task", metavar="TASK_ID", help="any member of the group")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--to", metavar="PEER", help="offer management to one enrolled peer for 15 minutes")
    choice.add_argument("--accept", metavar="OFFER_ID", help="accept from the designated peer")
    choice.add_argument("--revoke", metavar="OFFER_ID", help="withdraw an outstanding offer as the owner")
    parser.add_argument("--key", help="retry an offer with the same request ID")
    parser.add_argument("--human", action="store_true", help="show the owner and offer details")


def _recipient(members, name, offer):
    if not isinstance(name, str) or name not in members:
        raise ValueError("choose an enrolled peer for the handoff")
    return hashlib.sha256((offer + members[name]).encode()).hexdigest()


def send(network, key, project, body):
    task = body.get("task")
    if not isinstance(task, str) or not mailbox.KEY.fullmatch(task):
        raise ValueError("expected a committed task ID")
    offer = body.get("accept", body.get("revoke", key))
    if not isinstance(offer, str) or not mailbox.KEY.fullmatch(offer):
        raise ValueError("expected the offer ID from rally status")
    query = dict(request=key, project=project, body=dict(action="status", task=task))
    reports = network.gather(query)
    matches = [(n, r["task"]) for n, r in reports.items() if r.get("task", {}).get("id") == task]
    if len(matches) != 1:
        raise ValueError("cannot identify one current worker for the task")
    target, row = matches[0]
    if "owner_revision" not in row:
        raise ValueError("worker does not support handoffs for this task")
    update = dict(body)
    if "to" in update:
        update.update(revision=row["owner_revision"], binding=_recipient(network.members, update["to"], key))
    try:
        reply = network.call(target, dict(query, target=target, body=update))
        if (reply.get("request") != key or reply.get("destination") != target or reply.get("pending")
                or not reply.get("error") and (reply.get("group") != row["group"]
                                               or reply.get("handoff", {}).get("id") != offer)):
            raise ValueError("worker did not confirm handoff")
        return reply
    except mesh.ERRORS:
        return dict(pending=True, request=key, task=task, target=target, blocker="handoff unconfirmed",
                    fallback=f"check rally status {task} or repeat the same handoff with --key {key}")


def current(store, job):
    """No migration of historical orders. A first offer also pins their original device."""
    origin = job.get("request_origin", {})
    group = job.get("group")
    rows = store.rows("""SELECT d.origin_device,d.work_id,o.* FROM desk_order d
                         LEFT JOIN desk_offer o ON o.task=d.task WHERE d.task=?
                         ORDER BY o.revision DESC LIMIT 1""", group) if group else []
    state = rows[0] if rows else {}
    if state.get("offer"):
        side = "recipient" if state["outcome"] == "accepted" else "sender"
        state.update(owner=state[side], device=state[side + "_device"],
                     version=2 * state["revision"] - int(state["outcome"] is None))
    else:
        state.update(owner=origin.get("source"), device=state.get("origin_device"), version=0)
    return state


def public(state, now):
    if not state["owner"]:
        return {}
    result = dict(owner=state["owner"], owner_revision=state["version"])
    if state.get("work_id"):
        result["work_id"] = state["work_id"]
    if state.get("offer"):
        expires = state["offered"] + LIFETIME
        status = state["outcome"] or ("pending" if state["offered"] <= now < expires else "expired")
        result["handoff"] = dict(id=state["offer"], sender=state["sender"], recipient=state["recipient"],
                                 state=status, expires_at=expires, resolved_at=state["resolved"])
    return result


def authorized(state, config, job, source, project):
    origin = job.get("request_origin", {})
    return (bool(origin.get("request")) and state["owner"] == source and origin.get("confined", "") == project
            and (not state["device"] or config.get("members", {}).get(source) == state["device"]))


def original(store, config, job, source, project):
    """Private material stays at the submitting device, independent of management."""
    origin = job.get("request_origin", {})
    if origin.get("source") != source or origin.get("confined", "") != project:
        return False
    device = current(store, job).get("origin_device")
    return not device or config.get("members", {}).get(source) == device


def apply(store, config, source, project, key, body):
    members = config["members"]
    task = body.get("task")
    fields = body.keys() - {"action", "task"}
    if (source not in members or not isinstance(task, str) or not mailbox.KEY.fullmatch(task)
            or fields not in ({"to", "binding", "revision"}, {"accept"}, {"revoke"})):
        raise ValueError("invalid handoff")
    with store.write():
        job = store.get(task)["job"]
        origin = job.get("request_origin", {})
        group = job.get("group")
        if not group or not origin.get("request") or origin.get("confined", "") != project:
            raise ValueError("handoff requires an accepted order in the same project context")
        state = current(store, job)
        now = store.clock()
        owner = authorized(state, config, job, source, project)
        if "to" in body:
            recipient = body["to"]
            if (_recipient(members, recipient, key) != body["binding"] or source == recipient
                    or type(body["revision"]) is not int):
                raise ValueError("choose a different enrolled peer with the same device in both rosters")
            if state.get("offer") == key:
                if (state["sender"] != source or state["sender_device"] != members[source]
                        or state["recipient"] != recipient or state["recipient_device"] != members[recipient]):
                    raise ValueError("offer ID already used with different arguments")
                return dict(group=group, **public(state, now))
            if not owner or body["revision"] != state["version"]:
                raise ValueError("only the current owner can offer a handoff at this revision")
            if store.rows("SELECT 1 FROM desk_offer WHERE offer=?", key):
                raise ValueError("offer ID has already been used")
            if public(state, now).get("handoff", {}).get("state") == "pending":
                raise ValueError("revoke the current offer before offering to another desk")
        else:
            accepting = "accept" in body
            offer = body["accept" if accepting else "revoke"]
            if not state.get("offer") or offer != state["offer"]:
                raise ValueError("unknown or superseded handoff")
            side = "recipient" if accepting else "sender"
            if source != state[side] or members[source] != state[side + "_device"]:
                raise ValueError("handoff belongs to another peer or device")
            outcome = "accepted" if accepting else "revoked"
            if state["outcome"] == outcome:
                return dict(group=group, **public(state, now))
            if state["outcome"]:
                raise ValueError("handoff already resolved")
            if accepting and (members.get(state["sender"]) != state["sender_device"]
                              or not state["offered"] <= now < state["offered"] + LIFETIME):
                raise ValueError("handoff expired or the owner device changed")
        if "revoke" not in body:
            rows = store.rows("SELECT state FROM task WHERE json_extract(job,'$.group')=?", group)
            if (len(rows) != job.get("agents", 1) or any(r["state"] == "moved" for r in rows)
                    or not any(r["state"] in ("queued", "running") for r in rows)):
                raise ValueError("handoff requires a complete group with queued or running work on this worker")
        if "to" in body:
            store.db.execute("INSERT OR IGNORE INTO desk_order(task,origin_device) VALUES(?,?)",
                             (group, members[source]))
            store.db.execute("INSERT INTO desk_offer VALUES(?,?,?,?,?,?,?,?,NULL,NULL)",
                             (group, (state.get("revision") or 0) + 1, key, source, members[source],
                              recipient, members[recipient], now))
        else:
            store.db.execute("UPDATE desk_offer SET outcome=?,resolved=? WHERE offer=?", (outcome, now, offer))
        return dict(group=group, **public(current(store, job), now))
