"""Synthetic two-node deployment with an inert local transport and file-backed meter."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time

from tools.dispatcher import sync_local
from tools.rally_adapters import ADAPTERS


def deployment(root):
    now = time.time()
    harness = next(iter(ADAPTERS))
    view = {"skills": {"directory": "sample/skills", "entries": {}},
            "mcp": {"registry": "sample/mcp.json", "table": "servers", "names": []}}
    node = dict(role="worker", os="Linux", ttl=90, slots=2, max_load=4, max_mib=2048,
                reserve_mib=64, light_only=False, deny=[], launch_helper=["/example/guard"],
                worker="/example/worker.py", launcher="/example/rally-run",
                capabilities={harness: ADAPTERS[harness]}, sync={harness: view}, pool="pool-a")
    job = dict(project="sample", kind="compile", owner="operator", branch="sample",
               authorization="fixture", purpose="private purpose", heavy=False, replayable=False,
               harness=harness, model="sample", mib=512,
               targets={"node-a": "/home/operator/projects/sample/worktrees/sample-a"})
    desktop = dict(role="probe", os="Darwin", ttl=90, slots=1, light_only=True,
                   worker="/example/worker.py", sync={}, capabilities={})
    config = dict(desk_name="coordinator", jobs={"sample": job}, lane_record=["/example/lane_record.py"],
                  pool_cache=str(root / "cache"), nodes={"node-a": node, "node-b": desktop})
    config["release_cache"] = str(root / "releases.json")
    (root / "releases.json").write_text(json.dumps(dict(observed_at=now, versions={harness: "2.0.0"})))
    (root / "requests.json").write_text(json.dumps({name: dict(at=now, worker=name, received=0)
                                                   for name in config["nodes"]}))
    pool = dict(id="pool-a", harness=harness, model="sample", verified=True, at=now,
                until=now + 60, free=1)
    discovery = dict(at=now, declaration=sync_local.fingerprint(view), missing=[], issues=[])
    sample = dict(worker="node-a", os="Linux", sessions=[], load=0, available_mib=4096,
                  at=now, pool=pool, projects_root="/home/operator/projects",
                  harness_versions={harness: "2.0.0"}, harness_latest={harness: "2.0.0"}, capabilities={harness: True}, sync={harness: discovery})
    advisory = dict(worker="node-b", os="Darwin", session_policy="protect-all", at=now, sessions=[], load=0,
                    available_mib=1024, capabilities={}, sync={})
    samples = {"node-a": sample, "node-b": advisory}
    for name, node in config["nodes"].items():
        evidence = dict(at=now, declaration=sync_local.fingerprint({}), errors=[])
        samples[name].update(home=dict(evidence, visible=3, strays=[], skill_roots=[]),
                             projects=dict(evidence, repositories=[], worktrees=[], misplaced=[]))
        if name in job["targets"]:
            samples[name]["projects"].update(
                repositories=[dict(path="sample/repo", linked=1)],
                worktrees=[dict(path=job["targets"][name], repository="sample/repo", missing=False,
                                prunable=False, invalid_marker=False, locked=False)])
        node["helper"] = local_reply(samples[name])
    return config, samples


def local_reply(sample):
    """Ignore the requested command. Reply with the single configured JSON object."""
    return [sys.executable, "-I", "-S", "-c", "import sys; print(sys.argv[1])", json.dumps(sample)]


def write_meter(config, *, remaining=50, age=0, **changes):
    job = config["jobs"]["sample"]
    window = dict(status="ok", pct_remaining=remaining, resets_at=time.time() + 120)
    provider = dict(status="ok", auth_verified=True, model_verified=True, windows=[window],
                    harness=job["harness"], model=job["model"], slots=1)
    Path(config["pool_cache"]).write_text(json.dumps(
        dict(observed_at=time.time() - age, pools={"pool-a": provider | changes})))
