"""Preview a private capability index. Update only unchanged receipt-owned registrations."""
from __future__ import annotations

from collections import Counter
import re
import sys
import uuid

from . import cli_views, fleet_check, inventory_catalog as catalog, inventory_service, mesh, sync_local

STATES = {"registered", "detected", "update", "attention", "missing", "unknown", "disabled"}
OWNERS = {"baseline", "inventory", "external", "overlap", "unverified"}
LIMIT = 64


def audit(home, node, snapshot):
    """Attribute declared, staged and observed rows without exporting source paths."""
    required = set()
    conflicts = set()
    try:
        staged = catalog.staged(home)
        targets = {(r["kind"], r["target"], r["name"]) for r in staged.values()}
        for harness, view in node.get("sync", {}).items():
            roots = view["skills"]
            for spec in roots if isinstance(roots, list) else [roots]:
                for name in spec["entries"]:
                    key = ("skill", harness, name)
                    required.add(key)
                    if ("skill", spec["directory"], name) in targets:
                        conflicts.add(key)
            for name in view["mcp"]["names"]:
                key = ("mcp", harness, name)
                required.add(key)
                if ("mcp", view["mcp"]["registry"], name) in targets:
                    conflicts.add(key)
        for key, item in staged.items():
            if catalog.baseline(item, node):
                conflicts.add(key)
    except (AttributeError, *mesh.ERRORS):
        snapshot["problem"] = "Incomplete ownership evidence."
    rows = []
    for source in snapshot["rows"]:
        key = catalog.identity(source)
        authority = "external"
        if key in conflicts:
            authority = "overlap"
        elif key in required:
            authority = "baseline"
        elif "uninstall" in source.get("actions", ()):
            authority = "inventory"  # Catalog only offers removal when the receipt still matches.
        elif source["state"] in ("unknown", "attention", "missing", "update"):
            authority = "unverified"
        row = dict(kind=key[0], harness=key[1], name=key[2], owner=authority, state=source["state"])
        if "version" in source:
            row["version"] = source["version"]
        if (node.get("os") == "Linux" and sys.platform.startswith("linux") and authority == "inventory"
                and row["state"] == "update" and key[0] in ("skill", "mcp") and "update" in source["actions"]):
            row["token"] = source["token"]
        rows.append(row)
    return dict(rows=rows, os=node["os"], at=snapshot["at"], partial=bool(snapshot["problem"]))


def _plan(name, data):
    index, actions, review, seen = [], [], [], set()
    rows = data["rows"]
    if not isinstance(rows, list) or len(rows) > 2 * catalog.discovery.MAX_ROWS:
        raise ValueError("invalid registration count")
    for item in sorted(rows, key=catalog.identity):
        catalog.validate(item)
        key = catalog.identity(item)
        if key in seen or item["state"] not in STATES or item["owner"] not in OWNERS:
            raise ValueError("invalid registration metadata")
        seen.add(key)
        label = dict(kind=key[0], harness=key[1], name=key[2])
        row = dict(label, state=item["state"], owner=item["owner"])
        if "version" in item and isinstance(item["version"], str) and catalog.VERSION.fullmatch(item["version"]):
            row["version"] = item["version"][:48]
        index.append(row)
        if ("token" in item and data["os"] == "Linux" and key[0] in ("skill", "mcp")
                and item["owner"] == "inventory" and item["state"] == "update"):
            operation = dict(label, action="update", token=item["token"])
            inventory_service.validate(operation)
            actions.append(operation)
        elif (item["owner"] == "overlap" or row["state"] in ("attention", "update")
              or row["owner"] == "baseline" and row["state"] in ("missing", "unknown")):
            review.append(row)
    state = ("incomplete" if data.get("partial") is not False or len(actions) > LIMIT
             else "protected" if data["os"] != "Linux" else "preview" if actions else "unchanged")
    if state != "preview":
        actions = []
    result = dict(state=state, index=index, owners=dict(Counter(r["owner"] for r in index)),
                  review=review, updates=[{k: a[k] for k in ("kind", "harness", "name")} for a in actions])
    if actions:
        result["plan"] = sync_local.fingerprint([name, actions])
    return result, actions


def _read(network, names):
    for name, state, reply in fleet_check.gather(network, names, reconcile=1):
        if not state:
            try:
                row, actions = _plan(name, reply["inventory"])
                yield name, row, actions
                continue
            except (AttributeError, *mesh.ERRORS):
                state = "unconfirmed"
        yield name, dict(state=state), []


def _apply(network, name, row, actions):
    confirmed = 0
    for action in actions:
        key = uuid.uuid4().hex
        message = dict(request=key, project="", body=dict(action="inventory-change", selection=action))
        reply = network.query(name, message)
        if (reply.get("request") != key or reply.get("destination") != name
                or not isinstance(reply.get("result"), dict) or reply["result"].get("ok") is not True):
            break  # No blind retry of an interrupted change. Reread to see what took effect.
        confirmed += 1
    _, after, _ = next(_read(network, [name]))
    verified = {catalog.identity(r) for r in after.get("index", [])
                if r["owner"] == "inventory" and r["state"] == "registered"}
    ok = (confirmed == len(actions) and after["state"] in ("unchanged", "preview")
          and all(catalog.identity(a) in verified for a in actions))
    after.update(state="verified" if ok else "unconfirmed", requested=row["updates"], confirmed=confirmed)
    return after


def run(network, *, target=None, apply=None):
    if apply is not None and (not target or not re.fullmatch("[a-f0-9]{64}", apply)):
        raise ValueError("use --target and the 64-digit plan from its preview")
    machines = {}
    for name, row, actions in _read(network, fleet_check.targets(network, target)):
        if apply is not None:
            if not actions or row.get("plan") != apply:
                raise ValueError("plan changed or unavailable, preview again")
            row = _apply(network, name, row, actions)
        machines[name] = row
    ok = {"preview", "protected", "unchanged", "verified", "initiator-only"}
    return dict(ready=all(r["state"] in ok for r in machines.values()), machines=machines,
                applied=apply is not None, discovery="not-tested")


def render(result):
    rows, details = [], []
    for name, row in result["machines"].items():
        rows.append((name, row["state"], len(row.get("index", [])), len(row.get("updates", [])),
                     len(row.get("review", [])), row.get("confirmed")))
        for key in ("updates", "review"):
            for item in row.get(key, []):
                details.append(f"{name}  {key}  {item['harness']}  {item['kind']}  {item['name']}")
        if "plan" in row:
            details.append(f"rally reconcile --target {name} --apply {row['plan']}")
    headings = ("MACHINE", "STATE", "INDEXED", "UPDATES", "REVIEW", "CONFIRMED")
    return "\n".join([*cli_views._table(headings, rows), *details, "No session discovery was run."])
