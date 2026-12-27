"""Exercise real dispatcher maintenance and worker operations in one throwaway home."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dispatcher"
from . import sync
from .engine import Engine
from .store import Store


def fixture(home):
    (home / "library/demo").mkdir(parents=True)
    (home / "library/demo/SKILL.md").write_text("# Example\n")
    (home / "library/servers.json").write_text(json.dumps({"servers": {"example": {"command": "example"}}}))
    views = {}
    for name in ("sample-a", "sample-b"):
        (home / name / "skills").mkdir(parents=True)
        views[name] = {
            "skills": {"directory": name + "/skills", "entries": {"demo": "library/demo"}},
            "mcp": {"registry": name + "/config.json", "table": "servers",
                    "source": "library/servers.json", "names": ["example"]}}
    return views


class LocalWorker:
    """Substitute a local subprocess for transport. No server, meter, session or agent required."""

    def __init__(self, home, views):
        self.home = home
        self.config = {"jobs": {}}
        self.nodes = {"node-a": dict(worker_name=platform.node(), os=platform.system(), ttl=60, sync=views)}

    def request(self, name, op, args):
        worker = Path(__file__).with_name("worker.py")
        result = subprocess.run([sys.executable, "-I", worker, op, json.dumps(args)],
                                env=dict(os.environ, HOME=str(self.home)), timeout=10,
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def probe(self):
        node = self.nodes["node-a"]
        args = dict(worker=node["worker_name"], sync=node["sync"])
        return {"node-a": dict(at=time.time(), worker=args["worker"], os=node["os"],
                               sync=self.request("node-a", "sync-inspect", args))}


def rehearse():
    with tempfile.TemporaryDirectory() as temporary:
        home = Path(temporary).resolve()
        views = fixture(home)
        routes = LocalWorker(home, views)
        store = Store(home / "proof.sqlite")
        try:
            engine = Engine(store, routes, home)
            before = routes.probe()["node-a"]["sync"]
            if not all(report["missing"] == ["mcp", "skill/demo"] for report in before.values()):
                raise RuntimeError("drift injection failed")
            engine.cycle()
            after = routes.probe()["node-a"]["sync"]
            if not all(sync.ready(after[h], views[h], time.time(), 60) for h in views):
                raise RuntimeError("failed to restore registrations")
            for name in views:
                for path in ("skills/demo", "config.json"):
                    if not (home / name / path).is_symlink():
                        raise RuntimeError("registration link missing")
            # A subsequent conflicting entry must survive another automatic cycle.
            extra = home / "sample-b/skills/extra"
            extra.write_text("preserve")
            engine.cycle()
            review = routes.probe()["node-a"]["sync"]["sample-b"]["issues"]
            history = sync.history(store)
            if (not review or extra.read_text() != "preserve" or len(history) != 1
                    or history[0]["state"] != "succeeded" or store.active()):
                raise RuntimeError("unsafe or repeated repair")
            return dict(injected=before, verified=after, repairs=history, review=review,
                        preserved=True, repaired_links=4)
        finally:
            store.db.close()


if __name__ == "__main__":
    print(json.dumps(rehearse(), indent=2))
