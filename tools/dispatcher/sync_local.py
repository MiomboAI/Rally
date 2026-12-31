"""Local registration inventory. No configuration values cross the worker boundary."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
import unicodedata


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def identifier(name):
    """Strict slug for names that become path components or config tables."""
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", name):
        raise ValueError("invalid registration name")
    return name


def server_name(name):
    """Validate an MCP server name.

    Server names are registry keys, never path components, so legitimate
    display names may contain spaces, punctuation and non-ASCII letters.
    Reject anything that could traverse a path, break the ``server/<name>``
    report format, or inject control, invisible or bidirectional text into
    reports and logs.
    """
    if (not isinstance(name, str) or not 1 <= len(name) <= 128
            or name != name.strip() or name in (".", "..")
            or "/" in name or "\\" in name
            or any(unicodedata.category(char).startswith("C") for char in name)):
        raise ValueError("invalid server name")
    return name


def relative(value):
    path = Path(value)
    if not path.parts or path.is_absolute() or ".." in path.parts or str(path) != value:
        raise ValueError("expected a normalized home-relative path")
    return path


class UntrustedDirectory(ValueError):
    """A local directory cannot protect a registration against other writers."""


@contextmanager
def directory(home, relative_path, *, trusted=False):
    """Resolve one component at a time. Never write through a symlinked parent."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    def check(handle):
        if trusted:
            info = os.fstat(handle)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise UntrustedDirectory("untrusted destination")

    fd = os.open(home, flags)
    try:
        check(fd)
        for component in relative_path.parts:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            check(fd)
        yield fd
    finally:
        os.close(fd)


def read_registry(path, table):
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 1024 * 1024:
        raise ValueError("invalid registry")
    if path.suffix == ".toml":
        import tomllib
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    elif path.suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        raise ValueError("unknown registry format")
    if not isinstance(data, dict) or not isinstance(data.get(table, {}), dict):
        raise ValueError("invalid server table")
    return data


def _optional_entries(home):
    """Missing or unreadable receipts grant no exceptions to the required view."""
    import sqlite3
    from . import inventory_store

    try:
        return inventory_store.owners(home)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        return {}


def _optional_skill(home, fd, name, owned):
    """Verify the exact installed link and its current local skill marker."""
    from . import inventory_links

    try:
        digest, source = inventory_links.inspect_link(fd, name)
        if digest != owned or not source:
            return False
        item = dict(kind="skill", source=str(Path(source).relative_to(home)))
        inventory_links.source_info(home, item)
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def _optional_server(server, owned):
    from . import inventory_mcp

    try:
        return isinstance(server, dict) and inventory_mcp.digest(server) == owned
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False


def skills(home, spec, issues, missing, prefix, optional):
    """Inspect declared containers only. Unrecognized children remain visible for review."""
    target = relative(spec["directory"])
    entries, metadata = spec["entries"], spec.get("metadata", [])
    if target.name != "skills" or not isinstance(entries, dict) or not isinstance(metadata, list):
        raise ValueError("expected a skills directory and entry map")
    leaves = set(entries) | set(metadata)
    if len(leaves) != len(entries) + len(metadata):
        raise ValueError("duplicate skill or metadata")
    expected = {target: set()}
    for name in leaves:
        path = relative(name)
        parent = target
        for component in path.parts[:-1]:
            identifier(component.removeprefix("."))
            expected[parent].add(component)
            parent /= component
            expected.setdefault(parent, set())
        if name in entries:
            identifier(path.name)
        expected[parent].add(path.name)
    for parent, names in expected.items():
        if str(parent.relative_to(target)) in leaves:
            raise ValueError("registration overlaps a container")
        with directory(home, parent) as fd:
            actual = set(os.listdir(fd))
            for item in sorted(actual - names):
                owned = optional.get((str(parent), item))
                if owned and _optional_skill(home, fd, item, owned):
                    continue
                issues.append("unexpected " + prefix + str((parent / item).relative_to(target)))
            for item in sorted(names):
                child = parent / item
                name = str(child.relative_to(target))
                if name in metadata:
                    mode = (home / child).lstat().st_mode
                    if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                        raise ValueError("invalid metadata")
                elif name in entries:
                    action = prefix + name
                    source = home / relative(entries[name])
                    if (source.resolve(strict=True) != source
                            or not stat.S_ISREG((source / "SKILL.md").lstat().st_mode)):
                        raise ValueError("invalid skill source")
                    if item not in actual:
                        missing[action] = (child, source)
                    elif (home / child).resolve() != source:
                        issues.append("conflict " + action)


