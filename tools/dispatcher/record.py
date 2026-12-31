"""Project a committed attempt into the private sidecar recorder's launch protocol."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import shlex

if __package__.startswith("tools."):
    from ..rally_adapters import dispatch_command
else:
    from rally_adapters import dispatch_command


def command(node, job, attempt, restored):
    workspace = job["targets"][attempt["machine"]]
    argv = ["--project", job["project"], "--harness", job["harness"],
            "--run-id", attempt["run"], "--memory-mib", str(attempt["mib"]),
            "--worktree", Path(workspace).name]
    brief = job["purpose"]
    if job.get("agents", 1) > 1:
        brief += f" You are reviewer {job['member']} of {job['agents']}. Use the corresponding assignment."
    if job.get("input_digest"):
        brief += " Read the verified input directory in RALLY_INPUT_DIR (legacy FH_INPUT_DIR)."
    if job.get("capture_changes"):
        from . import coding
        brief += coding.brief(attempt["run"])
    if job.get("scope") == "read-only":
        brief += (" Project and inputs are read-only. Write your review (up to 16 KiB) to "
                  "the return directory in RALLY_RETURN_DIR (legacy FH_RETURN_DIR): "
                  "review.md there, then its SHA-256 hex digest to READY there.")
    if job.get("order_id"):
        argv += ["--scope", job["scope"]]
        if "\n" in brief or "\r" in brief:
            argv.append("--encoded-brief")
            brief = base64.b64encode(brief.encode()).decode()
    if restored:
        argv.append("--restored")
        brief += " Continue from the verified input directory in RALLY_CHECKPOINT_DIR (legacy FH_CHECKPOINT_DIR)."
    if job.get("proof"):
        brief = ("In this checkout write only the decimal sum of 19 and 23 to the new file "
                 f".fh-answer-{attempt['run']}. Do not perform other changes.")
    return [node["launcher"], *argv, "--tmux", attempt["session"], "--",
            *dispatch_command(job, bool(job.get("resume_id"))), "--", brief]


def sidecar(config, job, attempt, argv):
    machine = attempt["machine"]
    authority = job["authorization"] if attempt["generation"] == 1 or job.get("order_id") else job["retry_authorization"]
    # The recorder's sidecar requires model, pool and effort; without them
    # it silently skips the sidecar. Pass the attested values, omit absent
    # ones rather than recording empty strings. No --checkpoint: the
    # recorder defaults it to a truthful launch statement, and a guessed
    # workspace path would falsify where the checkpoint lives.
    optional = []
    for flag, value in (("--model", job.get("model")), ("--pool", attempt.get("pool")),
                        ("--effort", job.get("effort"))):
        if isinstance(value, str) and value.strip():
            optional += [flag, value]
    purpose = " ".join(job["purpose"].split())
    if purpose.startswith("-"):
        purpose = "Task " + purpose
    return [*config["lane_record"], "launch", "--machine", machine, "--session", attempt["session"],
            "--owner", job["owner"], "--purpose", purpose, "--workspace", job["targets"][machine],
            "--branch", job["branch"], "--authorization", authority, "--harness", job["harness"],
            *optional,
            "--sidecar", "--", *config["nodes"][machine]["launch_helper"], shlex.join(argv)]


def guard(config, store, args, routes):
    """Consume an exact one-use store projection at the private recorder entry point."""
    from .permit import digest
    from .layout import project_mounts
    if not args or args[0] != "launch":
        raise ValueError("expected dispatcher launch")
    expected = digest([*config["lane_record"], *args])
    with store.write():
        rows = store.rows("""SELECT a.run,a.machine,h.request FROM projection p JOIN attempt a ON a.run=p.run
            JOIN handoff h ON h.run=p.run
            JOIN task t ON t.id=a.task AND t.generation=a.generation
            JOIN effect e ON e.task=a.task AND e.generation=a.generation
            WHERE p.digest=? AND t.state='running' AND a.finished IS NULL
            AND e.key='launch/' || a.generation AND e.state='pending'
            AND p.created BETWEEN ? AND ?""", expected, store.clock() - 90, store.clock())
        if len(rows) != 1:
            raise ValueError("missing current dispatcher projection")
        request = json.loads(rows[0]["request"])
        mounts = config["nodes"][rows[0]["machine"]].get("filesystem", {}).get("mounts", {})
        if request.get("mounts", {}) != project_mounts(mounts, Path(request["workspace"]).parts[-3]):
            raise ValueError("volume policy changed after verification")
        run = rows[0]["run"]
        inserted = store.db.execute("INSERT OR IGNORE INTO forwarded VALUES(?,?)", (run, store.clock()))
        if not inserted.rowcount:
            raise ValueError("dispatcher projection already consumed")
    # Only a recorder that consumes this exact projection may prepare the worker.
    if routes.request(rows[0]["machine"], "prepare", request).get("prepared") != run:
        raise ValueError("worker refused admission")
    return run
