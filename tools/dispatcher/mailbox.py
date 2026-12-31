"""Private local outbox and compatibility transport for historical requests."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
import time
import uuid

from .layout import SLUG

KEY = re.compile("[a-f0-9]{32}")
BATCH = 3
WAIT = 20
MAX_REQUEST = 65536
MAX_REPLY = 32768


def local_project(home):
    """Confined sessions use the existing project grant, never a shared write grant."""
    path = Path(os.environ.get("XDG_STATE_HOME", ""))
    if path.name == "state" and path.parent.parent in (home / ".cache/rally-sandbox",
                                                         home / ".cache/fh-sandbox"):
        return path.parent.name
    return ""


@contextmanager
def directory(home, project="", *, create=False):
    # The interactive account and each confined project have separate mailboxes.
    if project:
        if not SLUG.fullmatch(project):
            raise ValueError("invalid request project")
        base = "rally-sandbox"
        if not (home / ".cache" / base).exists() and (home / ".cache/fh-sandbox").exists():
            base = "fh-sandbox"
        parts = [".cache", base, project, "state", "fleet-requests"]
    else:
        parts = [".local", "state", "rally", "requests"]
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(home, flags)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("expected a private request directory")
        yield fd
    finally:
        os.close(fd)


def read(fd, name, limit):
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(f, "rb") as stream:
        st = os.fstat(f)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise ValueError("expected a private message")
        data = stream.read(limit + 1)
        if len(data) > limit or not data.endswith(b"\n"):
            raise ValueError("incomplete or oversized message")
        return json.loads(data)


def _rename_new(fd, staged, name):
    # A hard-link handoff would violate read()'s single-link invariant even
    # after a crash. Both supported platforms have a no-replace rename.
    if sys.platform == "darwin":
        symbol, flag = "renameatx_np", 4  # RENAME_EXCL
    else:
        symbol, flag = "renameat2", 1  # RENAME_NOREPLACE
    rename = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if rename is None:
        raise OSError("atomic exclusive message publication unavailable")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    if rename(fd, os.fsencode(staged), fd, os.fsencode(name), flag):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), name)


def publish(fd, name, value, limit, *, indent=None):
    """Expose a complete, durable message under a write-once name."""
    data = json.dumps(value, indent=indent, separators=None if indent else (",", ":"), allow_nan=False).encode() + b"\n"
    if len(data) > limit:
        raise ValueError("oversized message")
    if not name or name in (".", "..") or "/" in name or "\0" in name:
        raise ValueError("expected a message filename")
    # Avoid staging on routine retries. Only the exclusive rename commits.
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError(name)
    # A crash or lost race may leave a private sibling. No mailbox scanner
    # consumes these names, and publication never needs to delete a file.
    staged = ".publish-" + uuid.uuid4().hex
    try:
        f = os.open(staged, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    except FileExistsError as exc:
        raise OSError("message staging collision") from exc
    with os.fdopen(f, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(f)
    _rename_new(fd, staged, name)
    os.fsync(fd)


def send(home, key, body, wait):
    if not KEY.fullmatch(key):
        raise ValueError("expected a 32-character lowercase hex request ID")
    with directory(home, local_project(home), create=body is not None) as fd:
        if body is not None:
            try:
                publish(fd, key + ".req", dict(at=time.time(), body=body), MAX_REQUEST)
            except FileExistsError:
                if read(fd, key + ".req", MAX_REQUEST)["body"] != body:
                    raise ValueError("request ID already used with different arguments")
        else:
            read(fd, key + ".req", MAX_REQUEST)
        deadline = time.monotonic() + wait
        while True:
            try:
                reply = read(fd, key + ".ack", MAX_REPLY)
                if not isinstance(reply, dict) or reply.get("request") != key:
                    raise ValueError("receipt does not match request")
                return reply
            except (FileNotFoundError, ValueError):
                if time.monotonic() >= deadline:
                    return dict(request=key, pending=True, blocker="no coordinator receipt yet",
                                fallback="durable outbox awaits automatic pickup, use receipt " + key)
                time.sleep(0.1)


def pending(home, project, limit):
    try:
        with directory(home, project) as fd:
            files = set(os.listdir(fd))
            for name in sorted(files):
                key = name[:-4]
                if not name.endswith(".req") or not KEY.fullmatch(key) or key + ".ack" in files:
                    continue
                try:
                    item = read(fd, name, MAX_REQUEST)
                except (ValueError, OSError, RecursionError):
                    continue
                yield dict(project=project, request=key, item=item)
                limit -= 1
                if not limit:
                    break
    except FileNotFoundError:
        return


def projects(home):
    # Project mailboxes live under existing grants. directory() checks every component.
    base = home / ".cache/rally-sandbox"
    if not base.exists() and (home / ".cache/fh-sandbox").exists():
        base = home / ".cache/fh-sandbox"
    if base.resolve() != base or not base.is_dir():
        return []
    return sorted(entry.name for entry in base.iterdir()
                  if SLUG.fullmatch(entry.name) and not entry.is_symlink() and entry.is_dir())


def exchange(home, args):
    """Deliver prior replies immediately, then return as soon as any client submits."""
    if args["worker"] != platform.node() or args["os"] != platform.system():
        raise ValueError("wrong request route")
    from . import packets, reports
    if "fetch" in args:
        return dict(worker=platform.node(), bundle=json.loads(packets.fetch(home, args["project"], args["fetch"])))
    findings = reports.exchange(home, args.get("acks", [])) if "acks" in args else None
    for entry in args["replies"]:
        reply = entry["reply"]
        key = reply["request"]
        if not KEY.fullmatch(key):
            raise ValueError("invalid receipt")
        with directory(home, entry["project"]) as fd:
            read(fd, key + ".req", MAX_REQUEST)
            try:
                publish(fd, key + ".ack", reply, MAX_REPLY)
            except FileExistsError:
                pass  # A previous exchange may have delivered its replies before disconnecting.
    until = time.monotonic() + WAIT
    while True:
        messages = []
        for project in ["", *sorted(set(args["projects"]) | set(projects(home)))]:
            messages.extend(pending(home, project, BATCH - len(messages)))
            if len(messages) == BATCH:
                break
        if messages or time.monotonic() >= until or findings and (findings["batch"] or findings["delivered"]):
            result = dict(worker=platform.node(), os=platform.system(), messages=messages)
            if findings is not None:
                result["reports"] = findings
            return result
        time.sleep(0.2)
