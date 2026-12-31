"""Task-private Git metadata for edits in an existing linked checkout.

The canonical checkout owns the link and the base branch. A lane owns its
index, HEAD, refs and new objects. No command here publishes to the base.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dispatcher"
from .layout import component


def clean(environ):
    identity = {"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"}
    return {k: v for k, v in environ.items() if not k.startswith("GIT_") or k in identity}


def _git(work, *args, env=None):
    safe = dict(clean(os.environ), GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    safe.update(env or {})
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
                          cwd=work, env=safe, check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def _directory(path):
    if path.resolve(strict=True) != path or not path.is_dir() or path.stat().st_uid != os.geteuid():
        raise ValueError("expected a private Git directory owned by the worker")


def location(home, project, name):
    if not component(project) or not component(name):
        raise ValueError("invalid worktree identity")
    base = Path(home) / ".local/state"
    state = base / "rally-lanes"
    if not state.exists() and (base / "fh-lanes").exists():
        state = base / "fh-lanes"
    return state / "worktree-git" / project / name


@dataclass(frozen=True)
class PrivateGit:
    root: Path
    workspace: Path

    @property
    def writable(self):
        return self.root / "git"

    def environment(self, *, inspect=False):
        env = dict(GIT_DIR=str(self.writable), GIT_WORK_TREE=str(self.workspace), GIT_NO_LAZY_FETCH="1",
                   GIT_COMMON_DIR=str(self.root / "view" if inspect else self.writable),
                   GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0="/dev/null",
                   GIT_CONFIG_KEY_1="core.fsmonitor", GIT_CONFIG_VALUE_1="false")
        if inspect:
            env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1")
        return env

    def _binding(self):
        marker = self.workspace / ".git"
        admin = Path(_git(self.workspace, "rev-parse", "--absolute-git-dir"))
        common = Path(_git(self.workspace, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        if (admin.parent != common / "worktrees" or admin.resolve(strict=True) != admin
                or (admin / "gitdir").read_text().rstrip("\n") != str(marker)
                or (common / "objects").resolve(strict=True) != common / "objects"):
            raise ValueError("expected a registered linked Git worktree")
        branch = _git(self.workspace, "symbolic-ref", "HEAD")
        if not branch.startswith("refs/heads/"):
            raise ValueError("expected a named lane branch")
        return dict(workspace=str(self.workspace), admin=str(admin), inode=admin.stat().st_ino,
                    branch=branch, base=_git(self.workspace, "rev-parse", "--verify", "HEAD^{commit}"))

    def _seed(self, binding):
        admin = Path(binding["admin"])
        objects = admin.parents[1] / "objects"
        if "\n" in str(objects):
            raise ValueError("invalid Git object directory")
        fmt = _git(self.workspace, "rev-parse", "--show-object-format")
        _git(self.workspace, "init", "--bare", "--template=", "--object-format=" + fmt,
             "--initial-branch=" + binding["branch"].removeprefix("refs/heads/"), str(self.writable))
        (self.writable / "objects/info/alternates").write_text(str(objects) + "\n")
        env = self.environment()
        for key, value in (("core.bare", "false"), ("core.hooksPath", "/dev/null"),
                           ("core.fsmonitor", "false"), ("maintenance.auto", "false"), ("gc.auto", "0")):
            _git(self.workspace, "config", "--local", key, value, env=env)
        # Keep the configured local author, without copying remotes, filters,
        # include files, hooks or credential helpers from the canonical clone.
        for key in ("user.name", "user.email"):
            try:
                identity = _git(self.workspace, "config", "--local", "--get", key)
            except subprocess.CalledProcessError as exc:
                if exc.returncode != 1:
                    raise
            else:
                _git(self.workspace, "config", "--local", key, identity, env=env)
        _git(self.workspace, "update-ref", binding["branch"], binding["base"], env=env)
        # Copy the existing index, including staged changes in a reserved
        # checkout. Shared indexes must be copied too, never hard-linked.
        index = admin / "index"
        if index.exists():
            shared = _git(self.workspace, "rev-parse", "--path-format=absolute", "--shared-index-path")
            for item in [index] + ([Path(shared)] if shared else []):
                if item.parent != admin or not stat.S_ISREG(item.lstat().st_mode):
                    raise ValueError("unsupported worktree index")
                shutil.copyfile(item, self.writable / item.name)
        else:
            _git(self.workspace, "read-tree", "HEAD", env=env)
        # Host reads use a fixed config, never the lane's mutable Git
        # configuration. HEAD and the index remain specific to the checkout.
        view = self.root / "view"
        view.mkdir(mode=0o700)
        shutil.copyfile(self.writable / "config", view / "config")
        for item in ("objects", "refs", "packed-refs"):
            (view / item).symlink_to(Path("../git") / item)
        (self.root / "binding.json").write_text(json.dumps(binding))

    def prepare(self, home):
        try:
            self._prepare(home)
        except subprocess.SubprocessError as exc:
            raise ValueError("cannot verify private Git branch, index or base") from exc

    def _prepare(self, home):
        binding = self._binding()
        parent = Path(home)
        for name in self.root.parent.relative_to(parent).parts:
            parent = parent / name
            parent.mkdir(mode=0o700, exist_ok=True)
            _directory(parent)
        if not self.root.exists() and not self.root.is_symlink():
            with tempfile.TemporaryDirectory(dir=self.root.parent, prefix=".stage-") as tmp:
                PrivateGit(Path(tmp), self.workspace)._seed(binding)
                Path(tmp).rename(self.root)
        self.check()
        if json.loads((self.root / "binding.json").read_text()) != binding:
            raise ValueError("worktree or base changed, private commits preserved")
        env = self.environment(inspect=True)
        if _git(self.workspace, "symbolic-ref", "HEAD", env=env) != binding["branch"]:
            raise ValueError("private worktree branch changed, commits preserved")
        _git(self.workspace, "rev-parse", "--verify", "HEAD^{commit}", env=env)

    def check(self):
        for path in (self.root, self.root / "view", self.writable, self.writable / "refs", self.writable / "objects"):
            _directory(path)
        if (self.writable / "commondir").exists():
            raise ValueError("changed private Git metadata")


def inspect(root, action):
    """Only fixed, non-writing views. Do not inherit Git overrides or execute hooks."""
    _directory(root)
    record = json.loads((root / "binding.json").read_text())
    state = PrivateGit(root, Path(record["workspace"]))
    state.check()
    diff = ["diff", "--no-textconv", "--no-ext-diff", "--ignore-submodules=all"]
    views = {
        "status": ["status", "--short", "--branch", "--ignore-submodules=all"],
        "log": ["log", "--oneline", "--no-show-signature", record["base"] + "..HEAD", "--"],
        "diff": [*diff, "--binary", record["base"], "HEAD", "--"],
        "staged": [*diff, "--cached", "--"],
        "unstaged": [*diff, "--"],
    }
    env = dict(clean(os.environ), **state.environment(inspect=True))
    return subprocess.run(["git", "--no-pager", "--no-optional-locks", *views[action]],
                          cwd=state.workspace, env=env).returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("worktree")
    parser.add_argument("action", choices=("status", "log", "diff", "staged", "unstaged"))
    args = parser.parse_args()
    try:
        sys.exit(inspect(location(Path.home(), args.project, args.worktree), args.action))
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"Cannot inspect private worktree state: {exc}")
