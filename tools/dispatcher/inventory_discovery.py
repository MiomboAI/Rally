"""Bounded local evidence. Never invoke tools or return configuration values."""
from __future__ import annotations

from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
import time

from . import observations, sync, sync_local


SKILL_ROOTS = {
    "shared": ".agents/skills", "codex": ".codex/skills", "claude-code": ".claude/skills",
    "gemini": ".gemini/skills", "kimi": ".kimi/skills", "antigravity": ".gemini/antigravity/skills",
    "pi": ".pi/agent/skills", "agy": ".gemini/antigravity-cli/skills",
}
MCP_ROOTS = {
    "codex": (".codex/config.toml", "mcp_servers"),
    "claude-code": (".claude.json", "mcpServers"),
    "gemini": (".gemini/settings.json", "mcpServers"),
    "kimi": (".kimi/mcp.json", "mcpServers"),
    "antigravity": (".gemini/antigravity/mcp_config.json", "mcpServers"),
}
COMMON = ("docker", "python3", "make", "node", "rustc", "ffmpeg", "shellcheck", "tmux", "git",
          "java", "adb", "nvidia-smi")

MAX_ROWS = 1200
MAX_ROOTS = 32
MAX_BYTES = 1024 * 1024
_ERRORS = (OSError, ValueError, TypeError, KeyError, ImportError, RecursionError, OverflowError)


def _path(value):
    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError("invalid path")
    path = sync_local.relative(value)
    if len(path.parts) > 16:
        raise ValueError("excessive depth")
    return path


def display_name(name, *, server=False):
    if server:
        sync_local.server_name(name)
        if not all(c.isalnum() or c in " -_.+():&" for c in name):
            raise ValueError("unsafe display name")
    else:
        sync_local.identifier(name)
    if re.search(r"(?i)^(?:sk-|gh[pousr]_|xox[baprs]-)|[a-z0-9]{40,}", name):
        raise ValueError("sensitive display name")
    return name


def _leaf(home, path, source=None):
    """Permit one local registration link, never a linked parent or another hop."""
    with sync_local.directory(home, path.parent) as fd:
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISLNK(info.st_mode):
            return path
        link = Path(os.readlink(path.name, dir_fd=fd))
    # Only normalize initial parent hops, never collapse a possibly linked directory.
    base = home / path.parent
    parts = link.parts
    while parts and parts[0] == "..":
        if base == home:
            raise ValueError("registration leaves home")
        base, parts = base.parent, parts[1:]
    target = base.joinpath(*parts).relative_to(home)
    if source is not None and target != _path(source):
        raise ValueError("registry link does not match declaration")
    return _path(str(target))


def _skill_path(home, path):
    """Follow local directory aliases for discovery only, checking every hop."""
    parts, base, hops = list(path.parts), Path(), 0
    while parts:
        child = base / parts.pop(0)
        location = _leaf(home, child)
        if child == location:
            base = child
            continue
        hops += 1
        if hops > 8 or len(parts) + len(location.parts) > 32:
            raise ValueError("too many links")
        parts[:0] = location.parts
        base = Path()
    return base


def _registry(home, path, table, source):
    suffix = path.suffix
    if suffix not in (".toml", ".json"):
        raise ValueError("unknown registry")
    path = _leaf(home, path, source)
    with sync_local.directory(home, path.parent) as fd:
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
            raise ValueError("unsafe registry")
        handle = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            if not os.path.samestat(info, os.fstat(handle)):
                raise ValueError("registry changed")
            body = stream.read(MAX_BYTES + 1)
    if len(body) != info.st_size:
        raise ValueError("registry changed")
    if suffix == ".toml":
        import tomllib
        data = tomllib.loads(body.decode("utf-8"))
    else:
        data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get(table, {}), dict):
        raise ValueError("invalid registry")
    return data.get(table, {})


