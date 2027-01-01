"""Inspect one release across workers without sending orders or installing anything."""
from __future__ import annotations

import json
from pathlib import Path
import uuid

from . import cli_views, glm, inventory_discovery, mailbox, mesh, provider_wait, setup_cli, verify_local


def arguments(sub):
    for name, help_text in (("verify", "check worker releases, registrations and meter health"),
                            ("pressure", "compare workload delays, stalls, peaks and memory failures"),
                            ("reconcile", "preview receipt-owned skill and MCP updates")):
        cmd = sub.add_parser(name, allow_abbrev=False, help=help_text)
        scope = cmd.add_mutually_exclusive_group(required=True)
        scope.add_argument("--fleet", action="store_true", help="include every roster member")
        scope.add_argument("--target", help="inspect just this machine")
        cmd.add_argument("--human", action="store_true", help="print a readable summary")
        if name == "verify":
            scope.add_argument("--workers", action="store_true", help="verify only enrolled receivers")
            cmd.add_argument("--revision", help="expected full revision (defaults to this CLI)")
        elif name == "reconcile":
            cmd.add_argument("--apply", metavar="PLAN", help="apply this preview on one --target")


def targets(network, target):
    if target is not None and target not in network.members:
        raise ValueError("unknown roster member")
    return [target] if target else sorted(network.members)


def gather(network, names, **options):
    # Earlier workers reject extra inventory options without touching the order ledger.
    key = uuid.uuid4().hex
    message = dict(request=key, project="", body=dict(action="inventory", **options))
    replies = network.gather(message, cursors=dict.fromkeys(names))
    for name in names:
        row = replies.get(name) or {}
        if name not in network.workers:
            yield name, "initiator-only", {}
        elif row.get("unreachable") or not row:
            yield name, "unreachable", {}
        elif row.get("request") != key or row.get("destination") != name:
            yield name, "unconfirmed", {}
        elif "inventory_error" in row:
            yield name, "denied-or-unsupported", {}
        else:
            yield name, "", row


def _revision(value):
    return value if isinstance(value, str) and verify_local.REVISION.fullmatch(value) else None


