"""Freeze a bounded private diff from the verified lane's private Git state.

Only the sending peer can read it. The result contains regular files from
the commit, never a copy of the working directory or mutable Git metadata.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import time

from . import checkpoint, mailbox, packets, worktree_git
from .layout import Layout, project_mounts

OID = re.compile("[0-9a-f]{40}")
MAX_FILES = 100
MAX_BYTES = 2 * 1024 * 1024
MAX_DIFF = 768 * 1024
MAX_SCREEN = 512 * 1024
MAX_ENVELOPE = 9 * 1024 * 1024
MODES = ("100644", "100755")


def _check(condition):
    if not condition:
        raise ValueError("invalid change snapshot")


def digest(value):
    return packets.digest(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def text(value, limit):
    return (isinstance(value, str) and value.strip() and len(value.encode()) <= limit
            and all(c.isprintable() or c in "\n\r\t" for c in value))


def root(job, attempt):
    path = Path(job["targets"][attempt["machine"]])
    _check(path == Path.home() / "projects" / job["project"] / "worktrees" / path.name)
    _check(re.fullmatch("order-[a-f0-9]{32}", path.name) and job["branch"] == "lane/" + path.name[6:])
    return worktree_git.location(Path.home(), job["project"], path.name)


def exchange_path(job, attempt):
    run = attempt["run"]
    _check(mailbox.KEY.fullmatch(run))
    path = root(job, attempt) / "git" / ("rally-" + run)
    if attempt.get("revision", "initial") != "initial":
        _check(mailbox.KEY.fullmatch(attempt["revision"]))
        path = path / attempt["revision"]
    _check(path.resolve() == path)
    return path


def _file(folder, name, limit):
    data = checkpoint.read_file(folder, name)
    _check(len(data) <= limit)
    return data


def publication(job, attempt):
    """A READY file signals a committed result, including for an interactive lane."""
    try:
        raw = _file(exchange_path(job, attempt), "ready.json", 16384)
    except FileNotFoundError:
        return None
    data = json.loads(raw)
    _check(isinstance(data, dict) and data.keys() <= {"head", "summary", "tests", "screenshots"})
    _check(OID.fullmatch(data["head"]) and text(data["summary"], 4096))
    tests, count = data.get("tests", []), data.get("screenshots", 0)
    _check(isinstance(tests, list) and len(tests) <= 20 and all(text(t, 512) for t in tests))
    _check(type(count) is int and 0 <= count <= 3)
    return data


def images(job, attempt, count):
    folder = exchange_path(job, attempt)
    items = []
    for n in range(1, count + 1):
        data = _file(folder, f"screen-{n}.png", MAX_SCREEN)
        _check(len(data) >= 45 and data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
               and data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"))
        width, height = (int.from_bytes(data[i:i+4], "big") for i in (16, 20))
        _check(0 < width <= 4096 and 0 < height <= 4096 and width * height <= 8_000_000)
        items.append(dict(sha256=packets.digest(data), content=base64.b64encode(data).decode()))
    return items


class Inspector:
    """Read only by object ID, with a fixed config and one shared time budget."""
    @classmethod
    def for_attempt(cls, job, attempt, node):
        mounts = project_mounts(node.get("filesystem", {}).get("mounts", {}), job["project"])
        cwd = Layout(Path.home(), mounts).worktree(job["targets"][attempt["machine"]])
        return cls(root(job, attempt), cwd, job["branch"], job.get("base_commit"))

    def __init__(self, directory, cwd, branch, base=None):
        _check(directory.resolve(strict=True) == directory)
        binding = json.loads(_file(directory, "binding.json", 8192))
        self.cwd = cwd
        state = worktree_git.PrivateGit(directory, self.cwd)
        state.check()
        _check(binding["workspace"] == str(self.cwd) and binding["branch"] == "refs/heads/" + branch)
        self.base = binding["base"]
        _check(OID.fullmatch(self.base) and (base is None or base == self.base))
        self.env = dict(PATH=os.defpath, LC_ALL="C", GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
                        **state.environment(inspect=True))
        self.deadline = time.monotonic() + 12
        _check(self.git("symbolic-ref", "HEAD").strip().decode() == binding["branch"])
        self.head = self.git("rev-parse", "--verify", "HEAD^{commit}").strip().decode()
        _check(OID.fullmatch(self.head))
        self.git("merge-base", "--is-ancestor", self.base, self.head)

    def git(self, *args, limit=4096):
        with subprocess.Popen(["git", "--no-pager", "--no-optional-locks", *args], cwd=self.cwd,
                              env=self.env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              stdout=subprocess.PIPE) as proc, selectors.DefaultSelector() as reader:
            try:
                reader.register(proc.stdout, selectors.EVENT_READ)
                data = bytearray()
                while True:
                    _check(reader.select(max(0, self.deadline - time.monotonic())))
                    block = os.read(proc.stdout.fileno(), 65536)
                    if not block:
                        break
                    data.extend(block)
                    _check(len(data) <= limit and time.monotonic() < self.deadline)
                _check(proc.wait(timeout=max(0, self.deadline - time.monotonic())) == 0)
                return bytes(data)
            finally:
                if proc.poll() is None:
                    proc.kill()  # Only our own bounded, read-only Git child.

    def dirty(self):
        return bool(self.git("status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none",
                             limit=128*1024))

    def verify_continuation(self, expected, dirty):
        _check(self.head == expected and self.dirty() is dirty)

    def contents(self):
        args = ("--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "--ignore-submodules=none")
        raw = self.git("diff", *args, "--raw", "--no-abbrev", "-z", self.base, self.head, "--", limit=128*1024)
        fields = raw.split(b"\0")
        _check(fields.pop() == b"" and len(fields) % 2 == 0 and len(fields) <= 2 * MAX_FILES)
        files, budget = [], MAX_BYTES
        for offset in range(0, len(fields), 2):
            raw_info, raw_name = fields[offset:offset+2]
            path = raw_name.decode()
            old, mode, _, oid, action = raw_info.decode().removeprefix(":").split()
            _check(0 < len(raw_name) <= 512 and path.isprintable() and "\\" not in path
                   and all(p.casefold() not in ("", ".", "..", ".git") for p in path.split("/")))
            _check(action in {"A", "M", "D"} and OID.fullmatch(oid))
            _check((old in MODES or old == "000000" and action == "A")
                   and (mode in MODES or mode == "000000" and action == "D"))
            if action == "D":
                files.append(dict(path=path, mode="deleted", content=None))
            else:
                data = self.git("cat-file", "blob", oid, limit=budget)
                budget -= len(data)
                files.append(dict(path=path, mode=mode, content=base64.b64encode(data).decode()))
        diff = self.git("diff", *args, "--full-index", self.base, self.head, "--", limit=MAX_DIFF)
        tree = self.git("rev-parse", "--verify", self.head + "^{tree}").strip().decode()
        _check(OID.fullmatch(tree))
        dirty = self.dirty()
        _check(self.git("rev-parse", "--verify", "HEAD^{commit}").strip().decode() == self.head)
        return dict(base=self.base, head=self.head, tree=tree, dirty=bool(dirty),
                    files=files, diff=diff.decode("utf-8", errors="replace"))


def capture(job, attempt, node, report):
    git = Inspector.for_attempt(job, attempt, node)
    if report is not None:
        _check(git.head == report["head"])
    report = report or {}
    result = dict(task=attempt["task"], generation=attempt["generation"], worker=attempt["machine"],
                  project=job["project"], summary=report.get("summary"), tests=report.get("tests", []),
                  screenshots=images(job, attempt, report.get("screenshots", 0)), **git.contents())
    if attempt.get("revision", "initial") != "initial":
        result["revision"] = attempt["revision"]
    _check(len(json.dumps(result).encode()) < MAX_ENVELOPE)
    return dict(changes=result, digest=digest(result))
