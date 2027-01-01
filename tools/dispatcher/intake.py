"""Destination receipts for peer orders and the shared, metadata-only task view."""
from __future__ import annotations

import json
import uuid

from . import activity, handover, mailbox, orders, provider_wait, queue_reasons, shared_work

PAGE = 20


def enqueue(store, config, order, *, source=None, confined="", key=None, check=None, automatic=False, transfer=None):
    if not store.db.in_transaction:
        with store.write():
            return enqueue(store, config, order, source=source, confined=confined, key=key,
                           check=check, automatic=automatic, transfer=transfer)
    job = orders.build(config, order, source=source, confined=confined)
    if automatic:
        job["automatic"] = True
    if transfer:
        job.update(moved_from=transfer["from"], order_id=transfer["ids"][0])
        job["authorization"] = "direct order " + job["order_id"]
    try:
        job = orders.resolve(job, config, store.clock())
    except ValueError as exc:
        why = dict(blocker=str(exc), fallback="retrying with fresh evidence each cycle")
    else:
        why = check(job) if check else {}
        why = why or dict(fallback="checking requested target or selecting an eligible worker")
    if key:
        job["request_origin"].update(request=key, confined=confined)
    if job.get("worktree") or job.get("capture_changes"):
        from . import coding
        coding.bind(store, job, config)
    count = job.get("agents", 1)
    ids = transfer["ids"] if transfer else [job["order_id"]] + [uuid.uuid4().hex for _ in range(count - 1)]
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
    details = {}
    if work_id := handover.current(store, job).get("work_id"):
        details.update(work_id=work_id, source=job["request_origin"]["source"])
    if job.get("capture_changes"):
        details["capture_changes"] = True
    if job.get("automatic") and job.get("resolved") and not job.get("worktree"):
        details["movable"] = True
        if job.get("provider"):
            details["provider"] = job["provider"]
    if job.get("moved_from"):
        details["moved_from"] = job["moved_from"]
    reply = dict(id=task, ids=ids or [task], state=row["state"], target=job.get("target"), harness=job.get("harness"),
                 model=job.get("model"), effort=job.get("effort"), fast=job.get("fast"),
                 persistent=job.get("persistent"), scope=job.get("scope"), mib=job.get("mib"),
                 **orders.lineage(job, strict=False), **details, **public_progress(row["why"], row["state"]))
    return queue_reasons.progress(reply)


def public_progress(why, state):
    # Never forward transport errors, paths, session contents or submitted text.
    progress = {key: why[key] for key in ("fallback", "blocker", "verification", "retry_at") if key in why}
    if isinstance(progress.get("verification"), dict):
        progress["verification"] = {k: v for k, v in progress["verification"].items() if k != "input_digest"}
    if state == "cancelled":
        # Preserve evidence in storage, but do not advertise a retry that was fenced.
        return {"verification": progress["verification"]} if progress.get("verification") else {}
    if state == "queued" and (wait := provider_wait.public(why.get("provider_wait"))):
        progress["provider_wait"] = wait
    if state == "queued":
        if why.get("reason_codes"):
            progress["reason_codes"] = queue_reasons.public_codes(why["reason_codes"])
        for field in ("blocked_since", "checked_at"):
            value = why.get(field)
            if type(value) in (int, float) and 0 < value < 253402300800:
                progress[field] = value
    if "held" in why and "blocker" not in why:
        progress.update(blocker="worker outcome uncertain", fallback="reconciling the original run")
    if "blocker" not in why and why.get("failure") in ("launch", "lost", "oom", "exit", "preparation", "native exit", "settings"):
        progress["blocker"] = why["failure"]
    if why.get("rejected"):
        progress["rejected"] = why["rejected"]
    return progress


