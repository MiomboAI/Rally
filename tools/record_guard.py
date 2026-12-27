#!/usr/bin/env python3
"""Private recorder import and command gate. Refuse any unclaimed or repeated launch."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatcher import record
from dispatcher.routes import Routes, desk_only
from dispatcher.store import Store


def authorize(path, args):
    config = json.loads(Path(path).read_text())
    desk_only(config)
    database = Path(config["state"]) / "dispatcher.sqlite"
    if not database.is_file():
        raise ValueError("no dispatcher state")
    store = Store(database)
    try:
        return record.guard(config, store, args, Routes(config))
    finally:
        store.db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("request", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        authorize(args.config, args.request)
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
        print("launch refused, submit a direct dispatcher order", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
