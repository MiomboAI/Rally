"""Minimal private Git WIP refs, transferred by pull with independent verification."""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

LIMIT = 16 * 1024 * 1024


def git(repo, *args, data=None, index=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=dispatcher",
                           "-c", "user.email=operator@example.invalid", *args],
                          env=env, input=data, capture_output=True, check=True, timeout=30).stdout


def ref(task, oid):
    if not re.fullmatch("[0-9a-f]{32}", task) or not re.fullmatch("[0-9a-f]{40}", oid):
        raise ValueError("invalid checkpoint identity")
    return f"refs/fh/wip/{task}/{oid}"


def validate(paths):
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("checkpoint requires an explicit, unique file list")
    for path in paths:
        if (not re.fullmatch(r"[a-zA-Z0-9_+-][a-zA-Z0-9_+./-]*", path)
                or any(not part or part.startswith(".") for part in path.split("/"))):
            raise ValueError("invalid checkpoint path")


def read_file(workspace, name):
    """Use openat for each component. Refuse links, special files and oversized data."""
    fd = os.open(workspace, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in name.split("/")[:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        handle = os.open(name.split("/")[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            before = os.fstat(handle)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > LIMIT:
                raise ValueError("unsafe checkpoint source")
            data = stream.read(LIMIT + 1)
            after = os.fstat(handle)
            if before.st_mtime_ns != after.st_mtime_ns or len(data) != before.st_size:
                raise ValueError("checkpoint changed during capture")
            return data
    finally:
        os.close(fd)


def snapshot(repo, workspace, task, paths, previous=None):
    """Use a private index and no parents. Never send the branch or credentials."""
    validate(paths)
    entries = bytearray()
    total = 0
    for name in sorted(paths):
        data = read_file(workspace, name)
        total += len(data)
        if total > LIMIT:
            raise ValueError("checkpoint too large")
        blob = git(repo, "hash-object", "-w", "--stdin", data=data).strip()
        entries.extend(b"100644 " + blob + b"\t" + name.encode() + b"\0")
    with tempfile.TemporaryDirectory() as temp:
        index = Path(temp).resolve() / "index"
        git(repo, "update-index", "-z", "--index-info", data=entries, index=index)
        tree = git(repo, "write-tree", index=index).decode().strip()
    if previous:
        name = ref(task, previous)
        # A successor worktree may never have seen the source worker's ref.
        if git(repo, "for-each-ref", "--format=%(tree)", name).decode().strip() == tree:
            return previous
    oid = git(repo, "commit-tree", tree, "-m", "WIP " + task).decode().strip()
    git(repo, "update-ref", ref(task, oid), oid)
    return oid


def export(repo, task, oid):
    return git(repo, "bundle", "create", "-", ref(task, oid))


def receive(repo, task, oid, paths, bundle):
    """Verify the exact advertised ref, complete object graph and allowed tree."""
    validate(paths)
    name = ref(task, oid)
    if len(bundle) > LIMIT * 2:
        raise ValueError("oversized checkpoint")
    repo.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (repo / "HEAD").exists():
        git(repo, "init", "--bare", "-q")
    with tempfile.NamedTemporaryFile() as tmp:
        tmp.write(bundle)
        tmp.flush()
        git(repo, "bundle", "verify", tmp.name)
        heads = git(repo, "bundle", "list-heads", tmp.name).decode().splitlines()
        if heads != [oid + " " + name]:
            raise ValueError("unexpected checkpoint ref")
        # Keep detached maintenance from writing to the vault after a short-lived proof exits.
        git(repo, "-c", "fetch.fsckObjects=true", "fetch", "--no-tags", "--no-write-fetch-head",
            "--no-auto-maintenance", tmp.name, name)
    if git(repo, "rev-list", "--parents", "-1", oid).decode().strip() != oid:
        raise ValueError("checkpoint must be a root commit")
    entries = git(repo, "ls-tree", "-rz", oid).rstrip(b"\0").split(b"\0")
    actual = {}
    total = 0
    for entry in entries:
        info, filename = entry.split(b"\t", 1)
        mode, kind, blob = info.split()
        if (mode, kind) != (b"100644", b"blob"):
            raise ValueError("invalid checkpoint entry")
        total += int(git(repo, "cat-file", "-s", blob))
        if total > LIMIT:
            raise ValueError("restored checkpoint too large")
        data = git(repo, "cat-file", "blob", blob)
        if git(repo, "hash-object", "--stdin", data=data).strip() != blob:
            raise ValueError("corrupt checkpoint blob")
        actual[filename.decode()] = data
    if set(actual) != set(paths):
        raise ValueError("checkpoint files differ from authorization")
    git(repo, "update-ref", name, oid)
    if git(repo, "rev-parse", name).decode().strip() != oid:
        raise ValueError("checkpoint ref verification failed")
    return actual


def restore(repo, destination, task, oid, paths, bundle):
    """Always materialize in a fresh private directory. Never touch the working tree."""
    files = receive(repo, task, oid, paths, bundle)
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in files.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
        if read_file(destination, name) != data:
            raise ValueError("restore verification failed")
