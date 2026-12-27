"""Crash the synthetic desk between a durable send and its acknowledgement."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import sys
import time
import uuid

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dispatcher"

from . import supervision
from .engine import Engine
from .scope import atomic
from .store import Store


JOB = dict(project="sample", kind="counter", heavy=False, replayable=False,
           mib=128, targets={"node-a": "fixture"})


class Loopback:
    """Only the worker is simulated. Record every send outside the SQLite transaction."""

    nodes = {"node-a": dict(role="worker", os="Linux", light_only=False, slots=1, ttl=30,
                            reserve_mib=64, max_mib=512, max_load=4, pool="pool-a")}
    config = {"nodes": nodes}

    def __init__(self, directory):
        self.sent = directory / "launches"

    def probe(self):
        now = time.time()
        return {"node-a": dict(os="Linux", sessions=[], load=0, available_mib=1024, at=now,
                               pool=dict(id="pool-a", verified=True, free=1, at=now))}

    def launch(self, job, attempt, restored):
        if job != JOB or restored:
            raise ValueError("unexpected fixture request")
        with self.sent.open("a") as out:
            out.write(attempt["run"] + "\n")
            out.flush()
            os.fsync(out.fileno())
        atomic(self.sent.parent / "sent.json", attempt)
        time.sleep(20)  # Parent crashes the child while the claim is pending.
        raise TimeoutError("crash injection missed")

    def request(self, name, op, args):
        if name != "node-a" or op != "status" or self.sent.read_text().splitlines() != [args["run"]]:
            raise ValueError("unexpected worker request")
        return dict(run=args["run"], code=0, ended=time.time(), limits={"memory.max": 128 * 1024**2})


def _child(directory):
    if directory.parent.name != "restart-proof" or uuid.UUID(directory.name).hex != directory.name:
        raise ValueError("expected isolated proof directory")
    with supervision.owner(directory) as service:
        store = Store(directory / "proof.sqlite")
        try:
            engine = Engine(store, Loopback(directory), directory)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                atomic(directory / "latest.json", engine.cycle())
                if service.sleep(0.1):
                    return
        finally:
            store.db.close()


def _wait(check):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise ValueError("restart proof timed out, check its service.log")


def rehearse(root):
    directory = root / "restart-proof" / uuid.uuid4().hex
    directory.mkdir(mode=0o700, parents=True)
    store = Store(directory / "proof.sqlite")
    children = []

    def launch():
        child = supervision.spawn(directory, [sys.executable, "-I", str(Path(__file__).resolve()),
                                              str(directory.resolve())])
        children.append(child)
        return child

    def control(action):
        return supervision.manage(directory, action, launch)

    try:
        task = store.submit(JOB)
        first = control("start")
        _wait((directory / "sent.json").is_file)
        attempt = json.loads((directory / "sent.json").read_text())
        # Popen holds the unreaped direct child. No PID from disk is ever signalled.
        children[0].kill()
        if children[0].wait(timeout=5) != -signal.SIGKILL or supervision.status(directory)["running"]:
            raise ValueError("dispatcher did not crash")
        before = store.rows("SELECT state FROM effect WHERE task=? AND key='launch/1'", task)
        if before != [{"state": "pending"}] or not store.current(attempt):
            raise ValueError("launch was not in flight at crash")

        second = control("watchdog")
        if control("watchdog")["pid"] != second["pid"] or len(children) != 2:
            raise ValueError("watchdog duplicated owner")
        _wait(lambda: store.get(task)["state"] == "succeeded")
        control("stop")
        if children[1].wait(timeout=5) != 0 or control("watchdog")["running"]:
            raise ValueError("watchdog ignored stop")
        launches = (directory / "launches").read_text().splitlines()
        after = store.rows("SELECT state FROM effect WHERE task=? AND key='launch/1'", task)
        history = store.history(task)
        if (launches != [attempt["run"]] or after != [{"state": "done"}] or len(history) != 1
                or history[0]["failure"] or not history[0]["finished"]
                or store.get(task)["result"]["run"] != attempt["run"]
                or store.finish(attempt, result="duplicate")):
            raise ValueError("expected one launch and one accepted result")
        evidence = dict(task=task, run=attempt["run"], killed_pid=first["pid"], revived_pid=second["pid"],
                        pending_at_crash=True, acknowledged=True, launches=len(launches), accepted=1,
                        duplicate_accepted=False, stopped=True, at=time.time())
        path = directory / "evidence.json"
        atomic(path, evidence)
        return dict(evidence, evidence=str(path))
    finally:
        store.db.close()
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


if __name__ == "__main__":
    _child(Path(sys.argv[1]))
