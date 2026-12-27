"""Destination receipts for peer orders and the shared, metadata-only task view."""
from __future__ import annotations

import json
import uuid

from . import mailbox, orders

PAGE = 20


def enqueue(store, config, order, *, source=None, confined="", key=None):
    if not store.db.in_transaction:
        with store.write():
            return enqueue(store, config, order, source=source, confined=confined, key=key)
    job = orders.build(config, order, source=source, confined=confined)
    try:
        job = orders.resolve(job, config, store.clock())
    except ValueError as exc:
        why = dict(blocker=str(exc), fallback="retrying with fresh evidence each cycle")
    else:
        why = dict(fallback="checking requested target or selecting an eligible worker")
    if key:
        job["request_origin"].update(request=key, confined=confined)
    count = job.get("agents", 1)
    ids = [job["order_id"]] + [uuid.uuid4().hex for _ in range(count - 1)]
    for index, identity in enumerate(ids, 1):
        item = dict(job, order_id=identity, group=ids[0], member=index)
        if "worktree" not in job:
            item["branch"] = "lane/" + identity
        store.submit(item, why=why)
    return ids[0]


def receipt(store, task):
    row = store.get(task)
    job = row["job"]
    ids = [r["id"] for r in store.rows(
        "SELECT id FROM task WHERE json_extract(job,'$.group')=? ORDER BY rowid", task)]
    return dict(id=task, ids=ids or [task], state=row["state"], target=job.get("target"), harness=job.get("harness"),
                model=job.get("model"), effort=job.get("effort"), fast=job.get("fast"),
                persistent=job.get("persistent"), scope=job.get("scope"), mib=job.get("mib"),
                **orders.lineage(job, strict=False), **public_progress(row["why"], row["state"]))


def public_progress(why, state):
    # Never forward transport errors, paths, session contents or submitted text.
    progress = {key: why[key] for key in ("fallback", "blocker", "verification", "retry_at") if key in why}
    if isinstance(progress.get("verification"), dict):
        progress["verification"] = {k: v for k, v in progress["verification"].items() if k != "input_digest"}
    if state == "cancelled":
        # Preserve evidence in storage, but do not advertise a retry that was fenced.
        return {"verification": progress["verification"]} if progress.get("verification") else {}
    if "held" in why and "blocker" not in why:
        progress.update(blocker="worker outcome uncertain", fallback="reconciling the original run")
    if "blocker" not in why and why.get("failure") in ("launch", "lost", "oom", "exit", "preparation", "native exit", "settings"):
        progress["blocker"] = why["failure"]
    if why.get("rejected"):
        progress["rejected"] = why["rejected"]
    return progress


def view(store, *, task=None, before=None, include_finished=False):
    """Project only public routing metadata. Never return jobs, prompts, errors or paths."""
    where, values = [], []
    if task:
        where.append("t.id=?")
        values.append(task)
    elif not include_finished:
        where.append("""(t.state IN ('queued','running','held') OR d.run IS NOT NULL
                         OR (a.run IS NOT NULL AND a.finished IS NULL))""")
    if before is not None:
        where.append("t.rowid < ?")
        values.append(before)
    clause = " WHERE " + " AND ".join(where) if where else ""
    rows = store.rows("""SELECT t.rowid AS cursor,t.id,t.created,t.state,t.generation,t.job,t.why,
                         a.machine,a.session,a.started,a.finished,d.run IS NOT NULL AS draining
                         FROM task t LEFT JOIN attempt a ON a.task=t.id AND a.generation=t.generation
                         LEFT JOIN draining d ON d.run=a.run""" + clause +
                      " ORDER BY t.rowid DESC LIMIT ?", *values, PAGE + 1)
    tasks = []
    for row in rows[:PAGE]:
        job = json.loads(row["job"])
        origin = job.get("request_origin", {})
        progress = public_progress(json.loads(row["why"]), row["state"])
        draining = bool(row["draining"] or (row["state"] == "cancelled" and row["generation"]
                                           and row["finished"] is None))
        phase = row["state"]
        if job.get("order_id") and phase == "running" and not progress.get("verification"):
            phase = "verification pending" if progress.get("blocker") else "starting"
        tasks.append(dict(id=row["id"], phase=phase, created=row["created"], source=origin.get("source", "coordinator"),
                          project=job.get("project"), harness=job.get("harness"),
                          kind=job.get("kind"), model=job.get("model"), session=row["session"], mib=job.get("mib"),
                          group=job.get("group"), member=job.get("member"), scope=job.get("scope"),
                          target=origin.get("target"), targets=sorted(job.get("targets", ())), machine=row["machine"],
                          state=row["state"], generation=row["generation"], draining=draining,
                          started=row["started"], finished=row["finished"], effort=job.get("effort"),
                          fast=job.get("fast"), persistent=job.get("persistent"),
                          **orders.lineage(job, strict=False), **progress))
    if task:
        if not tasks:
            return dict(error="unknown task")
        attempts = store.rows("""SELECT generation,machine,session,started,finished FROM attempt
                                 WHERE task=? ORDER BY generation DESC LIMIT 50""", task)
        count = store.rows("SELECT count(*) AS n FROM attempt WHERE task=?", task)[0]["n"]
        return dict(task=tasks[0], attempts=list(reversed(attempts)), attempt_count=count)
    return dict(tasks=tasks, before=rows[PAGE - 1]["cursor"] if len(rows) > PAGE else None)


