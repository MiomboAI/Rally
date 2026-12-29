"""An opt-in, time-limited inbox for an already verified coding session.

The lane waits voluntarily. The receiver sends inert text to one private file.
No shell, keyboard events, process controls or new session are involved.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
import uuid

from . import change_set, mailbox, scope

FIRST = "initial"


def waiting_path(folder, revision):
    if revision != FIRST:
        scope.unit(revision)
        folder = folder / revision
    if folder.resolve() != folder:
        raise ValueError("redirected revision directory")
    return folder


def signal(folder, head, expires):
    """Publish a heartbeat atomically, without following a lane-provided file."""
    row = dict(head=head, expires=expires, observed=time.time())
    temp = folder / (".waiting-" + uuid.uuid4().hex)
    with temp.open("x") as stream:
        json.dump(row, stream, allow_nan=False)
    temp.replace(folder / "waiting.json")


def wait(run, after, timeout):
    """Called by the agent from the private Git environment after publishing."""
    from .coding import _answer_folder
    scope.unit(run)
    if not 15 <= timeout <= 900:
        raise ValueError("wait between 15 and 900 seconds")
    root = Path(os.environ.get("GIT_DIR", ""))
    if (root.name != "git" or root.parent.parent.parent != scope.STATE / "worktree-git"
            or root.resolve(strict=True) != root):
        raise ValueError("a private coding checkout is required")
    base = root / ("rally-" + run)
    folder = waiting_path(base, after)
    head = json.loads(change_set._file(folder, "ready.json", 16384))["head"]
    if not change_set.OID.fullmatch(head):
        raise ValueError("publish a completed revision first")
    expires = time.time() + timeout
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            signal(folder, head, expires)
            try:
                fd = _answer_folder(run)
                try:
                    value = mailbox.read(fd, "next-" + after + ".json", mailbox.MAX_REQUEST)
                finally:
                    os.close(fd)
            except FileNotFoundError:
                time.sleep(2)
                continue
            scope.unit(value["revision"])
            if value["head"] != head or not change_set.text(value["feedback"], 16384):
                raise ValueError("unexpected revision request")
            child = waiting_path(base, value["revision"])
            child.mkdir(exist_ok=True, mode=0o700)
            return dict(revision=value["revision"], feedback=value["feedback"], directory=str(child))
        return dict(waiting=False)
    finally:
        signal(folder, head, 0)


def frozen(store, run, revision=FIRST):
    if revision == FIRST:
        rows = store.rows("SELECT value FROM coding_result WHERE run=?", run)
    else:
        rows = store.rows("SELECT value FROM coding_revision WHERE run=? AND revision=?", run, revision)
        if not rows:
            raise ValueError("unknown revision")
    return json.loads(rows[0]["value"]) if rows and rows[0]["value"] else None


def latest(store, run):
    rows = store.rows("SELECT revision FROM coding_revision WHERE run=? ORDER BY rowid DESC LIMIT 1", run)
    return rows[0]["revision"] if rows else FIRST


def waiting(job, attempt, snapshot):
    try:
        folder = change_set.exchange_path(job, attempt)
        row = json.loads(change_set._file(folder, "waiting.json", 1024))
        now = time.time()
        return (row["head"] == snapshot["head"] and 0 <= now - row["observed"] < 10
                and 5 <= row["expires"] - now <= 901)
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        return False


def accept(store, job, attempt, body, node):
    """Durably accept only the next revision of this exact committed snapshot."""
    run, revision, parent = attempt["run"], body["revision"], body["after"]
    prior = store.rows("SELECT parent,request FROM coding_revision WHERE run=? AND revision=?", run, revision)
    if prior:
        if prior[0]["parent"] != parent or json.loads(prior[0]["request"]) != body:
            raise ValueError("revision cannot be changed")
        return True
    if not store.current(attempt) or latest(store, run) != parent:
        return False
    value = frozen(store, run, parent)
    if not value or value.get("digest") != body["digest"]:
        return False
    snapshot = value["changes"]
    if not waiting(job, dict(attempt, revision=parent), snapshot):
        return False
    git = change_set.Inspector.for_attempt(job, attempt, node)
    git.verify_continuation(snapshot["head"], snapshot["dirty"])
    store.db.execute("INSERT INTO coding_revision(run,revision,parent,request) VALUES(?,?,?,?)",
                     (run, revision, parent, json.dumps(body)))
    return True


def deliver(store, run, revision):
    """Only run after the worker transaction commits. A restart can replay this write."""
    from .coding import _answer_folder
    row = store.rows("SELECT parent,request FROM coding_revision WHERE run=? AND revision=?", run, revision)[0]
    body = json.loads(row["request"])
    head = frozen(store, run, row["parent"])["changes"]["head"]
    name = "next-" + row["parent"] + ".json"
    data = dict(revision=revision, feedback=body["feedback"], head=head)
    fd = _answer_folder(run, create=True)
    try:
        try:
            mailbox.publish(fd, name, data, mailbox.MAX_REQUEST)
        except FileExistsError:
            if mailbox.read(fd, name, mailbox.MAX_REQUEST) != data:
                raise ValueError("inconsistent revision receipt") from None
    finally:
        os.close(fd)
