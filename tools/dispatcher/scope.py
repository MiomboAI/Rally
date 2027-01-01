"""Transient user scope inside a pane. The dispatch engine owns retries."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid


HERE = Path(__file__).resolve()
MIN_MIB = 64
TEMPLATE = HERE.parents[2] / "templates" / "rally-lane.scope.in"
def _state_dir():
    """Legacy fh-lanes wins while it exists (soak); rally-lanes after
    the documented stop/move/restart migration, or on new installs.
    Legacy-first means creating rally-lanes early cannot split state."""
    base = Path.home() / ".local" / "state"
    if os.path.lexists(base / "fh-lanes"):
        return base / "fh-lanes"
    return base / "rally-lanes"


STATE = _state_dir()
MIB = 1024 * 1024
CGROUPS = Path("/sys/fs/cgroup")
# Keep the observer timestamp well inside the dispatcher's absence grace.
# Sampling continues between durable writes, including while a group drains.
STATUS_HEARTBEAT = 10


def unit(run):
    if not re.fullmatch("[0-9a-f]{32}", run):
        raise ValueError("invalid attempt identity")
    return f"rally-lane-{run}.scope"


def unit_names(run):
    """Produced name first; fh-lane is the pre-rename generation.

    In-flight lanes launched before the rename keep fh-lane units;
    identity checks accept either generation during the soak."""
    return (unit(run), f"fh-lane-{run}.scope")


def validate_mib(mib):
    if type(mib) is not int or not MIN_MIB <= mib <= 1024 * 1024:
        raise ValueError("invalid lane memory limit")


def properties(mib):
    validate_mib(mib)
    lines = TEMPLATE.read_text().format(high=mib * 3 // 4, mib=mib).splitlines()
    if lines[0] != "[Scope]":
        raise ValueError("invalid scope template")
    return dict(line.split("=", 1) for line in lines[1:] if line)


def pane(run, mib, command):
    unit(run)
    properties(mib)
    argv = [sys.executable, "-I", str(HERE), "watch", run, str(mib)]
    if "--" in command and "--scope" in command[:command.index("--")]:
        # The admitted task alone can exceed the tmux message limit. The
        # sandbox verifies the reassembled argv against its original digest.
        brief = command[-1].encode()
        path = STATE / "admission" / run / "brief"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(brief)
        return [*argv, "--brief-sha256", hashlib.sha256(brief).hexdigest(), *command[:-1]]
    return [*argv, *command]


def atomic(path, data):
    temp = path.with_suffix(".partial")
    with temp.open("w") as stream:
        json.dump(data, stream, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def group(pid="self"):
    path = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    relative = next(line[3:] for line in path if line.split(":", 2)[:2] == ["0", ""])
    return CGROUPS / relative.lstrip("/")


def population(directory):
    """True includes detached descendants. Only a verified empty or gone group returns False."""
    try:
        try:
            lines = (directory / "cgroup.events").read_text().splitlines()
        except FileNotFoundError:
            # A missing events file alone does not prove the group has gone.
            (CGROUPS / "cgroup.controllers").stat()
            try:
                directory.stat()
            except FileNotFoundError:
                return False
            return None
        entries = [line.split() for line in lines]
        values = [entry for entry in entries if entry and entry[0] == "populated"]
        if values == [["populated", "1"]]:
            return True
        if values == [["populated", "0"]]:
            return False
    except (OSError, UnicodeError):
        pass
    return None


def populated(run, recorded):
    """Resolve only this attempt's Linux scope, including before the first limits sample."""
    names = unit_names(run)
    if recorded is None:
        fields = {}
        for name in names:
            try:
                response = subprocess.run(
                    ["systemctl", "--user", "show", name, "-p", "LoadState,ActiveState,ControlGroup"],
                    capture_output=True, text=True, timeout=5)
                fields = dict(line.split("=", 1) for line in response.stdout.splitlines())
            except (OSError, ValueError, subprocess.SubprocessError):
                return None
            if response.returncode not in (0, 4):
                return None
            if fields.get("ControlGroup"):
                break
        if not fields.get("ControlGroup"):
            if fields.get("LoadState") == "not-found" and fields.get("ActiveState") == "inactive":
                return False
            return None
        recorded = str(CGROUPS / fields["ControlGroup"].lstrip("/"))
    if not isinstance(recorded, str):
        return None
    directory = Path(recorded)
    if not directory.is_relative_to(CGROUPS) or directory.name not in names or ".." in directory.parts:
        return None
    return population(directory)


