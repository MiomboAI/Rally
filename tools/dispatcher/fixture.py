"""A fixed, disposable counter for the worker-loss drill. No agent, shell or tmux."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dispatcher"
from . import checkpoint, scope


def counter(directory, resumed):
    if resumed:
        initial = (directory / "input" / "progress").read_bytes()
        if initial != b"41":
            raise ValueError("expected the verified counter")
        (directory / "progress").write_text(str(int(initial) + 1))
        return
    (directory / "progress").write_bytes(b"41")
    time.sleep(90)
    raise TimeoutError("proof was not interrupted")


def operation(op, args):
    run = args["run"]
    unit = scope.unit(run)
    task = args["task"]
    checkpoint.ref(task, "0" * 40)
    root = scope.STATE / "proof" / task
    directory = root / run
    vault = root / "vault.git"
    files = ["progress"]
    if op == "proof-restore":
        bundle = (base64.b64decode(args["counter_bundle"], validate=True) if "counter_bundle" in args
                  else sys.stdin.buffer.read(8193))
        if len(bundle) > 8192:
            raise ValueError("unexpected proof size")
        target = root / ("input-" + run)
        checkpoint.restore(vault, target, task, args["oid"], files, bundle)
        return {"restored": args["oid"]}
    if op == "proof-start":
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not vault.exists():
            vault.mkdir(mode=0o700)
            checkpoint.git(vault, "init", "--bare", "-q")
        command = [sys.executable, "-I", str(Path(__file__).resolve()), str(directory),
                   "resume" if args["restored"] else "first"]
        return {"code": scope.supervise(run, 128, command, root, proof=True)}
    record = json.loads((directory / "status.json").read_text())
    if (record.get("proof") is not True or record["unit"] != unit or record["run"] != run
            or Path(record["cgroup"]).name != unit):
        raise ValueError("not the disposable proof scope")
    if op == "proof-status":
        return dict(record, counter=(directory / "progress").read_text(), worker=os.uname().nodename)
    if op == "proof-kill":
        # The only target is the fresh, still-running first counter in its own user scope.
        if (record.get("ended") or not 0 <= time.time() - record["started"] < 90
                or (directory / "progress").read_bytes() != b"41"):
            raise ValueError("not an active first counter")
        actual = subprocess.check_output(["systemctl", "--user", "show", unit, "-p", "ControlGroup",
                                          "--value"], text=True, timeout=5).strip()
        if "/sys/fs/cgroup" + actual != record["cgroup"]:
            raise ValueError("scope identity changed")
        subprocess.run(["systemctl", "--user", "kill", "--signal=KILL", unit], check=True, timeout=5)
        return {"unit": unit, "signal": "KILL"}
    if op == "proof-snapshot":
        return {"oid": checkpoint.snapshot(vault, directory, task, files)}
    if op == "proof-export":
        return checkpoint.export(vault, task, args["oid"])
    raise ValueError("unknown drill step")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    resumed = sys.argv[2] == "resume"
    if resumed:
        (folder.parent / ("input-" + folder.name)).rename(folder / "input")
    counter(folder, resumed)
