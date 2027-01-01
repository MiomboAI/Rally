"""A portable work ID fixes one destination before any desk can submit.

There is no registry of work outside that worker. The check component detects
roster changes and transcription errors. It is never an access credential.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from . import mailbox, orders, preflight


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _token(target, device, nonce):
    check = _digest(json.dumps([target, device, nonce]))[:32]
    return f"w1:{target}:{nonce}:{check}"


def preview(network, home, key, order):
    evidence = {}
    result = preflight.inspect(network, home, key, order, evidence=evidence)
    target = result.get("target")
    if target:
        if evidence[target].get("desk_version") != 1:
            result.update(ready=False, error="selected worker needs an upgrade for shared work IDs")
        else:
            result["work_id"] = _token(target, network.members[target], uuid.uuid4().hex)
    return result


def destination(work_id, members, workers):
    parts = work_id.split(":") if isinstance(work_id, str) else []
    if (len(parts) != 4 or parts[0] != "w1" or not mailbox.SLUG.fullmatch(parts[1])
            or not all(mailbox.KEY.fullmatch(p) for p in parts[2:])):
        raise ValueError("expected the work ID from rally preflight --share")
    _, target, nonce, _ = parts
    if (target not in workers or target not in members
            or work_id != _token(target, members[target], nonce)):
        raise ValueError("work ID does not match the enrolled worker, keep the original ID and check the roster")
    return target


def pin(network, body):
    target = destination(body["work_id"], network.members, network.workers)
    if body.get("target", target) != target:
        raise ValueError("work ID belongs to a different target")
    return dict(body, target=target)


def lookup(network, key, project, work_id):
    target = destination(work_id, network.members, network.workers)
    query = dict(request=key, project=project, body=dict(action="work", work_id=work_id))
    reply = network.query(target, query)
    if (reply.get("request") != key or reply.get("destination") != target or reply.get("pending")
            or not reply.get("error") and reply.get("work_id") != work_id):
        return dict(error="cannot confirm shared work on " + target,
                    fallback="retry rally work with the same ID when the worker is reachable")
    return reply


def retry(store, source, key, request):
    """Reserve every sender key even when several keys resolve to one group."""
    rows = store.rows("SELECT digest,task FROM shared_retry WHERE source=? AND request=?", source, key)
    if rows:
        if rows[0]["digest"] != _digest(request):
            raise ValueError("request ID already used with different arguments")
        return rows[0]["task"]


def _intent(project, body):
    # A public display name can differ on each desk. Compare all other
    # arguments, including project confinement and the digest of private input.
    return json.dumps([project, {k: v for k, v in body.items() if k != "orchestrator"}],
                      sort_keys=True, allow_nan=False)


def match(store, config, source, project, key, body, request):
    """Called under the same write lock as enqueue and the first receipt."""
    members = config.get("members", {})
    target = destination(body["work_id"], members, config.get("workers", members))
    if target != body.get("target") or source not in members:
        raise ValueError("shared order requires its original destination and an enrolled sender")
    orders.lineage(body)
    rows = store.rows("""SELECT d.task,s.body FROM desk_order d JOIN submission s ON s.task=d.task
                         WHERE d.work_id=?""", body["work_id"])
    if rows:
        if _intent(*json.loads(rows[0]["body"])) != _intent(project, body):
            raise ValueError("work ID already used for a different order or project context")
        task = rows[0]["task"]
        store.db.execute("INSERT INTO shared_retry VALUES(?,?,?,?)", (source, key, _digest(request), task))
        return task
