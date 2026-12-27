"""Local inventory receipts. No registry contents, commands or credentials."""
from __future__ import annotations

from contextlib import closing
import os
import sqlite3
import stat
import time

from .sync_local import fingerprint

SCHEMA = """
CREATE TABLE IF NOT EXISTS ownership(
    target TEXT, name TEXT, digest TEXT NOT NULL, PRIMARY KEY(target,name));
CREATE TABLE IF NOT EXISTS inventory_change(
    source TEXT, request TEXT, operation TEXT, at REAL, kind TEXT, name TEXT,
    harness TEXT, action TEXT, ok INTEGER, note TEXT, PRIMARY KEY(source,request));
"""
UNKNOWN = "Change interrupted. Check current registration before retrying."


def connect(home, *, write=False):
    path = home / ".local/state/rally/inventory.sqlite"
    if path.parent.resolve() != path.parent:
        raise ValueError("redirected inventory state")
    if write and not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    if not path.is_symlink() and not path.exists():
        return None
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077):
        raise ValueError("unsafe inventory state")
    mode = "rw" if write else "ro"
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, isolation_level=None, timeout=3)
    db.row_factory = sqlite3.Row
    if write:
        db.executescript(SCHEMA)
    return db


def owners(home):
    db = connect(home)
    if db is None:
        return {}
    with closing(db):
        return {(p, n): v for p, n, v in db.execute("SELECT target,name,digest FROM ownership")}


def history(home):
    db = connect(home)
    if db is None:
        return []
    with closing(db):
        rows = db.execute("""SELECT at,kind,name,harness,action,ok,note
                             FROM inventory_change ORDER BY at DESC LIMIT 50""")
        return [dict(dict(r), ok=bool(r["ok"])) for r in rows]


def record(home, source, request, operation, change):
    """Durably claim a request before writing. Never replay interrupted writes."""
    signature = fingerprint(operation)
    with closing(connect(home, write=True)) as db:
        prior = db.execute("SELECT * FROM inventory_change WHERE source=? AND request=?",
                           (source, request)).fetchone()
        if prior:
            if prior["operation"] != signature:
                raise ValueError("request ID reused")
            return dict(ok=bool(prior["ok"]), note=prior["note"])
        db.execute("INSERT INTO inventory_change VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (source, request, signature, time.time(), operation["kind"], operation["name"],
                    operation["harness"], operation["action"], 0, UNKNOWN))
        try:
            target, name, digest, note = change()
        except (OSError, ValueError, KeyError, RuntimeError, TypeError, OverflowError):
            ok = False
            note = "Change not confirmed. Refresh and check ownership, source and registration."
        else:
            ok = True
        db.execute("BEGIN IMMEDIATE")
        if ok and digest is not None:
            db.execute("INSERT OR REPLACE INTO ownership VALUES(?,?,?)", (target, name, digest))
        elif ok:
            db.execute("DELETE FROM ownership WHERE target=? AND name=?", (target, name))
        db.execute("UPDATE inventory_change SET ok=?,note=? WHERE source=? AND request=?",
                   (int(ok), note, source, request))
        db.commit()
        return dict(ok=ok, note=note)
