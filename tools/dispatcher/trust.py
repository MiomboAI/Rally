"""Pre-seed interactive harness folder trust for one authorized workspace.

A fresh linked checkout otherwise stops an unattended lane at the harness
trust dialog (Codex: Enter accepts; Claude Code: Down+Enter, because
"No, exit" is preselected). The dispatcher has already authorized this exact
workspace, branch and harness before worker preparation, so preparation
records that same decision in the harness's own user-level trust store
before launch. This grants nothing else: sandbox mode, permission mode,
approval policy and every other setting stay exactly as configured.

Stores, as written by the harnesses themselves when an operator accepts:
- codex: ``[projects."<path>"] trust_level = "trusted"`` in
  ``~/.codex/config.toml``. Codex resolves a linked worktree's trust through
  its primary repository root, so both the workspace and that root (when
  the ``.git`` file names one) are seeded.
- claude-code: ``projects["<path>"].hasTrustDialogAccepted = true`` in
  ``~/.claude.json`` (or ``$CLAUDE_CONFIG_DIR/.claude.json``).
- pi: no folder-trust dialog is known; seeding is an explicit no-op.

An explicit operator ``untrusted`` decision is never overridden, and a
malformed store is refused untouched rather than rewritten. Writes are
locked, atomic, mode-preserving and idempotent.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11 desktop probes still import us.
    tomllib = None

HARNESSES = ("codex", "claude-code", "pi")


@contextmanager
def _locked(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _replace(path, text):
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _primary_root(workspace):
    """Primary repository root named by a linked checkout's .git file."""
    try:
        line = (workspace / ".git").read_text().strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = Path(line[len("gitdir:"):].strip())
    if not gitdir.is_absolute():
        gitdir = (workspace / gitdir).resolve()
    # <primary>/.git/worktrees/<name> -> <primary>; anything else (a plain
    # repository or --separate-git-dir) has no distinct primary root.
    if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
        primary = gitdir.parent.parent.parent
        if primary != workspace and primary.is_dir():
            return primary
    return None


def _toml_string(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _codex_levels(text):
    """Map project path -> trust_level, or None when TOML cannot be parsed."""
    if tomllib is None:
        return None
    try:
        data = tomllib.loads(text)
    except ValueError:
        raise ValueError("malformed codex config, refusing to seed trust")
    projects = data.get("projects", {})
    if not isinstance(projects, dict):
        raise ValueError("malformed codex projects table, refusing to seed trust")
    levels = {}
    for path, entry in projects.items():
        if isinstance(entry, dict) and "trust_level" in entry:
            levels[path] = entry["trust_level"]
        else:
            levels[path] = None
    return levels


def _seed_codex(home, paths):
    config = home / ".codex" / "config.toml"
    seeded = []
    with _locked(home / ".codex" / ".fh-trust.lock"), _locked(home / ".codex" / ".rally-trust.lock"):
        text = config.read_text() if config.exists() else ""
        levels = _codex_levels(text)
        for path in paths:
            header = "[projects." + _toml_string(str(path)) + "]"
            literal = "[projects.'" + str(path) + "']"
            level = levels.get(str(path)) if levels is not None else None
            present = levels is not None and str(path) in levels
            if levels is None:
                # Textual fallback: find this section and its trust_level.
                section = None
                for candidate in re.finditer(
                        r"^\[projects\.(?:\"((?:[^\"\\]|\\.)*)\"|'([^']*)')\]\s*$",
                        text, re.M):
                    found = candidate.group(1) or candidate.group(2)
                    if found.replace('\\"', '"').replace("\\\\", "\\") == str(path):
                        section = candidate
                        break
                if section is not None:
                    rest = text[section.end():]
                    following = re.search(r"^\[", rest, re.M)
                    body = rest[:following.start()] if following else rest
                    found_level = re.search(
                        r'^\s*trust_level\s*=\s*"([^"]*)"', body, re.M)
                    level = found_level.group(1) if found_level else None
                    present = True
            if level == "trusted":
                continue
            if level is not None:
                raise ValueError(
                    "workspace explicitly marked %r by the operator, "
                    "refusing to override trust: %s" % (level, path))
            if present:
                # Section exists without trust_level: insert under its header.
                for candidate in (header, literal):
                    if candidate in text:
                        text = text.replace(
                            candidate, candidate + '\ntrust_level = "trusted"', 1)
                        break
                else:
                    raise ValueError(
                        "cannot locate codex project section to seed trust: %s" % path)
            else:
                if text and not text.endswith("\n"):
                    text += "\n"
                text += header + '\ntrust_level = "trusted"\n'
            seeded.append(str(path))
            if levels is not None:
                levels[str(path)] = "trusted"
        if seeded:
            _codex_levels(text)  # Never publish a config we broke.
            _replace(config, text)
    return seeded


def _seed_claude(home, paths, environ):
    config_dir = environ.get("CLAUDE_CONFIG_DIR")
    config = Path(config_dir) / ".claude.json" if config_dir else home / ".claude.json"
    if not config.is_absolute():
        raise ValueError("CLAUDE_CONFIG_DIR must be absolute to seed trust")
    seeded = []
    with _locked(config.with_name(config.name + ".fh-trust.lock")), \
            _locked(config.with_name(config.name + ".rally-trust.lock")):
        if config.exists():
            try:
                data = json.loads(config.read_text())
            except ValueError:
                raise ValueError("malformed claude config, refusing to seed trust")
        else:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("malformed claude config, refusing to seed trust")
        projects = data.setdefault("projects", {})
        if not isinstance(projects, dict):
            raise ValueError("malformed claude projects, refusing to seed trust")
        for path in paths:
            entry = projects.setdefault(str(path), {})
            if not isinstance(entry, dict):
                raise ValueError("malformed claude project entry, refusing to seed trust")
            if entry.get("hasTrustDialogAccepted") is not True:
                entry["hasTrustDialogAccepted"] = True
                seeded.append(str(path))
        if seeded:
            _replace(config, json.dumps(data, indent=2) + "\n")
    return seeded


def seed(home, harness, workspace, environ=None, *, logical=None):
    """Record folder trust for workspace in harness's user store.

    Returns evidence naming every trusted path and which were newly seeded.
    Raises ValueError on an unknown harness, a malformed store, or an
    explicit operator distrust decision.
    """
    if harness not in HARNESSES:
        raise ValueError("unknown harness for trust seeding: %r" % (harness,))
    workspace = Path(workspace)
    if (not workspace.is_absolute() or str(workspace) != str(workspace).strip()
            or any(c in str(workspace) for c in ("\n", "\r", "\0"))):
        raise ValueError("trust seeding requires a clean absolute workspace path")
    if harness == "pi":
        return dict(harness=harness, mechanism="none-known",
                    trusted=[str(workspace)], seeded=[])
    paths = [workspace]
    if logical is not None and Path(logical) != workspace:
        if Path(logical).resolve(strict=True) != workspace:
            raise ValueError("workspace alias changed before trust preparation")
        paths.append(Path(logical))
    if harness == "codex":
        primary = _primary_root(workspace)
        if primary is not None:
            paths.append(primary)
        seeded = _seed_codex(Path(home), paths)
        mechanism = "codex-config-toml"
    else:
        seeded = _seed_claude(Path(home), paths, os.environ if environ is None else environ)
        mechanism = "claude-json"
    return dict(harness=harness, mechanism=mechanism,
                trusted=[str(p) for p in paths], seeded=seeded)