def metrics(directory):
    events = dict(line.split() for line in (directory / "memory.events").read_text().splitlines())
    return {"peak_bytes": int((directory / "memory.peak").read_text()),
            "memory_events": {k: int(v) for k, v in events.items()}, "observed": time.time()}


def limits(mib):
    props = properties(mib)
    return {"memory.max": mib * MIB, "memory.high": (mib * 3 // 4) * MIB,
            "pids.max": int(props["TasksMax"]), "cpu.weight": int(props["CPUWeight"])}


def matches(status, run, mib, sample=None):
    """Match observed worker admission, scope identity and measured limits to the reservation."""
    expected = unit_names(run)
    if sample and sample.get("os") == "Darwin":
        from . import desktop
        return desktop.completed(status, run, mib, sample)
    return (isinstance(status, dict) and status.get("run") == run
            and status.get("admitted") is True and status.get("entered") is True
            and status.get("unit") in expected and isinstance(status.get("cgroup"), str)
            and Path(status["cgroup"]).name == status.get("unit")
            and status.get("limits") == limits(mib))


def inside(directory, run, mib, command):
    """Verify enforcement before starting any work, then take a final sample on exit."""
    cg = group()
    expected = limits(mib)
    actual = {key: int((cg / key).read_text()) for key in expected}
    if cg.name != unit(run) or expected != actual:
        raise RuntimeError("scope limits missing or changed")
    atomic(directory / "limits.json", dict(cgroup=str(cg), limits=actual, **metrics(cg)))
    child = subprocess.Popen(command)
    try:
        if "--" in command and "--scope" in command[:command.index("--")]:
            # The sandbox execs the selected harness in-place. A script interpreter
            # may prepend argv entries. Never store command text or inspect other PIDs.
            expected_args = command[command.index("--") + 1:]
            until = time.monotonic() + 5
            while child.poll() is None and time.monotonic() < until:
                try:
                    actual = Path(f"/proc/{child.pid}/cmdline").read_bytes().split(b"\0")[:-1]
                except OSError:
                    break
                if (len(actual) < len(command) and len(actual) >= len(expected_args)
                        and actual[-len(expected_args):] == list(map(os.fsencode, expected_args))):
                    atomic(directory / "execution.json", dict(run=run, exec_verified=True))
                    break
                time.sleep(0.02)
        code = child.wait()
    finally:
        atomic(directory / "last.json", metrics(cg))
    return code if code >= 0 else 128 - code


def supervise(run, mib, command, root=STATE, *, proof=False):
    """The observer stays outside the scope so a group kill still leaves evidence."""
    name, props = unit(run), properties(mib)
    directory = root / run
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    record = dict(run=run, unit=name, started=time.time(), proof=proof)
    path = directory / "status.json"
    atomic(path, record)
    args = ["systemd-run", "--user", "--scope", "--quiet", "--expand-environment=no", "--unit=" + name]
    for key, value in props.items():
        args.extend(["--property", key + "=" + value])
    args.extend([sys.executable, "-I", str(HERE), "inside", run, str(mib), str(directory), *command])
    try:
        process = subprocess.Popen(args)
    except OSError:
        atomic(path, dict(record, ended=time.time(), failure="launch", code=125))
        raise
    limits = directory / "limits.json"
    last_sample, next_write = None, 0

    def publish_metrics():
        nonlocal last_sample, next_write
        try:
            record.update(metrics(Path(record["cgroup"])))
        except FileNotFoundError:
            pass  # A missing metric alone cannot establish exit.
        sample = record.get("peak_bytes"), record.get("memory_events")
        now = time.monotonic()
        if last_sample != sample or now >= next_write:
            atomic(path, record)
            last_sample, next_write = sample, now + STATUS_HEARTBEAT

    while True:
        if "cgroup" not in record and limits.exists():
            record.update(json.loads(limits.read_text()))
        if "cgroup" in record:
            publish_metrics()
        try:
            code = process.wait(timeout=0.2 if "cgroup" in record else 0.02)
            break
        except subprocess.TimeoutExpired:
            pass
    if limits.exists():
        # Preserve the monitor's latest counters on abrupt exit.
        record = json.loads(limits.read_text()) | record
    last = directory / "last.json"
    if last.exists():
        record.update(json.loads(last.read_text()))
    # A detached descendant still consumes the reservation. Do not report an
    # exit until the scope is empty, even after its original process returns.
    if "cgroup" in record:
        cg = Path(record["cgroup"])
        while population(cg) is not False:
            publish_metrics()
            time.sleep(1)
    if not code and not last.exists():
        code = 125
    failure = None
    if code:
        result = subprocess.run(["systemctl", "--user", "show", name, "-p", "Result", "--value"],
                                capture_output=True, text=True, timeout=10)
        record["scope_result"] = result.stdout.strip()
        if record.get("memory_events", {}).get("oom_kill") or record["scope_result"] == "oom-kill":
            failure = "oom"
        elif "cgroup" not in record:
            failure = "launch"
        else:
            failure = "lost" if code in (-9, 137, 143, -15) else "exit"
    atomic(path, dict(record, ended=time.time(), failure=failure, code=code))
    return code if code >= 0 else 128 - code


def verify(root):
    """A short, non-agent parent and child. No session or desk record is created."""
    run = uuid.uuid4().hex
    output = root / run / "members.json"
    command = [sys.executable, "-I", str(HERE), "members", str(output)]
    if supervise(run, 128, command, root, proof=True):
        raise RuntimeError("scope test failed")
    record = json.loads((output.parent / "status.json").read_text())
    members = json.loads(output.read_text())
    if not all(path == record["cgroup"] for path in members.values()) or len(members) != 2:
        raise RuntimeError("descendant escaped")
    return dict(record, members=members)


def main(args):
    mode, *args = args
    if mode == "verify":
        print(json.dumps(verify(Path(args[0]) if args else STATE)))
        return 0
    if mode == "members":
        child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(0.4)"])
        atomic(Path(args[0]), {"workload": str(group()), "child": str(group(child.pid))})
        return child.wait()
    run, mib, *rest = args
    unit(run)
    if mode == "watch" and rest[:1] == ["--brief-sha256"]:
        _, digest, *rest = rest
        path = STATE / "admission" / run / "brief"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("pane received a different brief")
        rest.append(data.decode())
    command = rest[1:] if mode == "inside" else rest
    sandbox = [sys.executable, "-I", str(HERE.parents[1] / "rally_sandbox.py"), "--run-id", run]
    if command[:5] != sandbox:
        if mode != "inside":
            raise ValueError("expected an admitted sandbox")
        directory = Path(rest[0])
        fixed = [sys.executable, "-I", str(HERE), "members", str(directory / "members.json")]
        counter = [sys.executable, "-I", str(HERE.with_name("fixture.py")), str(directory)]
        if command != fixed and command not in (counter + ["first"], counter + ["resume"]):
            raise ValueError("unexpected scope workload")
    if mode == "inside":
        return inside(Path(rest[0]), run, int(mib), command)
    if mode == "watch":
        return supervise(run, int(mib), rest)
    raise ValueError("unknown scope operation")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
