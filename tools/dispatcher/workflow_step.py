"""Correlate receipts, worker status and private results for one sender-owned step."""
from __future__ import annotations

import base64

from . import change_set, client, coding, mailbox, packets, provider_wait, rebalance, receipt_history
from .workflow_plan import SETTINGS, LIMIT, fresh, matches, require, same


def route(fd, network, key, fields):
    initial = mailbox.read(fd, key + ".accepted", mailbox.MAX_REPLY)
    original = mailbox.read(fd, key + ".order", mailbox.MAX_REQUEST)
    require(original == dict(fields, action="submit"), "saved step differs from the approved order")
    _, receipt, device, _, _ = rebalance._current(fd, key, initial)
    receipt_history.confirmed(fd, key, original, receipt)
    worker = receipt["destination"]
    require(worker in network.workers and network.members[worker] == device
            and receipt["ids"] == [receipt["id"]]
            and all(receipt.get(k) == fields.get(k) for k in
                    (*SETTINGS, "persistent", "scope", "workflow", "capture_changes", "parent_task")),
            "unconfirmed worker or order settings")
    return dict(task=receipt["id"], worker=worker)


def query(network, context, address, action):
    worker, request = address["worker"], fresh()
    reply = network.call(worker, dict(request=request, target=worker, project=context,
                                      body=dict(action=action, task=address["task"])))
    require(reply.get("request") == request and reply.get("destination") == worker and not reply.get("pending"),
            "unconfirmed workflow reply")
    return reply


def status(network, context, address, fields):
    response = query(network, context, address, "status")
    row = response["task"]
    task, worker = address["task"], address["worker"]
    require(row["id"] == row["group"] == task and row["member"] == 1 and row["source"] == network.name
            and row["target"] == worker and type(row["generation"]) is int and row["generation"] >= 0
            and row["state"] in ("queued", "running", "held", "succeeded", "failed", "cancelled")
            and all(row.get(k) == fields.get(k) for k in
                    ("workflow", "kind", "project", "parent_task", "capture_changes", "scope", "persistent", *SETTINGS)),
            "unconfirmed execution identity")
    proof = row.get("verification")
    if row["state"] == "succeeded" or row["state"] == "running" and proof:
        require(row["generation"] > 0 and row["machine"] == worker
                and proof["execution"] == "supervised process" and proof["confined"] is True
                and proof["scope"] == fields["scope"] and proof["resumable"] is True
                and proof["settings"] == {k: fields[k] for k in (*SETTINGS, "persistent")},
                "missing workflow execution evidence")
    return row, response.get("resume")


def continuation(fd, network, home, context, fields, key, origin, source):
    value = mailbox.read(fd, key + ".snapshot", change_set.MAX_ENVELOPE + LIMIT)
    address = route(fd, network, origin, fields)
    row, resume = status(network, context, address, fields)
    snapshot = value["changes"]
    require(fields["kind"] == "coding" and row["state"] in ("running", "succeeded") and row["draining"] is False
            and value["digest"] == source["digest"] == change_set.digest(snapshot)
            and snapshot["generation"] == row["generation"] and snapshot["task"] == address["task"]
            and snapshot["worker"] == resume["target"] == address["worker"]
            and snapshot["project"] == fields["project"] and snapshot["base"] == fields["base_commit"]
            and resume.keys() == {"resume_id", "target", "worktree", "branch"}
            and resume["worktree"] == fields.get("worktree", "order-" + address["task"])
            and resume["branch"] == fields.get("branch", "lane/" + address["task"])
            and resume["resume_id"] == fields.get("resume_id", resume["resume_id"]),
            "the original coding session is not ready for a follow-up")
    after = snapshot.get("revision", "initial")
    require((origin == key and after == "initial") or (origin != key and after == source["workflow"]))
    current = coding.send(network, home, fresh(), dict(action="changes", order=origin,
                          target=address["worker"], task=address["task"], generation=row["generation"],
                          **({"revision": after} if origin != key else {})))
    require(current.get("latest") is True and current.get("digest") == source["digest"],
            "the original result has been superseded")
    if source.get("live"):
        return dict(address, origin=origin, generation=row["generation"], after=after,
                    digest=source["digest"], waiting=current.get("waiting") is True)
    require(row["state"] == "succeeded", "the original coding session is still active")
    return dict(resume, parent_task=address["task"])


