"""Setup commands that also work before this machine has a roster."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

if __package__.startswith("tools."):
    from ..rally_adapters import ADAPTERS
else:
    from rally_adapters import ADAPTERS


def version():
    root = Path(__file__).resolve().parents[2]
    if root.parent.name == "releases" and re.fullmatch("[0-9a-f]{40}", root.name):
        return root.name
    if (root / ".git").exists():
        try:
            return subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"], stderr=subprocess.DEVNULL,
                text=True, timeout=5, env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            ).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return "source (revision unknown)"


def arguments(sub):
    sub.add_parser("version", help="print the installed revision")
    init = sub.add_parser("init", allow_abbrev=False, help="create a private roster for this machine",
                          description="Name each trusted device explicitly by its Tailscale DNS label. "
                          "Use the same --peer and --worker names on every machine. "
                          "Existing files are never replaced.",
                          epilog="Example: rally init --peer laptop-a --worker node-a --dry-run")
    init.add_argument("--peer", action="append", default=[], metavar="NAME",
                      help="initiator-only device, including this machine if applicable (repeatable)")
    init.add_argument("--worker", action="append", default=[], metavar="NAME",
                      help="device that can both send and run tasks (repeatable)")
    init.add_argument("--dry-run", action="store_true", help="preview names, roles and local paths without writing")
    worker = init.add_argument_group("When this Linux machine is a worker")
    worker.add_argument("--harness", choices=sorted(ADAPTERS), help="installed harness to run here")
    worker.add_argument("--pool", help="pool name in the local provider meter")
    evidence = worker.add_mutually_exclusive_group()
    evidence.add_argument("--meter", type=Path, help="path to the local provider meter JSON")
    evidence.add_argument("--dedicated", action="store_true",
                          help="dedicated Codex account on this worker only, one local task at a time")
    evidence.add_argument("--active-login", action="store_true",
                          help="follow the current Codex login and use this worker's resource limits")
    worker.add_argument("--recover-login", action="store_true",
                        help="let the Linux receiver refresh --active-login readings when no collector is running")
    worker.add_argument("--slots", type=int, help="maximum simultaneous tasks (default CPU count)")
    worker.add_argument("--max-mib", type=int, help="per-task admission ceiling in MiB")
    doc = sub.add_parser("doctor", allow_abbrev=False, help="check local setup without launching work")
    doc.add_argument("--live", action="store_true", help="also query worker reachability and reported readiness")
    doc.add_argument("--project", help="with --live, check the project checkout on each worker")
    doc.add_argument("--repo", help="with --project, select the canonical checkout by name")
    collect = sub.add_parser("collect", allow_abbrev=False, help="refresh local account and quota observations")
    mode = collect.add_mutually_exclusive_group()
    mode.add_argument("--measurement", action="store_true",
                      help="exit successfully for a verified exhausted reading, still reporting ok=false")
    mode.add_argument("--watch", action="store_true", help="repeat every 30 seconds until interrupted")


def run(config_path, *, action, **kwargs):
    if action == "version":
        print(version())
        return 0
    if action == "init":
        from . import onboarding
        result = onboarding.initialize(config_path, **kwargs)
    else:
        from . import doctor
        result = doctor.inspect(config_path, **kwargs)
    print(json.dumps(result, indent=2))
    return int(not result["ok"])