def view(store, *, task=None, before=None, include_finished=False, observations=None,
         recipient=None, project=None, active_only=False, group_id=None):
    """Project routing metadata. Only an authenticated inbox may request original order keys."""
    where, values = ["t.state!='moved'"], []
    if task:
        where.append("t.id=?")
        values.append(task)
    elif group_id:
        where.append("json_extract(t.job,'$.group')=?")
        values.append(group_id)
    elif recipient:
        source, context, config = recipient
        where.extend(["json_extract(t.job,'$.request_origin.source')=?",
                      "coalesce(json_extract(t.job,'$.request_origin.confined'),'')=?",
                      "t.state IN ('running','succeeded','failed','held')"])
        values.extend((source, context))
        if active_only:
            where.append("t.state='running'")
        if project:
            where.append("json_extract(t.job,'$.project')=?")
            values.append(project)
    elif not include_finished:
        where.append("""(t.state IN ('queued','running','held') OR d.run IS NOT NULL
                         OR (a.run IS NOT NULL AND a.finished IS NULL))""")
    if before is not None:
        where.append("t.rowid < ?")
        values.append(before)
    clause = " WHERE " + " AND ".join(where) if where else ""
    limit = orders.MAX_AGENTS if group_id else PAGE
    rows = store.rows("""SELECT t.rowid AS cursor,t.id,t.created,t.state,t.generation,t.job,t.why,
                         a.machine,a.session,a.started,a.finished,a.run,d.run IS NOT NULL AS draining,
                         EXISTS(SELECT 1 FROM output o WHERE o.task=t.id AND o.run=a.run) AS review
                         FROM task t LEFT JOIN attempt a ON a.task=t.id AND a.generation=t.generation
                         LEFT JOIN draining d ON d.run=a.run""" + clause +
                      " ORDER BY t.rowid DESC LIMIT ?", *values, limit + 1)
    tasks, groups = [], {}
    for row in rows[:limit]:
        job = json.loads(row["job"])
        origin = job.get("request_origin", {})
        if recipient and not handover.original(store, config, job, source, context):
            continue
        why = json.loads(row["why"])
        progress = public_progress(why, row["state"])
        observation, revision = activity.describe(store, job, row, why.get("verification") or {}, observations)
        if observation:
            progress["activity"] = observation
        if recipient:
            progress["job_id"] = origin.get("request")
            if revision:
                progress["revision"] = revision
        if group := job.get("group"):
            if group not in groups:
                groups[group] = handover.public(handover.current(store, job), store.clock())
            progress.update(groups[group])
        if job.get("capture_changes"):
            progress["capture_changes"] = True
        draining = bool(row["draining"] or (row["state"] == "cancelled" and row["generation"]
                                           and row["finished"] is None))
        phase = row["state"]
        if job.get("order_id") and phase == "running" and not progress.get("verification"):
            phase = "verification pending" if progress.get("blocker") else "starting"
        if job.get("automatic"):
            progress["automatic"] = True
        if job.get("revisions"):
            progress["revisions"] = job["revisions"]
        if job.get("moved_from"):
            progress["moved_from"] = job["moved_from"]
        tasks.append(dict(id=row["id"], phase=phase, created=row["created"], source=origin.get("source", "coordinator"),
                          project=job.get("project"), harness=job.get("harness"),
                          kind=job.get("kind"), model=job.get("model"), session=row["session"], mib=job.get("mib"),
                          group=job.get("group"), member=job.get("member"), agents=job.get("agents", 1),
                          scope=job.get("scope"),
                          target=origin.get("target"), targets=sorted(job.get("targets", ())), machine=row["machine"],
                          state=row["state"], generation=row["generation"], draining=draining,
                          started=row["started"], finished=row["finished"], effort=job.get("effort"),
                          fast=job.get("fast"), persistent=job.get("persistent"),
                          **orders.lineage(job, strict=False), **progress))
    if task:
        if not tasks:
            moved = store.rows("SELECT why FROM task WHERE id=? AND state='moved'", task)
            if moved:
                return dict(redirect=json.loads(moved[0]["why"])["destination"])
            return dict(error="unknown task")
        attempts = store.rows("""SELECT generation,machine,session,started,finished FROM attempt
                                 WHERE task=? ORDER BY generation DESC LIMIT 50""", task)
        count = store.rows("SELECT count(*) AS n FROM attempt WHERE task=?", task)[0]["n"]
        return dict(task=queue_reasons.progress(tasks[0]), attempts=list(reversed(attempts)), attempt_count=count)
    return dict(tasks=[queue_reasons.progress(task) for task in tasks],
                before=rows[limit - 1]["cursor"] if len(rows) > limit else None)


