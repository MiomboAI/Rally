#!/usr/bin/env python3
"""Validate a saved JSON order. Rebuild a trusted argument vector without a shell."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from dispatcher import mailbox, orders


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate order field")
    return result


def request_key(key, occurrence):
    if key is not None:
        if not mailbox.KEY.fullmatch(key):
            raise ValueError("expected a 32-digit lowercase hexadecimal request ID")
        return key
    if occurrence is not None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,159}", occurrence):
            raise ValueError("expected a stable schedule name and occurrence ID")
        return uuid.uuid5(uuid.NAMESPACE_URL, "rally:scheduled:v1:" + occurrence).hex
    return uuid.uuid4().hex  # Compatibility for one-off callers.


def roster(path):
    if path is not None:
        return path.absolute()
    # Honor a non-default roster during migration. Never load jobs, routes
    # or policy from the legacy dispatcher or use a second delivery path.
    old = ROOT / "dispatcher.json"
    if old.exists():
        config = json.loads(old.read_bytes(), object_pairs_hook=_unique)
        if not isinstance(config, dict):
            raise ValueError("invalid legacy roster reference")
        if "rally_config" in config:
            return ROOT / config["rally_config"]
    return None


def arguments(body):
    if len(body) > 65536:
        raise ValueError("oversized order")
    order = json.loads(body, object_pairs_hook=_unique)
    if not isinstance(order, dict) or "input_digest" in order:
        raise ValueError("expected a task object")
    orders.validate(order)
    argv = []
    for key, value in order.items():
        flag = "--" + key.replace("_", "-")
        if type(value) is bool:
            argv.append(flag if value else "--no-" + flag[2:])
        else:
            argv.extend(flag + "=" + str(entry) for entry in (value if isinstance(value, list) else [value]))
    return argv


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("file")
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--config", type=Path, help="private peer roster")
    ids = parser.add_mutually_exclusive_group()
    ids.add_argument("--key", help="reuse a scheduler-owned Rally request ID")
    ids.add_argument("--occurrence", help="stable schedule name and occurrence, reused on retries")
    args = parser.parse_args(argv)
    try:
        if args.file == "-":
            raw = sys.stdin.buffer.read(65537)
        else:
            with Path(args.file).open("rb") as stream:
                raw = stream.read(65537)
        command = arguments(raw)
        key = request_key(args.key, args.occurrence)
        if args.submit:
            if not any(arg.startswith("--project=") for arg in command):
                raise ValueError("specify a project in the scheduled order")
            path = roster(args.config)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(json.dumps(dict(valid=False, error=str(exc))), file=sys.stderr)
        return 2 if isinstance(exc, OSError) else 1
    if args.submit:
        if args.key is None and args.occurrence is None:
            print("One-off request. For scheduled work provide --occurrence or --key.", file=sys.stderr)
        options = ["--config", str(path)] if path else []
        return subprocess.run([sys.executable, "-I", "-B", str(ROOT / "tools/request.py"),
                               *options, "submit", "--key", key, *command],
                              cwd=ROOT, stdin=subprocess.DEVNULL).returncode
    print(json.dumps(dict(valid=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
