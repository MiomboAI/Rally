"""Pull private findings over the mailbox route. An ack means durably registered only."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import time

from . import mailbox

ID = re.compile("[A-Za-z0-9][A-Za-z0-9_.+-]{0,159}")
SLA = 120
BATCH = 12
LIMIT = 256 * 1024


def read(fd, name):
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            raise ValueError("expected an owned regular report")
        raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT or info.st_size != len(raw) or os.fstat(f.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("oversized or changing report")
        return dict(body=raw.decode(), digest=hashlib.sha256(raw).hexdigest(), created=info.st_mtime)


def exchange(home, receipts):
    root = home / "projects/rally/reports"
    batch, delivered, issues = [], [], []
    failed = set()
    if not root.exists() and not receipts:
        return dict(batch=[], delivered=[], issues=[])
    if root.resolve(strict=True) != root:
        raise ValueError("redirected reports directory")
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        for ack in receipts:
            name = ack["id"]
            if not ID.fullmatch(name):
                raise ValueError("invalid report receipt")
            try:
                if read(fd, name + ".md")["digest"] != ack["digest"]:
                    raise ValueError("report changed after registration")
                try:
                    mailbox.publish(fd, name + ".ack", ack, 4096)
                except FileExistsError:
                    if mailbox.read(fd, name + ".ack", 4096) != ack:
                        raise ValueError("conflicting acknowledgement")
                delivered.append(name)
            except (OSError, ValueError) as exc:
                failed.add(name)
                issues.append([name, str(exc) if type(exc) is ValueError else type(exc).__name__])
        names = set(os.listdir(fd))
        for name in sorted(names):
            key = name[:-3]
            if not name.endswith(".md") or key + ".ack" in names or key in failed:
                continue
            if not ID.fullmatch(key):
                issues.append([key, "invalid report name"])
                continue
            try:
                item = read(fd, name)
                if len(batch) < BATCH:
                    batch.append(dict(item, id=key))
                if time.time() - item["created"] > SLA:
                    issues.append([key, "ack overdue"])
            except (OSError, ValueError) as exc:
                issues.append([key, str(exc) if type(exc) is ValueError else type(exc).__name__])
    finally:
        os.close(fd)
    return dict(batch=batch, delivered=delivered, issues=issues)


def register(store, source, result):
    """Commit before returning any receipt to the relay. Reissue lost receipts."""
    issues = list(result["issues"])
    offered = {}
    with store.write():
        now = store.clock()
        for name in result["delivered"]:
            store.db.execute("UPDATE finding SET delivered=? WHERE source=? AND id=? AND delivered IS NULL",
                             (now, source, name))
        for item in result["batch"]:
            raw = item["body"].encode()
            if (not ID.fullmatch(item["id"]) or len(raw) > LIMIT
                    or hashlib.sha256(raw).hexdigest() != item["digest"]):
                issues.append([item["id"], "invalid report"])
                continue
            offered[item["id"]] = item["digest"]
            update = store.db.execute("""INSERT INTO finding VALUES(?,?,?,?,?,?,NULL)
                                         ON CONFLICT(source,id) DO UPDATE SET delivered=NULL
                                         WHERE finding.digest=excluded.digest""",
                                      (source, item["id"], item["digest"], item["body"], item["created"], now))
            if not update.rowcount:
                issues.append([item["id"], "report changed after registration, use a fresh ID"])
        rows = store.rows("SELECT id,digest,registered FROM finding WHERE source=? AND delivered IS NULL "
                          "ORDER BY registered,id", source)
    for row in rows:
        if now - row["registered"] > SLA:
            issues.append([row["id"], "receipt delivery unconfirmed"])
    # A lost confirmation or a missing file must never monopolize the next
    # delivery batch. First acknowledge reports actually offered this cycle.
    current = [row for row in rows if offered.get(row["id"]) == row["digest"]]
    retries = [row for row in rows if offered.get(row["id"]) != row["digest"]]
    if retries:
        start = (int(now / max(1, mailbox.WAIT)) * BATCH) % len(retries)
        retries = retries[start:] + retries[:start]
    return [dict(row, source=source, status="registered") for row in (current + retries)[:BATCH]], issues