def work(store, work_id, observations=None):
    """One compact read for all members, including terminal and cancelled tasks."""
    rows = store.rows("SELECT task FROM desk_order WHERE work_id=?", work_id)
    if not rows:
        return dict(error="no accepted order for this work ID on its worker")
    group = rows[0]["task"]
    job = store.get(group)["job"]
    listing = view(store, group_id=group, observations=observations)
    tasks = [{key: row[key] for key in ("id", "member", "state", "activity") if key in row}
             for row in reversed(listing["tasks"])]
    if listing["before"] or len(tasks) != job.get("agents", 1):
        return dict(error="incomplete shared task group")
    return dict(id=group, ids=[t["id"] for t in tasks], tasks=tasks, target=job["target"],
                project=job["project"], source=job["request_origin"]["source"],
                **orders.lineage(job, strict=False), **handover.public(handover.current(store, job), store.clock()))


def submit(store, config, source, project, key, body, at, *, check=None, automatic=False, transfer=None):
    """Commit the task and its retry key together, including definitive refusals."""
    request = json.dumps([project, body], sort_keys=True)
    with store.write():
        try:
            alias = shared_work.retry(store, source, key, request)
        except ValueError as exc:
            return dict(error=str(exc))
        if alias:
            return dict(receipt(store, alias), reused=True)
        rows = store.rows("SELECT body,task,refusal FROM submission WHERE source=? AND request=?", source, key)
        if rows:
            row = rows[0]
            if row["body"] != request:
                return dict(error="request ID already used with different arguments")
            task, refusal = row["task"], row["refusal"]
        elif transfer and any(store.rows("SELECT 1 FROM task WHERE id=?", task) for task in transfer["ids"]):
            return dict(error="transfer task ID already present")
        elif store.rows("SELECT 1 FROM withdrawal WHERE source=? AND project=? AND request=?", source, project, key):
            return dict(error="request withdrawn before acceptance")
        else:
            now = store.clock()
            if type(at) not in (int, float) or not 0 < at <= now + 15:
                task, refusal = None, "invalid request time or clock skew"
            else:
                try:
                    order = {k: v for k, v in body.items() if k not in ("action", "work_id")}
                    if "work_id" in body:
                        if automatic or transfer:
                            raise ValueError("shared work must stay on its selected worker")
                        alias = shared_work.match(store, config, source, project, key, body, request)
                        if alias:
                            return dict(receipt(store, alias), reused=True)
                    task = enqueue(store, config, order, source=source, confined=project, key=key,
                                   check=check, automatic=automatic, transfer=transfer)
                    refusal = None
                except ValueError as exc:
                    task, refusal = None, str(exc)
            store.db.execute("INSERT INTO submission VALUES(?,?,?,?,?,?)",
                             (source, key, request, task, refusal, store.clock()))
            if task and source in config.get("members", {}):
                store.db.execute("INSERT INTO desk_order VALUES(?,?,?)",
                                 (task, config["members"][source], body.get("work_id")))
        if refusal:
            return dict(error=refusal)
        return receipt(store, task)


def fence(store, *, task=None, group=None):
    """Cancel already authorized tasks under the caller's write transaction."""
    match = "t.id=?" if task else "json_extract(t.job,'$.group')=?"
    rows = store.rows("""SELECT t.id,t.state,a.run IS NOT NULL AND a.finished IS NULL AS draining
                         FROM task t LEFT JOIN attempt a ON a.task=t.id AND a.generation=t.generation
                         WHERE """ + match + " ORDER BY t.rowid", task or group)
    for row in rows:
        if store.cancel(row["id"]):
            row["state"] = "cancelled"
    return rows


