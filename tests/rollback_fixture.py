"""Check the pre-upgrade database contract without running an old producer."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from tests.conformance_fixture import local_reply
from tools.dispatcher import supervision
from tools.dispatcher.store import Store


# Frozen schema of the preceding release. Do not derive it from the implementation under test.
PREVIOUS = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS task(
 id TEXT PRIMARY KEY, job TEXT NOT NULL, state TEXT NOT NULL, generation INTEGER DEFAULT 0,
 due REAL NOT NULL, why TEXT DEFAULT '{}', checkpoint TEXT, result TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS attempt(
 task TEXT REFERENCES task(id), generation INTEGER, machine TEXT, pool TEXT, session TEXT,
 run TEXT UNIQUE, mib INTEGER, started REAL, finished REAL, failure TEXT, evidence TEXT, sample TEXT,
 PRIMARY KEY(task,generation));
CREATE UNIQUE INDEX IF NOT EXISTS one_result ON attempt(task)
 WHERE finished IS NOT NULL AND failure IS NULL;
CREATE TABLE IF NOT EXISTS effect(
 task TEXT REFERENCES task(id), key TEXT, generation INTEGER, state TEXT, receipt TEXT,
 PRIMARY KEY(task,key));
"""
TASK = "a" * 32
RUN = "b" * 32
CHECKPOINT = "c" * 40


def seed(path):
    job = dict(project="sample", targets={"node-a": "fixture"}, kind="counter",
               replayable=True, files=["progress"], heavy=False, mib=128)
    now = time.time()
    with closing(sqlite3.connect(path)) as db:
        db.executescript(PREVIOUS)
        db.execute("""INSERT INTO task(id, job, state, generation, due, checkpoint, created)
                      VALUES(?, ?, 'running', 1, ?, ?, ?)""", (TASK, json.dumps(job), now, CHECKPOINT, now))
        db.execute("""INSERT INTO attempt(task, generation, machine, pool, session, run, mib, started)
                      VALUES(?, 1, 'node-a', 'pool-a', ?, ?, 128, ?)""", (TASK, "sample-" + TASK[:12] + "-g1", RUN, now))
        db.execute("INSERT INTO effect VALUES(?, 'launch/1', 1, 'pending', NULL)", (TASK,))
        db.commit()


def previous_reader(path):
    """Read through the older schema after the dispatcher has stopped."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("""SELECT task.state, attempt.run, effect.state, task.checkpoint FROM task
            JOIN attempt ON task.id=attempt.task JOIN effect ON effect.task=task.id""").fetchall()


def one_start(home, root, reply):
    """Run the actual background loop on the isolated home and drain it at a cycle boundary."""
    desk = root.parent
    node = dict(worker="/example/worker.py", helper=local_reply(reply), os="Linux", role="probe")
    config = dict(desk_root=str(desk), desk_name=os.uname().nodename, state=str(root),
                  nodes={"node-a": node}, jobs={}, interval=1)
    private = desk / "dispatcher.json"
    private.write_text(json.dumps(config))
    entry = Path(__file__).resolve().parents[1] / "tools/dispatch.py"
    children = []

    def launch():
        child = subprocess.Popen([sys.executable, "-I", "-S", entry, "--config", private, "serve"],
                                 env=dict(os.environ, HOME=str(home)), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        children.append(child)
        return child

    try:
        supervision.manage(root, "start", launch)
        deadline = time.monotonic() + 10
        while "last_cycle" not in supervision.status(root):
            if children[0].poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("disposable service failed to complete a cycle")
            time.sleep(0.02)
    finally:
        supervision.manage(root, "stop", launch)
        for child in children:
            child.wait(timeout=10)
    if children[0].returncode != 0 or supervision.status(root)["running"]:
        raise RuntimeError("disposable service failed to drain")
    if supervision.manage(root, "watchdog", None)["enabled"]:
        raise RuntimeError("watchdog ignored rollback pause")


def rehearse(home):
    root = home / "workspace/rally/.dispatcher"
    root.mkdir(parents=True)
    path = root / "dispatcher.sqlite"
    seed(path)
    pending = [("running", RUN, "pending", CHECKPOINT)]
    if previous_reader(path) != pending:
        raise ValueError("missing initial pending launch")
    one_start(home, root, dict(run=RUN, unknown="incomplete"))
    # Take a consistent snapshot at the pause. Inspect it with the previous column set.
    snapshot = root / "rollback.sqlite"
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(snapshot)) as target:
        source.backup(target)
    if previous_reader(snapshot) != pending or RUN not in json.loads((root / "latest.json").read_text())["errors"]:
        raise ValueError("ambiguous request was replayed or lost")
    one_start(home, root, dict(run=RUN, ended=time.time(), code=0, limits={"memory.max": 128 * 1024**2}))
    if previous_reader(path) != [("succeeded", RUN, "done", CHECKPOINT)] or previous_reader(snapshot) != pending:
        raise ValueError("compatibility read failed after reconciliation")
    store = Store(path)
    with closing(store.db):
        attempt, = store.history(TASK)
        if (store.get(TASK)["result"]["run"] != RUN or store.finish(attempt, result="duplicate")
                or store.active() or store.rows("SELECT * FROM projection")):
            raise ValueError("expected one accepted result with no new dispatch")
    return dict(starts=2, previous_reader=True, snapshot_preserved=True, pending_at_pause=True,
                attempts=1, accepted=1, duplicate_accepted=False, new_projections=0)