class _Discovery:
    def __init__(self, home):
        self.home = home
        self.rows = {}
        self.partial = False

    def bounded(self, values, limit=MAX_ROWS):
        for index, item in enumerate(islice(values, limit + 1)):
            if index == limit:
                self.partial = True
                break
            yield item

    def add(self, kind, name, harness, state, note, version=None):
        key = (kind, harness, name)
        if key not in self.rows and len(self.rows) >= MAX_ROWS:
            self.partial = True
            return
        row = dict(kind=kind, name=name, harness=harness, state=state, note=note)
        if version:
            row["version"] = version
        if key in self.rows and self.rows[key]["state"] != state:
            row.update(state="attention", note="Conflicting registrations")
        self.rows[key] = row

    def capabilities(self, node, sample):
        declared = node.get("capabilities", {})
        observed = sample.get("capabilities", {})
        versions = sample.get("harness_versions", {})
        fresh = sync.fresh(sample.get("at"), time.time(), node.get("ttl", 90), desk_local=True)
        if not all(isinstance(group, dict) for group in (declared, observed, versions)):
            raise ValueError("invalid capability evidence")
        for name in self.bounded(declared):
            try:
                display_name(name)
            except ValueError:
                self.partial = True
                continue
            if not fresh or type(observed.get(name)) is not bool:
                self.add("capability", name, "", "unknown", "No recent executable check")
            elif not observed[name]:
                self.add("capability", name, "", "missing", "Executable not found")
            else:
                value = versions.get(name)
                match = isinstance(value, str) and re.fullmatch(
                    r"(?:[A-Za-z][A-Za-z0-9._+-]* )?v?([0-9]{1,6}(?:\.[0-9]{1,6}){1,2})(?: [^\r\n]+)?", value[:120])
                self.add("capability", name, "", "detected", "Executable found", match and match[1])
        common = COMMON + (("xcodebuild",) if node.get("os") == "Darwin" else ())
        for name, found in observations.capabilities({k: k for k in common if k not in declared}).items():
            if found:
                self.add("capability", name, "", "detected", "Executable found on PATH")
            elif node.get("os"):
                self.add("capability", name, "", "missing", "Executable not found on PATH")

    def skills(self, harness, root, entries):
        # Inspect immediate children, built-ins and specific declared leaves only.
        candidates = {}
        for entry in self.bounded(entries):
            try:
                path = _path(entry)
                candidates[path] = display_name(path.name)
            except _ERRORS:
                self.partial = True
        declared = set(candidates)
        for parent in (Path(), Path(".system")):
            try:
                location = _skill_path(self.home, root / parent)
                with sync_local.directory(self.home, location) as fd, os.scandir(fd) as children:
                    for item in self.bounded(children):
                        if item.name.startswith(".") or not (item.is_dir(follow_symlinks=False) or item.is_symlink()):
                            continue
                        try:
                            candidates[parent / item.name] = display_name(item.name)
                        except ValueError:
                            self.partial = True
            except FileNotFoundError:
                continue
            except _ERRORS:
                self.partial = True
        for path, name in candidates.items():
            try:
                location = _skill_path(self.home, root / path)
                with sync_local.directory(self.home, location) as fd:
                    marker = os.stat("SKILL.md", dir_fd=fd, follow_symlinks=False)
                    if not stat.S_ISREG(marker.st_mode):
                        raise ValueError("invalid skill marker")
            except FileNotFoundError:
                if path in declared:
                    self.add("skill", name, harness, "missing", "Skill registration not found")
            except _ERRORS:
                self.partial = True
                if path in declared:
                    self.add("skill", name, harness, "unknown", "Cannot inspect skill")
            else:
                self.add("skill", name, harness, "detected", "Skill file found")

    def servers(self, harness, path, table, spec):
        names = spec.get("names", [])
        if not isinstance(names, list):
            raise ValueError("invalid declaration")
        missing = "missing"
        try:
            servers = _registry(self.home, path, table, spec.get("source"))
        except FileNotFoundError:
            servers = {}
        except _ERRORS:
            servers, missing = {}, "unknown"
            self.partial = True
        for name in self.bounded(names):
            if isinstance(name, str) and name in servers:
                continue
            try:
                display_name(name, server=True)
            except ValueError:
                self.partial = True
                continue
            self.add("mcp", name, harness, missing,
                     "Cannot inspect registry" if missing == "unknown" else "Server registration not found")
        for name in self.bounded(servers):
            try:
                display_name(name, server=True)
            except ValueError:
                self.partial = True
                continue
            details = servers[name]
            if isinstance(details, dict) and (details.get("enabled") is False or details.get("disabled") is True):
                self.add("mcp", name, harness, "disabled", "Disabled in registry")
            elif isinstance(details, dict) and any(isinstance(details.get(k), str) and details[k].strip()
                                                   for k in ("command", "url", "httpUrl")):
                self.add("mcp", name, harness, "registered", "Registered locally")
            else:
                self.add("mcp", name, harness, "attention", "Unrecognized registration")

    def registrations(self, views):
        skills = {(h, Path(p)): {} for h, p in SKILL_ROOTS.items()}
        servers = {(h, Path(p), key): {} for h, (p, key) in MCP_ROOTS.items()}
        if not isinstance(views, dict):
            self.partial = True
            views = {}
        for harness in self.bounded(views, MAX_ROOTS):
            try:
                display_name(harness)
                view = views[harness]
                if not isinstance(view, dict):
                    raise ValueError("invalid declaration")
                roots = view.get("skills", [])
                for root in self.bounded(roots if isinstance(roots, list) else [roots], MAX_ROOTS):
                    if len(skills) >= MAX_ROOTS:
                        self.partial = True
                        break
                    if not isinstance(root, dict) or not isinstance(root.get("entries", {}), dict):
                        raise ValueError("invalid skill declaration")
                    path = _path(root["directory"])
                    skills.pop(("shared", path), None)
                    skills[harness, path] = root.get("entries", {})
                if "mcp" in view:
                    spec = view["mcp"]
                    key = display_name(spec["table"])
                    servers[harness, _path(spec["registry"]), key] = spec
            except _ERRORS:
                self.partial = True
        for (harness, path), entries in skills.items():
            self.skills(harness, path, entries)
        for (harness, path, table), spec in servers.items():
            try:
                self.servers(harness, path, table, spec)
            except _ERRORS:
                self.partial = True


def discover(home: Path, node, sample) -> tuple[list[dict], str]:
    """Collect observations and checked gaps, never raw probe output."""
    inventory = _Discovery(home)
    try:
        inventory.capabilities(node, sample if isinstance(sample, dict) else {})
    except _ERRORS:
        inventory.partial = True
    inventory.registrations(node.get("sync", {}))
    return ([inventory.rows[key] for key in sorted(inventory.rows)],
            "Some inventory entries could not be inspected or exceeded local limits" if inventory.partial else "")