def mcp(home, spec, issues, missing, optional):
    target = relative(spec["registry"])
    table = identifier(spec["table"])
    names = spec["names"]
    if (not target.name.endswith((".json", ".toml")) or str(target.parent) not in (".",) and not target.parent.parts
            or not isinstance(names, list) or len({server_name(n) for n in names}) != len(names)):
        raise ValueError("invalid registry declaration")
    expected = {}
    if names:
        source = home / relative(spec["source"])
        if (source.resolve(strict=True) != source
                or source.name.rsplit(".", 1)[-1] != target.name.rsplit(".", 1)[-1]):
            raise ValueError("invalid server source")
        data = read_registry(source, table)
        if set(data) != {table} or set(data[table]) != set(names):
            raise ValueError("source must contain only declared servers")
        expected = data[table]
        for server in expected.values():
            if (not isinstance(server, dict) or server.get("enabled", True) is not True
                    or server.get("disabled", False) is not False
                    or not any(isinstance(server.get(k), str) and server[k].strip() for k in ("command", "url"))):
                raise ValueError("expected an active server definition")
    with directory(home, target.parent) as fd:
        if target.name not in os.listdir(fd):
            if names:
                missing["mcp"] = (target, source)
            return
        path = home / target
        if path.is_symlink():
            if not names or path.resolve() != source:
                issues.append("conflict mcp")
                return
            path = source
        actual = read_registry(path, table).get(table, {})
        for name in sorted(set(expected) | set(actual)):
            # Declared names are already validated; an undeclared registry
            # key is untrusted text and must not reach reports verbatim
            # unless it passes the same validation.
            try:
                label = server_name(name)
            except ValueError:
                label = "<invalid name>"
            if name not in expected:
                owned = optional.get((str(target), name))
                if owned and label == name and _optional_server(actual[name], owned):
                    continue
                issues.append("unexpected server/" + label)
            elif name not in actual:
                issues.append("missing in shared registry server/" + label)
            elif actual[name] != expected[name]:
                issues.append("conflict server/" + label)


def inventory(home, declarations):
    """Report additions separately. Invalid or overlapping views cannot authorize a write."""
    reports, plans, owners = {}, {}, {}
    optional = _optional_entries(home) if declarations else {}
    for harness, view in declarations.items():
        issues, missing = [], {}
        reports[harness] = dict(at=time.time(), declaration=fingerprint(view), issues=issues, missing=[])
        try:
            identifier(harness)
            if set(view) != {"skills", "mcp"}:
                raise ValueError("incomplete harness view")
            roots = view["skills"] if isinstance(view["skills"], list) else [view["skills"]]
            if not roots or len({spec["directory"] for spec in roots}) != len(roots):
                raise ValueError("missing or duplicate skill root")
            paths = [(s["directory"], s) for s in roots] + [(view["mcp"]["registry"], view["mcp"])]
            for path, spec in paths:
                other, existing = owners.setdefault(relative(path), (harness, spec))
                if spec != existing:
                    issues.append("conflicting declarations")
                    reports[other]["issues"].append("conflicting declarations")
            for index, spec in enumerate(roots):
                prefix = "skill/" if len(roots) == 1 else f"skill/{index}/"
                skills(home, spec, issues, missing, prefix, optional)
            mcp(home, view["mcp"], issues, missing, optional)
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, ImportError):
            issues.append("invalid declaration, source or registration")
        reports[harness]["missing"] = sorted(missing)
        plans[harness] = missing
    return reports, plans


def inspect(home, declarations):
    return inventory(home, declarations)[0]


def repair(home, declarations, actions):
    """Recompute the approved subset immediately before create-if-absent operations."""
    reports, plans = inventory(home, declarations)
    linked = {}
    for harness, approved in actions.items():
        if reports[harness]["issues"]:
            continue
        for action in approved:
            if action not in plans[harness]:
                continue
            target, source = plans[harness][action]
            if target.name == "rally":
                from . import bundled_skill
                recorded = bundled_skill.add_missing(home, harness, target, source)
                if recorded is not None:
                    if recorded:
                        linked.setdefault(harness, []).append(action)
                    continue
            with directory(home, target.parent) as fd:
                try:
                    os.symlink(source, target.name, dir_fd=fd)
                except FileExistsError:
                    continue  # A concurrent change is adjudicated by the following independent probe.
                linked.setdefault(harness, []).append(action)
    return {"linked": linked}