def review(fd, network, context, address, key, state):
    reply = query(network, context, address, "result")
    if "result" not in reply and state == "running":
        return dict(state="running")
    result = reply["result"]
    data = base64.b64decode(result["content"], validate=True)
    require(reply["task"] == address["task"] and len(data) <= packets.RETURN_LIMIT
            and result["sha256"] == packets.digest(data))
    value = data.decode()
    require(change_set.text(value, packets.RETURN_LIMIT), "expected a nonempty review")
    same(fd, key + ".review", dict(review=value, digest=result["sha256"], **address))
    return dict(state="ready", digest=result["sha256"], review=value)


def exchange(fd, network, home, address, key, fields, row, resume, live):
    query = dict(order=live["origin"] if live else key, target=address["worker"],
                 task=address["task"], generation=row["generation"])
    if live:
        require(live["generation"] == row["generation"] and live["task"] == address["task"]
                and live["worker"] == address["worker"])
        query["revision"] = fields["workflow"]
        result = coding.send(network, home, fresh(), dict(query, action="revise", after=live["after"],
                             feedback=fields["task"], digest=live["digest"]))
        if result.get("accepted") is False:
            return dict(state="failed", reason_codes=["feedback_closed"])
        require(result.get("accepted") is True)
    reply = coding.send(network, home, fresh(), dict(query, action="changes"))
    if "changes" in reply:
        changes = reply["changes"]
        require(changes["base"] == fields["base_commit"] and type(changes["dirty"]) is bool
                and matches(change_set.OID, changes["head"]) and matches(change_set.OID, changes["tree"]))
        same(fd, key + ".snapshot", dict(changes=changes, digest=reply["digest"]), change_set.MAX_ENVELOPE + LIMIT)
        return dict(state="ready", digest=reply["digest"], base=changes["base"], head=changes["head"],
                    dirty=changes["dirty"], file_count=len(changes["files"]), summary=changes["summary"],
                    tests=changes["tests"], screenshots=len(changes["screenshots"]),
                    live=reply.get("waiting") is True,
                    can_continue=bool(reply.get("latest") and resume and (reply.get("waiting") or
                                      row["state"] == "succeeded" and not row["draining"])))
    if reply.get("unavailable") or row["state"] == "succeeded":
        return dict(state="failed", reason_codes=["snapshot_unavailable"])
    question = reply.get("question")
    if question is None:
        return dict(state="running")
    require(question.keys() == {"id", "question", "digest"} and matches(mailbox.KEY, question["id"])
            and change_set.text(question["question"], 2048)
            and change_set.digest(dict(id=question["id"], question=question["question"])) == question["digest"])
    return dict(state="question", question=question)


def advance(fd, network, home, context, key, fields, *, live=None, batch=None):
    # An observed successful exit cannot be retried or moved. Keep that
    # result usable after its worker goes offline. Follow-ups always recheck
    # the live receipt, saved session and checkout separately.
    try:
        record = mailbox.read(fd, key + ".complete", LIMIT)
    except FileNotFoundError:
        pass
    else:
        value = record["result"]
        require(record["digest"] == change_set.digest([fields, value]) and value["state"] == "ready")
        return value
    if live:
        original = mailbox.read(fd, live["origin"] + ".order", mailbox.MAX_REQUEST)
        require(original.pop("action") == "submit")
        address = route(fd, network, live["origin"], original)
        row, resume = status(network, context, address, original)
    else:
        receipt = client.send(network, home, key, dict(fields, action="submit"), batch=batch)
        if receipt.get("pending"):
            return dict(state="pending", reason_codes=receipt.get("reason_codes") or ["delivery"])
        if receipt.get("error") or receipt.get("withdrawn"):
            return dict(state="failed", reason_codes=["order_refused"])
        address = route(fd, network, key, fields)
        row, resume = status(network, context, address, fields)
    value = dict(address, generation=row["generation"], state=row["state"],
                 reason_codes=row.get("reason_codes", []), retry_at=row.get("retry_at"))
    if row["state"] == "queued" and (info := provider_wait.public(row.get("provider_wait"))):
        value["provider_wait"] = info
    if row["state"] not in ("running", "succeeded") or not row.get("verification"):
        return value
    if fields["kind"] == "review":
        value.update(review(fd, network, context, address, key, row["state"]))
    else:
        value.update(exchange(fd, network, home, address, key, fields, row, resume, live))
    if row["state"] == "succeeded" and not row["draining"] and value["state"] == "ready":
        same(fd, key + ".complete", dict(result=value, digest=change_set.digest([fields, value])))
    return value
