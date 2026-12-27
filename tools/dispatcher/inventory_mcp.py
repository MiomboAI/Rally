"""Edit one declared MCP registration. Only metadata leaves the worker."""
from __future__ import annotations

from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
import stat

from . import mailbox, sync_local as local


_LIMIT = 1024 * 1024
_ERRORS = (OSError, ValueError, TypeError, ArithmeticError, RuntimeError, ImportError)


def digest(value: dict) -> str:
    """Worker-private ownership evidence for one server, independent of its siblings."""
    return local.fingerprint(value)


def _read(home, path, *, registry=False):
    with local.directory(home, path.parent) as parent:
        info = os.fstat(parent)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError()
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        except FileNotFoundError:
            if registry:
                return None
            raise
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _LIMIT
                    or info.st_uid != os.geteuid() or info.st_mode & 0o022
                    or registry and not info.st_mode & stat.S_IWUSR):
                raise ValueError()
            data = stream.read(_LIMIT + 1)
            if len(data) != info.st_size:
                raise ValueError()
            return data.decode("utf-8")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError()
    return obj


def _number(text):
    # Do not round unrelated numeric settings on a JSON rewrite.
    value = float(text)
    exact = Decimal(text)
    if not exact.is_finite() or exact != Decimal(str(value)):
        raise ValueError()
    return value


def _parse(text, suffix, table):
    if suffix == ".json":
        obj = json.loads(text, object_pairs_hook=_unique, parse_float=_number, parse_constant=_number)
    else:
        import tomllib
        obj = tomllib.loads(text)
    if not isinstance(obj, dict) or not isinstance(obj.get(table, {}), dict):
        raise ValueError()
    return obj


def _server(entry):
    if (not isinstance(entry, dict) or entry.get("enabled", True) is not True
            or entry.get("disabled", False) is not False
            or len({"command", "url"} & entry.keys()) != 1):
        raise ValueError()
    endpoint = entry.get("command", entry.get("url"))
    args = entry.get("args", [])
    if (not isinstance(endpoint, str) or not endpoint.strip() or "\0" in endpoint
            or not isinstance(args, list) or any(not isinstance(arg, str) or "\0" in arg for arg in args)):
        raise ValueError()
    for key in ("env", "headers", "http_headers"):
        values = entry.get(key, {})
        if (not isinstance(values, dict) or any(not k or "\0" in k or not isinstance(v, str)
                                                or "\0" in v for k, v in values.items())):
            raise ValueError()
    return entry


def _literal(value):
    """TOML literals for the JSON-compatible subset used in a server definition."""
    if isinstance(value, dict):
        return "{" + ", ".join(_literal(k) + " = " + _literal(v) for k, v in sorted(value.items())) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_literal(v) for v in value) + "]"
    return json.dumps(value, allow_nan=False, ensure_ascii=False)


def _block(table, name, entry):
    if entry is None:
        return ""
    header = "\n[" + _literal(table) + "." + _literal(name) + "]\n"
    return header + "".join(_literal(k) + " = " + _literal(v) + "\n" for k, v in sorted(entry.items()))


def _render(suffix, text, data, table, name, entry):
    servers = dict(data.get(table, {}))
    old = servers.pop(name, None)
    if entry is not None:
        servers[name] = entry
    expected = {**data, table: servers}
    if suffix == ".json":
        result = json.dumps(expected, ensure_ascii=False, allow_nan=False) + "\n"
    else:
        before = _block(table, name, old)
        after = _block(table, name, entry)
        if before and text.count(before) != 1:
            raise ValueError()
        result = text.replace(before, after, 1) if before else text + after
    if len(result.encode()) > _LIMIT:
        raise ValueError()
    # In particular, never consume a comment, dotted key or nested TOML section.
    parsed = _parse(result, suffix, table)
    if not servers and table not in parsed:
        del expected[table]
    if parsed != expected:
        raise ValueError()
    return result


def _plan(home, registry, table, source, name, owned):
    local.identifier(table)
    local.server_name(name)
    target, catalog = local.relative(registry), local.relative(source)
    if (home.resolve(strict=True) != home or target == catalog or target.suffix not in (".json", ".toml")
            or target.suffix != catalog.suffix):
        raise ValueError()
    source_text = _read(home, catalog)
    definitions = _parse(source_text, catalog.suffix, table)
    if set(definitions) != {table}:
        raise ValueError()
    wanted = _server(definitions[table].get(name))
    text = _read(home, target, registry=True)
    data = {} if text is None else _parse(text, target.suffix, table)
    servers = data.get(table, {})
    desired = digest(wanted)
    current = digest(servers[name]) if name in servers else ""
    if not current:
        state, actions, note = "missing", ["install"], "Registration absent."
    elif not owned:
        state, actions, note = "unmanaged", [], "Existing registration belongs to the operator."
    elif current != owned:
        state, actions, note = "modified", [], "Registration changed outside Rally."
    elif current == desired:
        state, actions, note = "installed", ["uninstall"], "Registration matches the catalog."
    else:
        state, actions, note = "outdated", ["update", "uninstall"], "Catalog definition changed."
    changes = {}
    for action in actions:
        entry = None if action == "uninstall" else wanted
        changes[action] = _render(target.suffix, text or "", data, table, name, entry)
    # Bind only the selected definition. A batch may modify its siblings in sequence.
    token = local.fingerprint(["mcp", registry, table, source, name, owned, current, desired])
    row = dict(state=state, actions=actions, note=note, token=token)
    return row, current, desired, changes, text, source_text


def describe(home: Path, registry: str, table: str, source: str, name: str,
             owned: str | None) -> tuple[dict, str]:
    """Return public metadata and a separate, worker-only digest."""
    try:
        row, current, *_ = _plan(home, registry, table, source, name, owned)
        return row, current
    except _ERRORS:
        return dict(state="blocked", actions=[], token="",
                    note="Check local MCP catalog and registry format, paths and permissions."), ""


def apply(home: Path, registry: str, table: str, source: str, name: str, owned: str | None,
          action: str, token: str) -> str | None:
    """Called under the inventory writer lock. Never apply a cached file image."""
    try:
        row, _, desired, changes, original, source_text = _plan(home, registry, table, source, name, owned)
        if action not in changes or row["token"] != token:
            raise ValueError()
        target = local.relative(registry)
        with local.directory(home, target.parent) as parent:
            staged = ".rally-mcp-" + secrets.token_hex(16)
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(changes[action].encode())
                    stream.flush()
                    os.fsync(fd)
                # Recheck entire files for concurrent edits, including unrelated settings.
                if (_read(home, local.relative(source)) != source_text
                        or _read(home, target, registry=True) != original):
                    raise ValueError()
                with local.directory(home, target.parent) as check:
                    if not os.path.samestat(os.fstat(parent), os.fstat(check)):
                        raise ValueError()
                if original is None:
                    mailbox._rename_new(parent, staged, target.name)
                else:
                    os.replace(staged, target.name, src_dir_fd=parent, dst_dir_fd=parent)
            except BaseException:
                os.unlink(staged, dir_fd=parent)
                raise
            os.fsync(parent)
            if _read(home, target, registry=True) != changes[action]:
                raise ValueError()
        return None if action == "uninstall" else desired
    except _ERRORS:
        raise ValueError("MCP registration unavailable or changed. Refresh inventory.") from None
