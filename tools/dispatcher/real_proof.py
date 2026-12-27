"""One supervised interactive arithmetic task in a private disposable worktree."""
from __future__ import annotations

import json
import time

from . import scope, supervision
from . import orders


def verify(store, task, root):
    row = store.get(task)
    attempts = store.history(task)
    job = row["job"]
    if row["state"] != "succeeded" or not job.get("proof") or len(attempts) != 1:
        raise ValueError("proof lacks a unique successful attempt")
    attempt = attempts[0]
    run = attempt["run"]
    status = json.loads(attempt["evidence"])
    receipt = store.rows("SELECT * FROM effect WHERE task=? AND key='launch/1'", task)
    projection = store.rows("""SELECT p.digest,p.created,f.consumed FROM projection p JOIN forwarded f
                               ON p.run=f.run WHERE p.run=?""", run)
    if (len(projection) != 1 or len(receipt) != 1 or receipt[0]["state"] != "done" or json.loads(receipt[0]["receipt"]) != run
            or not scope.matches(status, run, attempt["mib"]) or status.get("answer") != 42
            or row["result"] != {"run": run, "checkpoint": None, "answer": 42}
            or store.finish(attempt, result="duplicate")):
        raise ValueError("record, limits or result fence unverified")
    path = root / ("real-proof-" + task + ".json")
    report = dict(at=time.time(), evidence=str(path), task=task, attempt=attempt, status=status,
                  recorder=projection[0],
                  accepted=1, duplicate_accepted=False, answer=42)
    scope.atomic(path, report)
    return report


def submit(config, store, root, project, target, timeout=300):
    if not project or target not in config["nodes"]:
        raise ValueError("proof requires --project and --target")
    job = orders.build(config, dict(project=project, target=target, task="Disposable arithmetic proof"))
    job = orders.resolve(dict(job, proof=True), config, store.clock())
    state = supervision.status(root)
    if not state["enabled"] or not state["running"] or state.get("mode") != "serve":
        raise ValueError("start the desk dispatcher first")
    task = store.submit(job)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = store.get(task)
        if row["state"] == "succeeded":
            return verify(store, task, root)
        if row["state"] not in ("queued", "running"):
            break
        time.sleep(1)
    # Do not leave an unadmitted proof queued to start unexpectedly later.
    with store.write():
        store.db.execute("UPDATE task SET state='cancelled' WHERE id=? AND state='queued'", (task,))
    raise ValueError(f"proof incomplete, inspect status {task} before any further submission")