def _field(value, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValueError("invalid verification field")
    return value


def _worker(reply, expected, bundled):
    """Recompute the verdict from the requested revision and bounded, allowlisted evidence."""
    evidence = reply["verification"]
    versions = {k: _revision(evidence[k]) for k in ("cli", "receiver", "launcher")}
    aligned = all(v == expected for v in versions.values())
    match = bool(bundled and evidence["bundled"] == bundled)
    probe = _field(evidence["probe"], ("fresh", "stale", "unknown", "failed"))
    links, meters, declarations = [], [], []
    for key in ("links", "meters", "declarations"):
        if not isinstance(evidence[key], list) or len(evidence[key]) > inventory_discovery.MAX_ROWS:
            raise ValueError("invalid verification list")
    for item in evidence["links"]:
        target = _field(item["target"], ("release", "custom", "unknown"))
        content = _field(item["content"], ("missing", "differs", "unknown", "matches"))
        ownership = _field(item["ownership"], ("changed", "owned", "external", "unknown"))
        revision = _revision(item.get("revision"))
        unsafe = item.get("unsafe_directory", False)
        if type(unsafe) is not bool:
            raise ValueError("invalid directory evidence")
        ok = (target == "release" and revision == expected and content == "matches" and match
              and ownership in ("owned", "external") and not unsafe)
        links.append(dict(harness=inventory_discovery.display_name(item["harness"]), target=target,
                          content=content, revision=revision, ownership=ownership, ok=ok,
                          declared=item["declared"] is True))
        if unsafe:
            links[-1]["unsafe_directory"] = True
    for item in evidence["declarations"]:
        declarations.append(dict(harness=inventory_discovery.display_name(item["harness"]),
                                 current=item["current"] is True, matches=item["matches"] is True))
    for item in evidence["meters"]:
        state = _field(item["state"], ("measured", "exhausted", *provider_wait.CAUSES))
        reading = dict(harness=inventory_discovery.display_name(item["harness"]), state=state)
        if reading["harness"] == glm.HARNESS and item.get("collector") == "glm":
            reading["collector"] = "glm"
        meters.append(reading)
    ok = (aligned and match and evidence["complete"] is True and probe == "fresh"
          and all(r["ok"] for r in links) and all(r["current"] and r["matches"] for r in declarations)
          and bool(meters) and all(r["state"] in ("measured", "exhausted") for r in meters))
    return dict(state="verified" if ok else "attention", **versions, release_ok=aligned, bundle_ok=match,
                probe=probe, declarations=declarations, links=links, meters=meters,
                complete=evidence["complete"] is True)


def inspect(network, home, *, target=None, revision=None, workers=False):
    sender = _revision(setup_cli.version())
    expected = sender if revision is None else _revision(revision)
    if not expected:
        raise ValueError("supply --revision with 40 lowercase hexadecimal digits")
    # Read the skill included with this verifying CLI. Never accept a worker's own
    # checksum alone as evidence of the expected contents.
    bundled = None
    if sender == expected:
        bundled = verify_local.marker(Path(__file__).resolve().parents[1], Path("skills/rally"))
    rows = {}
    names = sorted(network.workers) if workers else targets(network, target)
    if not names:
        raise ValueError("no workers enrolled for verification")
    for name, status, reply in gather(network, names, verify=1):
        if status == "initiator-only":
            if name == network.name:
                cli = verify_local.sender_revision(home)
                rows[name] = dict(state="sender-verified" if sender == cli == expected else "attention", cli=cli)
            else:
                rows[name] = dict(state="sender-unchecked")
        elif status:
            rows[name] = dict(state=status)
        else:
            try:
                rows[name] = _worker(reply, expected, bundled)
            except (AttributeError, *mesh.ERRORS):
                rows[name] = dict(state="unconfirmed")
    unchecked = [n for n, row in rows.items() if row["state"] == "sender-unchecked"]
    scope = "workers" if workers else "target" if target else "fleet"
    return dict(scope=scope, revision=expected, sender=sender, reference_available=bool(bundled), machines=rows,
                unchecked=unchecked, ready=all(r["state"] in ("verified", "sender-verified") for r in rows.values()))


def _meter_labels(meters):
    """Distinguish a known collector from a sibling without revealing a roster key."""
    has_glm = any(m.get("collector") == "glm" and m["harness"] == glm.HARNESS for m in meters)
    for item in meters:
        label = item["harness"]
        if has_glm and label == glm.HARNESS:
            label = f"{label} ({glm.MODEL})" if item.get("collector") == "glm" else f"other {label} pool"
        yield f"{label} {item['state']}"


def render(result):
    rows, details = [], []
    if result.get("scope") == "workers":
        details.append("Worker check only. Verify sender-only installations on their own devices.")
    for name, row in result["machines"].items():
        if row["state"] == "sender-unchecked":
            details.append(f"{name}  On that peer run rally verify --target {name} --human.")
        if row["state"] == "attention" and "receiver" not in row and not row.get("cli"):
            details.append(f"{name}  Check the installed CLI pin. On shared desktops use "
                           "tools/install.py --sender-root with a dedicated private directory.")
        if row["state"] == "denied-or-unsupported":
            details.append(f"{name}  Check the receiver release and its read-only verify_hosts permission.")
        versions = [(row.get(k) or "")[:9] or "-" for k in ("cli", "receiver", "launcher")]
        meters = ", ".join(_meter_labels(row.get("meters", [])))
        rows.append((name, row["state"], *versions, row.get("probe"), meters))
        if row.get("bundle_ok") is False:
            details.append(f"{name}  Bundled skill could not be verified against this CLI.")
        if row.get("complete") is False:
            details.append(f"{name}  Registration checks incomplete.")
        for r in row.get("declarations", []):
            if not (r["current"] and r["matches"]):
                details.append(f"{name}  {r['harness']}  Check the declaration and last probe.")
        for r in row.get("links", []):
            if not r["ok"]:
                revision = (r["revision"] or r["target"])[:9]
                details.append(f"{name}  {r['harness']}  Rally skill {revision}  {r['content']}  {r['ownership']}")
                if r.get("unsafe_directory"):
                    details.append(f"{name}  {r['harness']}  Check ownership and group or public write access "
                                   "on the skill directory and its parents.")
                if r["target"] == "release" and r["content"] == "matches":
                    details.append(f"{name}  The Linux worker owner can preview with rally repair skills --human.")
    headings = ("MACHINE", "STATE", "CLI", "RECEIVER", "LAUNCHER", "PROBE", "METERS")
    return "\n".join([f"Expected  {result['revision']}", *cli_views._table(headings, rows), *details])


def run(network, home, *, action, human, target, fleet, **options):
    if mailbox.local_project(home):
        raise ValueError("run inventory commands outside a project sandbox")
    if action == "pressure":
        from . import pressure
        result = pressure.history(network, target)
        view = pressure.render
    elif action == "reconcile":
        from . import reconcile
        result = reconcile.run(network, target=target, **options)
        view = reconcile.render
    else:
        result = inspect(network, home, target=target, **options)
        view = render
    print(view(result) if human else json.dumps(result, indent=2))
    return int(not result["ready"])
