#!/usr/bin/env python3
"""Validate a saved JSON order. Rebuild a trusted argument vector without a shell."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from dispatcher import orders


def arguments(body):
    if len(body) > 65536:
        raise ValueError("oversized order")
    order = json.loads(body)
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.file == "-":
            raw = sys.stdin.buffer.read(65537)
        else:
            with Path(args.file).open("rb") as stream:
                raw = stream.read(65537)
        command = arguments(raw)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(json.dumps(dict(valid=False, error=str(exc))), file=sys.stderr)
        return 2 if isinstance(exc, OSError) else 1
    if args.submit:
        return subprocess.run([sys.executable, "-I", str(ROOT / "tools/dispatch.py"),
                               "--config", str(ROOT / "dispatcher.json"), "submit", *command],
                              cwd=ROOT, stdin=subprocess.DEVNULL).returncode
    print(json.dumps(dict(valid=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
