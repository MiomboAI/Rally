#!/usr/bin/python3 -I
"""rally-run accepts a single recorded interactive Rally launch in a linked checkout."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
from dispatcher import permit
from dispatcher.layout import Layout
from dispatcher.scope import pane
from rally_adapters import ADAPTERS
from rally_policy import scratch_base, write_set

if sys.platform == "darwin":
    from dispatcher import darwin
    EXIT_REFUSED = 125
else:
    from rally_sandbox import EXIT_REFUSED, preflight


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rally-run", description=__doc__, allow_abbrev=False)
    parser.add_argument("--project", required=True)
    parser.add_argument("--harness", required=True, choices=sorted(ADAPTERS))
    parser.add_argument("--tmux", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--scope", choices=["worktree", "read-only"])
    parser.add_argument("--encoded-brief", action="store_true")
    parser.add_argument("--restored", action="store_true")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else []
    if not command or command[0] != ADAPTERS[args.harness]:
        parser.error("expected the authorized interactive harness")
    if not re.fullmatch(re.escape(args.project) + r"-[0-9a-f]{12}-g[1-9][0-9]*", args.tmux):
        parser.error("expected dispatcher session")
    home, run = Path.home(), args.run_id
    os.umask(0o077)
    try:
        if not args.worktree or args.worktree in (".", "..") or Path(args.worktree).name != args.worktree:
            raise ValueError("invalid worktree name")
        logical = home / "projects" / args.project / "worktrees" / args.worktree
        if args.encoded_brief:
            command[-1] = base64.b64decode(command[-1], validate=True).decode()
        if sys.platform == "darwin":
            return darwin.launch(args, argv, command, logical, TOOLS)
        mounts = permit.consume(run, argv, logical)
        layout = Layout(home, mounts)
        shop = layout.workshop(args.project)
        workdir = layout.worktree(logical)
        base = scratch_base(home, shop, {} if args.scope else os.environ)
        tmpdir = Path(tempfile.mkdtemp(prefix=f"rally-{args.project}-", dir=base))
        mode = []
        if args.scope:
            approval = json.loads((permit.directory(run) / "approved.json").read_text())
            if approval.get("scope") != args.scope:
                raise ValueError("ordered scope mismatch")
            mode = ["--scope", args.scope]
            if args.scope == "read-only":
                output = permit.scope.STATE / "returns" / run
                if output.resolve() != output:
                    raise ValueError("redirected return directory")
                output.mkdir(mode=0o700, parents=True, exist_ok=False)
        placement = write_set(home, args.project, tmpdir, [args.harness], mounts=mounts,
                              access=args.scope, run=run, workspace=workdir)
        preflight(home, placement)
        executable = shutil.which(command[0])
        if not executable or not Path(executable).is_absolute():
            raise ValueError("harness missing or relative")
        binary = Path(executable).resolve(strict=True)
        if binary.is_relative_to(home / "projects") or any(
                binary.is_relative_to(grant.path) for grant in placement.grants):
            raise ValueError("harness installed in a writable location")
        command[0] = str(binary)
        flags = ["--run-id", run, "--project", args.project, "--harness", args.harness,
                 "--tmpdir", str(tmpdir), *mode, "--", *command]
        permit.bind(run, flags)
        supervised = pane(run, args.memory_mib, [sys.executable, "-I", str(TOOLS / "rally_sandbox.py"), *flags])
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"rally-run: refusing to launch run={run}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    env = {"RALLY_PROJECT": args.project, "RALLY_TASK": run, "RALLY_WORKDIR": str(workdir), "TMPDIR": str(tmpdir),
           "FH_PROJECT": args.project, "FH_TASK": run, "FH_WORKDIR": str(workdir),
           "HOME": str(home), "PATH": os.environ["PATH"]}
    if args.restored:
        target = shop / ".rally-recovery" / run
        if not target.is_dir() and (shop / ".fh-recovery" / run).is_dir():
            target = shop / ".fh-recovery" / run
        if not args.run_id or target.resolve() != target or not target.is_dir():
            parser.error("missing verified recovery input")
        env["RALLY_CHECKPOINT_DIR"] = env["FH_CHECKPOINT_DIR"] = str(target)
    else:
        env["RALLY_CHECKPOINT_DIR"] = env["FH_CHECKPOINT_DIR"] = ""
    # If there is no server, tmux forks it from this client. Put the client
    # in a separate scope first so stopping the receiver cannot take that
    # server or its pane observers down. An existing server keeps its scope.
    tmux = ["systemd-run", "--user", "--scope", "--quiet", "--expand-environment=no",
            "--unit=rally-tmux-" + run + ".scope", "--description=Rally terminal server", "--",
            "tmux", "new-session", "-d", "-s", args.tmux, "-c", str(workdir)]
    for name, value in env.items():
        tmux += ["-e", f"{name}={value}"]
    try:
        result = subprocess.run(tmux + supervised, capture_output=True, text=True, timeout=30,
                                cwd=workdir, env=dict(os.environ, PWD=str(workdir), TMPDIR=str(tmpdir),
                                                     TMP=str(tmpdir), TEMP=str(tmpdir)))
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"rally-run: tmux new-session failed: {exc}", file=sys.stderr)
        return 1
    if result.returncode:
        print(f"rally-run: tmux new-session failed: {result.stderr.strip()}", file=sys.stderr)
        return 1
    print(json.dumps({"run": run, "session": args.tmux, "project": args.project,
                      "harnesses": [args.harness], "workdir": str(workdir), "tmpdir": str(tmpdir)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
