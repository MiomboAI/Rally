"""Exercise the real desk store, placement, transfer and observer on two disposable workers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import uuid

from .engine import Engine, ERRORS
from .routes import Routes
from .scope import atomic
from .store import Store


class CounterRoutes(Routes):
    """The fixture accepts no harness or caller-selected command."""

    def __init__(self, config, executor):
        super().__init__(config)
        self.executor = executor
        self.jobs = {}

    def request(self, name, op, args=None, **kwargs):
        if op in ("status", "snapshot", "export", "restore", "kill"):
            op = "proof-" + op
            args = dict(args, task=self.task)
        return super().request(name, op, args, **kwargs)

    def launch(self, job, attempt, restored):
        args = dict(run=attempt["run"], task=attempt["task"], restored=restored)
        self.jobs[attempt["run"]] = self.executor.submit(
            self.request, attempt["machine"], "proof-start", args, timeout=110)

    def wait(self, attempt, *, ended=False):
        deadline = time.monotonic() + 40
        run = attempt["run"]
        while time.monotonic() < deadline:
            if self.jobs[run].done():
                self.jobs[run].result()
            try:
                status = self.request(attempt["machine"], "status", {"run": run})
            except ERRORS:
                time.sleep(0.5)
                continue
            if bool(status.get("ended")) == ended:
                return status
            if not ended:
                raise ValueError("first worker exited before injection")
            time.sleep(0.5)
        raise ValueError("missing proof evidence for " + run)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rehearse(config, root, first, second):
    require(first != second, "pick two distinct workers")
    targets = {first: "fixture", second: "fixture"}
    for name in targets:
        require(config["nodes"][name]["os"] == "Linux", "proof requires Linux")
    directory = root / "proof" / uuid.uuid4().hex
    directory.mkdir(mode=0o700, parents=True)
    evidence = directory / "evidence.json"
    events = []

    def log(event, **fields):
        events.append(dict(event=event, utc=datetime.now(timezone.utc).isoformat(), **fields))
        atomic(evidence, events)

    store = Store(directory / "proof.sqlite")
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            routes = CounterRoutes(config, workers)
            engine = Engine(store, routes, directory)
            task = store.submit(dict(project="sample", kind="counter", replayable=True, heavy=False,
                                     targets=targets, files=["progress"], mib=128))
            routes.task = task
            readings = routes.probe(local=True)
            log("sample", task=task, readings=readings)
            require(all(readings[k].get("worker") for k in targets), "missing worker identity")
            require(len({readings[k]["worker"] for k in targets} | {config["desk_name"]}) == 3,
                    "proof needs two workers distinct from the desk")
            a = store.reserve(task, {first: routes.nodes[first]}, readings)
            require(a, "first worker ineligible: " + str(store.get(task)["why"]))
            engine.start(a)
            current = routes.wait(a)
            require(current["counter"] == "41" and current["worker"] == readings[first]["worker"],
                    "first counter mismatch")
            log("running", attempt=a, status=current)
            engine.pull(store.get(task), a)
            oid = store.get(task)["checkpoint"]
            require(oid, "no verified checkpoint")
            log("verified-pull", oid=oid)
            log("kill", **routes.request(first, "kill", {"run": a["run"]}))
            dead = routes.wait(a, ended=True)
            log("exit", status=dead)
            require(dead["failure"] == "lost", "worker loss not established")
            engine.observe(a)
            retry = store.get(task)
            require(retry["state"] == "queued", "retry not queued")
            log("backoff", due=retry["due"])
            time.sleep(max(0, retry["due"] - time.time()))
            b = store.reserve(task, routes.nodes, routes.probe(local=True))
            require(b and b["machine"] == second and b["generation"] == 2,
                    "alternate worker ineligible: " + str(store.get(task)["why"]))
            engine.start(b)
            late = store.finish(a, result="late")
            require(not late, "late result accepted")
            log("rejected-late", generation=a["generation"], accepted=late)
            resumed = routes.wait(b, ended=True)
            require(resumed["worker"] == readings[second]["worker"] and resumed["counter"] == "42",
                    "wrong recovery output")
            log("resumed", attempt=b, input_oid=oid, status=resumed)
            engine.observe(b)
            result = store.get(task)
            accepted = [row for row in store.history(task) if row["finished"] and not row["failure"]]
            require(result["state"] == "succeeded" and result["result"]["run"] == b["run"]
                    and len(accepted) == 1 and not store.finish(b, result="duplicate"),
                    "expected one accepted result")
            log("passed", accepted=len(accepted), result=result["result"], output=42)
            return dict(evidence=str(evidence), task=task, accepted=1, late_accepted=False)
    except Exception as exc:
        log("failed", reason=type(exc).__name__)
        raise
    finally:
        store.db.close()