def cancel(store, config, source, project, task, revision):
    """The current manager can fence one task. No process signals are sent."""
    with store.write():
        try:
            job = store.get(task)["job"]
        except ValueError:
            return dict(error="no matching task for this origin")
        state = handover.current(store, job)
        if not handover.authorized(state, config, job, source, project):
            return dict(error="only the current owner and project can cancel this task")
        if type(revision) is not int or revision != state["version"]:
            return dict(error="ownership changed, check current status before cancelling")
        row, = fence(store, task=task)
        if row["state"] != "cancelled":
            return dict(error="cannot cancel a " + row["state"] + " task", task=task, state=row["state"])
        return dict(task=task, state="cancelled", cancelled=True, draining=bool(row["draining"]),
                    notice="live sessions continue until exit" if row["draining"] else "no further launches")


def withdraw(store, config, source, project, key):
    """Serialize cancellation with acceptance, even if delivery is still in flight."""
    with store.write():
        if store.rows("SELECT 1 FROM shared_retry WHERE source=? AND request=?", source, key):
            return dict(withdrawn=False, error="shared retry cannot withdraw the order, use cancel TASK_ID as owner")
        rows = store.rows("SELECT body,task FROM submission WHERE source=? AND request=?", source, key)
        if rows and json.loads(rows[0]["body"])[0] != project:
            return dict(error="request belongs to a different project context")
        group = rows[0]["task"] if rows else None
        if group:
            job = store.get(group)["job"]
            state = handover.current(store, job)
            if (not handover.authorized(state, config, job, source, project)
                    or store.rows("SELECT 1 FROM desk_offer WHERE task=? AND outcome='accepted'", group)):
                return dict(withdrawn=False, error="order management changed, use cancel TASK_ID as current owner")
        store.db.execute("INSERT OR IGNORE INTO withdrawal VALUES(?,?,?,?)",
                         (source, project, key, store.clock()))
        tasks = []
        if group:
            tasks = fence(store, group=group)
        cancelled = [t for t in tasks if t["state"] == "cancelled"]
        return dict(withdrawn=True, ids=[t["id"] for t in tasks],
                    cancelled_ids=[t["id"] for t in cancelled],
                    draining_ids=[t["id"] for t in cancelled if t["draining"]],
                    notice="live sessions continue until exit, completed and held tasks are unchanged")


def respond(store, config, source, project, key, item, *, observations=None, **submission):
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
            return view(store, before=before, include_finished=body.get("all", False), observations=observations)
    elif (action == "status" and fields == {"task"} and isinstance(body["task"], str)
          and mailbox.KEY.fullmatch(body["task"])):
        result = view(store, task=body["task"], observations=observations)
        if "task" in result:
            job = store.get(body["task"])["job"]
            origin = job.get("request_origin", {})
            if handover.original(store, config, job, source, project):
                if isinstance(origin.get("request"), str) and mailbox.KEY.fullmatch(origin["request"]):
                    result["job_id"] = origin["request"]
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
            if handover.original(store, config, json.loads(rows[0]["job"]), source, project):
                return dict(task=body["task"], result=json.loads(rows[0]["value"]))
        return dict(error="no verified result for this origin")
    elif (action == "cancel" and fields <= {"task", "owner_revision"} and isinstance(body.get("task"), str)
          and mailbox.KEY.fullmatch(body["task"])):
        return cancel(store, config, source, project, body["task"], body.get("owner_revision", 0))
    elif action == "withdraw" and not fields and isinstance(key, str) and mailbox.KEY.fullmatch(key):
        return withdraw(store, config, source, project, key)
    elif action == "submit":
        return submit(store, config, source, project, key, body, item["at"], **submission)
    return dict(error="invalid request, submit a direct task with --task")
