"""One graceful request to a verified, detached, cancelled Pi review."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import time

from . import desktop, mailbox, mesh, permit, repair, routes, scope, sync_local, terminal

# Keep the state predicate here. Interactive terminal access remains running-only.
PENDING = """FROM task t JOIN attempt a ON a.task=t.id AND a.generation=t.generation
             WHERE t.state='cancelled' AND a.finished IS NULL"""
ERRORS = (*mesh.ERRORS, AttributeError, IndexError, StopIteration)


def _ledger(home, write=False):
    path = home / ".local/state/rally/peer.sqlite"
    stamp = repair.private_file(path)
    db = sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                         uri=True, isolation_level=None, timeout=3)
    db.row_factory = sqlite3.Row
    return db, stamp


def _record(db, name, task):
    rows = db.execute("""SELECT a.*,t.job,t.why """ + PENDING + """ AND t.id=? AND a.machine=?
        AND EXISTS (SELECT 1 FROM forwarded WHERE run=a.run)
        AND NOT EXISTS (SELECT 1 FROM saved_session WHERE run=a.run)
        AND NOT EXISTS (SELECT 1 FROM draining WHERE run=a.run)""", (task, name)).fetchall()
    if len(rows) != 1 or not mailbox.KEY.fullmatch(task) or rows[0]["generation"] < 1:
        raise ValueError("no cancelled attempt")
    row = dict(rows[0])
    _, job, verification = terminal.check_record(row, task, row["generation"], "Linux")
    if (job.get("scope") != "read-only" or job.get("harness") != "pi" or job.get("resume_id")
            or job.get("persistent")
            or verification.get("resumable") is not False
            or verification.get("limits") != scope.limits(row["mib"])):
        raise ValueError("not a read-only Pi review")
    routes.dispatch_command(job)  # Validate the adapter options, never run the command.
    receipt = json.loads((permit.directory(row["run"]) / "entered.json").read_bytes())
    expected = routes.admission_evidence(job, desktop.reservation(row))
    if (receipt.get("run") != row["run"] or receipt.get("confined") is not True
            or receipt.get("verification") != expected or any(verification[k] != v for k, v in expected.items())):
        raise ValueError("admission mismatch")
    return row, expected["settings"]


def _start(pid):
    folder = terminal.PROC / pid
    if not pid.isdecimal() or int(pid) <= 1 or folder.stat().st_uid != os.getuid():
        raise ValueError("unexpected process owner")
    # stat field 22, after the parenthesized name which can contain spaces or ')'.
    return int((folder / "stat").read_text().rsplit(")", 1)[1].split()[19])


def _process(row):
    _, identity, watcher = terminal.checked_pane(row["session"], row["run"], row["mib"], detached=True)
    inner, = terminal.children(watcher)
    pid, = terminal.children(inner)
    group = scope.group(pid)
    folder = terminal.PROC / pid
    status = json.loads((scope.STATE / row["run"] / "status.json").read_bytes())
    if (scope.group(inner) != group or group.name not in scope.unit_names(row["run"])
            or str(group) != status["cgroup"] or status.get("ended") or status.get("failure")
            or set((group / "cgroup.procs").read_text().split()) != {inner, pid}
            or any(p.is_dir() for p in group.iterdir()) or terminal.children(pid)
            or (folder / "comm").read_text().strip() != "pi"):
        raise ValueError("unexpected workload")
    caught, = (int(line.split()[1], 16) for line in (folder / "status").read_text().splitlines()
               if line.startswith("SigCgt:"))
    if not caught & (1 << (signal.SIGTERM - 1)):
        raise ValueError("no graceful exit handler")
    return dict(identity=identity, watcher=_start(watcher), inner=_start(inner),
                pid=int(pid), start=_start(pid), group=str(group))


def _journal(home, run, *, create=False):
    parent = home / ".local/state/rally/review-exits"
    if create:
        parent.mkdir(mode=0o700, exist_ok=True)
    if os.path.lexists(parent):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid()):
            raise ValueError("unsafe repair journal")
    return parent / (run + ".json")


def _inspect(home, db, stamp, name, task):
    row, settings = _record(db, name, task)
    if os.path.lexists(_journal(home, row["run"])):
        raise FileExistsError("exit already requested")
    process = _process(row)
    change = dict(task=task, session=row["session"], generation=row["generation"],
                  model=settings["model"], action="request-exit")
    return dict(change=change, run=row["run"], process=process, ledger=stamp,
                record=sync_local.fingerprint(row))


def preview(home, name, node, keys, secure_directories):
    if not callable(getattr(os, "pidfd_open", None)) or not callable(getattr(signal, "pidfd_send_signal", None)):
        raise ValueError("review repair requires Linux process descriptors")
    db, stamp = _ledger(home)
    actions, skipped = [], []
    with closing(db):
        if not keys:
            keys = [row[0] for row in db.execute("SELECT t.id " + PENDING + " ORDER BY t.id LIMIT ?",
                                                 (repair.MAX_SELECTION + 1,))]
            if len(keys) > repair.MAX_SELECTION:
                raise ValueError("select up to 256 reviews using --task")
        for task in keys:
            try:
                actions.append(_inspect(home, db, stamp, name, task))
            except FileExistsError:
                skipped.append(dict(id=task, reason="exit already requested or uncertain, check status"))
            except ERRORS:
                skipped.append(dict(id=task, reason="could not verify a detached cancelled read-only Pi review"))
    return actions, skipped


def _claim(home, run, task, action):
    # Claim durably before signalling. A crash or ambiguous send must never
    # cause a second signal. Only the worker may retire the attempt.
    path = _journal(home, run, create=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w") as stream:
        permit.publish(stream, dict(task=task, run=run, at=time.time(), proof=sync_local.fingerprint(action)))
    for folder in (path.parent, path.parent.parent):
        fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def perform(home, name, node, action):
    task = action["change"]["task"]
    db, stamp = _ledger(home, write=True)
    with closing(db):
        # Serialize only this final validation and request against retirement.
        # Never change task state, results, reservations or the supervisor.
        db.execute("BEGIN IMMEDIATE")
        fd = os.pidfd_open(action["process"]["pid"], 0)
        try:
            if _inspect(home, db, stamp, name, task) != action:
                raise ValueError("review changed")
            _claim(home, action["run"], task, action)
            row, _ = _record(db, name, task)
            if _process(row) != action["process"]:
                raise ValueError("workload changed")
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        finally:
            os.close(fd)
    return "exit requested, awaiting worker confirmation"