def submit(store, config, source, project, key, body, at):
    """Commit the task and its retry key together, including definitive refusals."""
    request = json.dumps([project, body], sort_keys=True)
    with store.write():
        rows = store.rows("SELECT body,task,refusal FROM submission WHERE source=? AND request=?", source, key)
        if rows:
            row = rows[0]
            if row["body"] != request:
                return dict(error="request ID already used with different arguments")
            task, refusal = row["task"], row["refusal"]
        elif store.rows("SELECT 1 FROM withdrawal WHERE source=? AND project=? AND request=?", source, project, key):
            return dict(error="request withdrawn before acceptance")
        else:
            now = store.clock()
            if type(at) not in (int, float) or not 0 < at <= now + 15:
                task, refusal = None, "invalid request time or clock skew"
            else:
                try:
                    order = {k: v for k, v in body.items() if k != "action"}
                    task = enqueue(store, config, order, source=source, confined=project, key=key)
                    refusal = None
                except ValueError as exc:
                    task, refusal = None, str(exc)
            store.db.execute("INSERT INTO submission VALUES(?,?,?,?,?,?)",
                             (source, key, request, task, refusal, store.clock()))
        if refusal:
            return dict(error=refusal)
        return receipt(store, task)


def fence(store, source, project, *, task=None, group=None):
    """Cancel one task or a whole group under the caller's write transaction."""
    match = "t.id=?" if task else "json_extract(t.job,'$.group')=?"
    rows = store.rows("""SELECT t.id,t.state,a.run IS NOT NULL AND a.finished IS NULL AS draining
                         FROM task t LEFT JOIN attempt a ON a.task=t.id AND a.generation=t.generation
                         WHERE json_extract(t.job,'$.request_origin.source')=?
                         AND json_extract(t.job,'$.request_origin.confined')=?
                         AND """ + match + " ORDER BY t.rowid", source, project, task or group)
    for row in rows:
        if store.cancel(row["id"]):
            row["state"] = "cancelled"
    return rows


def cancel(store, source, project, task):
    """The authenticated origin can fence one task. No process signals are sent."""
    with store.write():
        rows = fence(store, source, project, task=task)
        if not rows:
            return dict(error="no matching task for this origin")
        row = rows[0]
        if row["state"] != "cancelled":
            return dict(error="cannot cancel a " + row["state"] + " task", task=task, state=row["state"])
        return dict(task=task, state="cancelled", cancelled=True, draining=bool(row["draining"]),
                    notice="live sessions continue until exit" if row["draining"] else "no further launches")


def withdraw(store, source, project, key):
    """Serialize cancellation with acceptance, even if delivery is still in flight."""
    with store.write():
        rows = store.rows("SELECT body,task FROM submission WHERE source=? AND request=?", source, key)
        if rows and json.loads(rows[0]["body"])[0] != project:
            return dict(error="request belongs to a different project context")
        store.db.execute("INSERT OR IGNORE INTO withdrawal VALUES(?,?,?,?)",
                         (source, project, key, store.clock()))
        tasks = []
        if rows and rows[0]["task"]:
            tasks = fence(store, source, project, group=rows[0]["task"])
        cancelled = [t for t in tasks if t["state"] == "cancelled"]
        return dict(withdrawn=True, ids=[t["id"] for t in tasks],
                    cancelled_ids=[t["id"] for t in cancelled],
                    draining_ids=[t["id"] for t in cancelled if t["draining"]],
                    notice="live sessions continue until exit, completed and held tasks are unchanged")


def respond(store, config, source, project, key, item):
    """Worker input cannot supply a job, worker identity, authority or launch command."""
    if source not in config["nodes"]:
        return dict(error="unknown request source")
    if not isinstance(item, dict) or set(item) != {"at", "body"} or not isinstance(item["body"], dict):
        return dict(error="invalid request")
    body = item["body"]
    action = body.get("action")
    fields = set(body) - {"action"}
    if action == "list" and fields <= {"before", "all"} and type(body.get("all", False)) is bool:
        before = body.get("before")
        if before is None or type(before) is int and 0 < before < 2**63:
            return view(store, before=before, include_finished=body.get("all", False))
    elif (action == "status" and fields == {"task"} and isinstance(body["task"], str)
          and mailbox.KEY.fullmatch(body["task"])):
        result = view(store, task=body["task"])
        if "task" in result:
            job = store.get(body["task"])["job"]
            origin = job.get("request_origin", {})
            if origin.get("source") == source and origin.get("confined", "") == project:
                if resume := store.resume(body["task"]):
                    result["resume"] = resume
        return result
    elif action == "result" and fields == {"task"} and isinstance(body["task"], str) and mailbox.KEY.fullmatch(body["task"]):
        rows = store.rows("""SELECT t.job, o.value FROM task t
                             JOIN attempt a ON a.task=t.id AND a.generation=t.generation
                             JOIN output o ON o.task=t.id AND o.run=a.run
                             WHERE t.id=? AND t.state IN ('running','succeeded')
                             AND json_extract(t.why,'$.verification.confined')=1""", body["task"])
        if rows:
            origin = json.loads(rows[0]["job"]).get("request_origin", {})
            if origin.get("source") == source and origin.get("confined", "") == project:
                return dict(task=body["task"], result=json.loads(rows[0]["value"]))
        return dict(error="no verified result for this origin")
    elif (action == "cancel" and fields == {"task"} and isinstance(body["task"], str)
          and mailbox.KEY.fullmatch(body["task"])):
        return cancel(store, source, project, body["task"])
    elif action == "withdraw" and not fields and isinstance(key, str) and mailbox.KEY.fullmatch(key):
        return withdraw(store, source, project, key)
    elif action == "submit":
        return submit(store, config, source, project, key, body, item["at"])
    return dict(error="invalid request, submit a direct task with --task")
