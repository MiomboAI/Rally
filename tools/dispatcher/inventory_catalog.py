"""Resolve a logical selection against the destination's private library."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import sys

from . import inventory_discovery as discovery, inventory_links, inventory_mcp
from .sync_local import fingerprint, relative

KINDS = ("skill", "mcp", "capability")
ACTIONS = ("install", "update", "uninstall")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){0,3}(?:-[A-Za-z0-9.-]+)?")
_KEY = os.urandom(32)


def identity(row):
    return row["kind"], row["harness"], row["name"]


def validate(row):
    kind, harness, name = identity(row)
    if kind not in KINDS or not all(isinstance(v, str) for v in (name, harness)):
        raise ValueError("invalid selection")
    if kind == "capability":
        if harness:
            raise ValueError("expected machine capability")
    else:
        discovery.display_name(harness)
    discovery.display_name(name, server=kind == "mcp")


def _entry(raw):
    if not isinstance(raw, dict) or set(raw) - {"kind", "harness", "name", "source", "version"}:
        raise ValueError("invalid inventory entry")
    item = dict({"harness": ""}, **raw)
    validate(item)
    kind, harness, name = identity(item)
    source = relative(item["source"])
    if not source.is_relative_to(".local/share/rally-library") or len(source.parts) < 4:
        raise ValueError("expected a staged local source")
    if "version" in item and (len(item["version"]) > 48 or not VERSION.fullmatch(item["version"])):
        raise ValueError("invalid version")
    if kind == "skill":
        item["target"] = discovery.SKILL_ROOTS[harness]
    elif kind == "mcp":
        item["target"], item["table"] = discovery.MCP_ROOTS[harness]
    else:
        if source.name != name:
            raise ValueError("tool name mismatch")
        item["target"] = ".local/bin"
    return item


def _local_skills(home, node):
    """Reuse unambiguous, locally declared skill sources across harnesses."""
    sources = {}
    for view in node.get("sync", {}).values():
        roots = view.get("skills", [])
        for root in roots if isinstance(roots, list) else [roots]:
            for name, source in root["entries"].items():
                try:
                    discovery.display_name(name)
                    relative(source)
                except (ValueError, TypeError):
                    continue
                sources.setdefault(name, set()).add(source)
    unique = {}
    for name, paths in sources.items():
        if len(paths) != 1:
            continue
        source = next(iter(paths))
        try:
            inventory_links.source_info(home, dict(kind="skill", source=source))
        except (OSError, ValueError, RuntimeError):
            continue  # An observed skill need not qualify as a library source.
        unique[name] = source
    launcher = Path(node.get("launcher", ""))
    if launcher.parent.parent == home / ".local/share/rally-tools/releases":
        source = launcher.parent / "tools/skills/rally"
        if (source / "SKILL.md").is_file():
            unique["rally"] = str(source.relative_to(home))
    for harness, target in discovery.SKILL_ROOTS.items():
        folder = home / target
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        for name, source in unique.items():
            yield dict(kind="skill", name=name, harness=harness, target=target, source=source)


def staged(home):
    """Read explicit private overrides before offering bundled defaults."""
    path = home / ".local/state/rally/inventory-catalog.json"
    result = {}
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or path.resolve() != path or info.st_mode & 0o077 or info.st_size > 256 * 1024):
            raise ValueError("unsafe catalog")
        raw = json.loads(path.read_bytes())
        if not isinstance(raw, list) or len(raw) > 512:
            raise ValueError("expected a bounded catalog")
        for entry in raw:
            item = _entry(entry)
            if identity(item) in result:
                raise ValueError("duplicate inventory entry")
            result[identity(item)] = item
    return result


def entries(home, node):
    result = staged(home)
    for item in _local_skills(home, node):
        if len(result) >= discovery.MAX_ROWS:
            break
        result.setdefault(identity(item), item)
    return result


def baseline(item, node):
    # Optional removals must never trigger an automatic reinstall.
    for view in node.get("sync", {}).values():
        if item["kind"] == "skill":
            roots = view["skills"]
            for root in roots if isinstance(roots, list) else [roots]:
                if root["directory"] == item["target"] and item["name"] in root["entries"]:
                    return True
        elif item["kind"] == "mcp":
            spec = view["mcp"]
            if spec["registry"] == item["target"] and item["name"] in spec["names"]:
                return True
    return False


def _args(home, item, owned):
    return home, item["target"], item["table"], item["source"], item["name"], owned


def describe(home, node, item, owned):
    if baseline(item, node):
        return None
    if item["kind"] == "mcp":
        for view in node.get("sync", {}).values():
            spec = view.get("mcp", {})
            if (spec.get("registry") == item["target"] and spec.get("names")
                    and not (home / item["target"]).exists()):
                return dict(state="attention", actions=[], note="Restore the required registry first.")
        row, _ = inventory_mcp.describe(*_args(home, item, owned))
        states = {"installed": "registered", "outdated": "update", "unmanaged": "registered",
                  "modified": "attention", "blocked": "attention"}
        row["state"] = states.get(row["state"], row["state"])
    else:
        row = inventory_links.describe(home, item, owned)
    if sys.platform == "darwin" or node.get("os") == "Darwin":
        row["actions"] = ["install"] if item["kind"] == "skill" and "install" in row["actions"] else []
        if not row["actions"]:
            row["note"] += " Protected on this machine."
    return row


def ticket(item, row):
    raw = fingerprint([item, row["token"], row["actions"]])
    return hmac.new(_KEY, raw.encode(), hashlib.sha256).hexdigest()


def overlay(home, node, rows, owners):
    table = {identity(row): row for row in rows}
    for key, item in entries(home, node).items():
        owned = owners.get((item["target"], item["name"]))
        if not owned and key in table and table[key]["state"] != "missing" and item["kind"] == "skill":
            continue
        try:
            data = describe(home, node, item, owned)
            if data is None:
                continue
            if key in table and not owned and not data["actions"] and table[key]["state"] != "missing":
                continue
            row = dict(kind=key[0], harness=key[1], name=key[2], state=data["state"],
                       note=data["note"], actions=data["actions"])
            if row["actions"]:
                row["token"] = ticket(item, data)
            if "version" in item and data["state"] == "registered":
                row["version"] = item["version"]
            table[key] = row
        except (OSError, KeyError, ValueError, RuntimeError, TypeError):
            table[key] = dict(kind=key[0], harness=key[1], name=key[2], state="attention",
                              note="Check the local library source and harness directory.")
    return list(table.values())


def change(home, node, selection, owners):
    item = entries(home, node)[identity(selection)]
    target, name = item["target"], item["name"]
    owned = owners.get((target, name))
    row = describe(home, node, item, owned)
    action = selection["action"]
    if (not row or action not in row["actions"]
            or not hmac.compare_digest(ticket(item, row), selection["token"])):
        raise ValueError("registration changed")
    if item["kind"] == "mcp":
        digest = inventory_mcp.apply(*_args(home, item, owned), action, row["token"])
    else:
        digest = inventory_links.apply(home, item, owned, action, row["token"])
    note = "Removal verified." if digest is None else "Registration verified. Use a new session to check discovery."
    return target, name, digest, note
