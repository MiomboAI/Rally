"""Owner-only corrections to queued orders. Never rewrite a submission or a launch."""
from __future__ import annotations

import json

from . import handover, mailbox, mesh, orders

FIELDS = ("repo", "mib", "model", "effort", "requires", "provider", "project")


def arguments(parser):
    parser.add_argument("task", metavar="TASK_ID")
    for field in FIELDS:
        if field == "project":
            parser.add_argument("--new-project", dest="project", metavar="NAME",
                                help="correct the project of one unstarted order from its original peer")
            continue
        parser.add_argument("--" + field, **({"type": int} if field == "mib" else
                            {"action": "append"} if field == "requires" else {}))
    parser.add_argument("--key", help="stable amendment ID for retry after an uncertain reply")


def send(network, key, project, body):
    task = body.get("task")
    if not isinstance(task, str) or not mailbox.KEY.fullmatch(task):
        raise ValueError("expected a committed task ID")
    change = {k: v for k, v in body.items() if k not in ("task", "action")}
    if not change or change.keys() - set(FIELDS):
        raise ValueError("specify a project, repository, memory budget, model, provider, effort or requirements")
    query = dict(request=key, project=project, body=dict(action="status", task=task))
    rows = network.gather(query)
    owners = [(n, r["task"]) for n, r in rows.items() if r.get("task", {}).get("id") == task]
    if len(owners) != 1:
        raise ValueError("cannot identify one current owner of the task")
    name, row = owners[0]
    update = dict(action="amend", task=task, change=change, revision=row.get("revisions", 0))
    if row.get("owner_revision"):
        update["owner_revision"] = row["owner_revision"]
    try:
        reply = network.call(name, dict(query, target=name, body=update))
        if (reply.get("destination") != name or reply.get("request") != key or reply.get("pending")
                or not (reply.get("error") or reply.get("amended") == task)):
            raise ValueError("worker did not confirm correction")
        return reply
    except mesh.ERRORS:
        return dict(pending=True, request=key, task=task, target=name, blocker="correction unconfirmed",
                    fallback="check task status or retry the same change with --key " + key)


def apply(store, config, source, project, key, body, check_repo):
    task, change, revision = body.get("task"), body.get("change"), body.get("revision")
    if (set(body) - {"owner_revision"} != {"action", "task", "change", "revision"} or not isinstance(task, str)
            or not mailbox.KEY.fullmatch(task) or type(revision) is not int or revision < 0
            or not isinstance(change, dict) or not change or change.keys() - set(FIELDS)):
        raise ValueError("invalid amendment")
    encoded = json.dumps(change, sort_keys=True, allow_nan=False)
    with store.write():
        row = store.get(task)
        job = row["job"]
        state = handover.current(store, job)
        if not handover.authorized(state, config, job, source, project) or not job.get("order_id"):
            if not state["version"]:
                raise ValueError("only the submitting peer and project can correct this order")
            raise ValueError("only the current owner and project can correct this order")
        version = body.get("owner_revision", 0)
        if type(version) is not int or version != state["version"]:
            raise ValueError("ownership changed, check current status before correcting")
        prior = store.rows("SELECT task,revision,changes FROM amendment WHERE source=? AND request=?", source, key)
        if prior:
            if prior[0]["task"] != task or prior[0]["changes"] != encoded:
                raise ValueError("amendment ID already used with different arguments")
            return dict(amended=task, revisions=prior[0]["revision"])
        if job.get("revisions", 0) != revision:
            raise ValueError("order changed during correction, check current status")
        if job.get("workflow") and (job.get("base_commit") or job.get("capture_changes")):
            raise ValueError("a coding plan requires the original approved settings")
        if (row["state"] != "queued" or job.get("resume_id")
                or store.rows("SELECT 1 FROM effect WHERE task=?", task)
                or any(a["finished"] is None or a["failure"] != "preparation" for a in store.history(task))):
            raise ValueError("only a queued order with no launch can be corrected")
        if "repo" in change and job.get("worktree"):
            raise ValueError("cannot change the repository of an existing worktree")
        if "project" in change and not isinstance(change["project"], str):
            raise ValueError("invalid project")
        if "project" in change and state["version"]:
            raise ValueError("a handoff keeps the original project")
        if "project" in change and (
                project or row["generation"] != 0 or job.get("agents", 1) != 1 or
                any(job.get(k) for k in ("worktree", "workflow", "parent_task", "base_commit", "capture_changes"))):
            raise ValueError("project correction requires one unconfined, unstarted standalone order")
        candidate = dict(job, **change)
        plain = dict(orders.body(candidate), task=job["purpose"])
        if "worktree" not in plain:
            plain.pop("branch", None)
        orders.validate(plain)
        if "project" in change:
            # Placement must derive a new logical workspace after this revision.
            candidate["targets"] = {}
        if "mib" in change and change["mib"] > config["node"]["max_mib"]:
            raise ValueError("memory exceeds the worker limit")
        if change.keys() & {"project", "repo"} and (problem := check_repo(candidate)):
            raise ValueError(problem)
        if change.keys() & {"model", "provider", "effort"}:
            candidate.pop("resolved", None)
            candidate = orders.resolve(candidate, config, store.clock())
        candidate["revisions"] = revision + 1
        now = store.clock()
        store.db.execute("INSERT INTO amendment VALUES(?,?,?,?,?,?)",
                         (source, key, task, revision + 1, encoded, now))
        store.db.execute("UPDATE task SET job=?,due=?,why=? WHERE id=?",
                         (json.dumps(candidate), now, json.dumps(dict(fallback="checking corrected order")), task))
        return dict(amended=task, revisions=revision + 1)
