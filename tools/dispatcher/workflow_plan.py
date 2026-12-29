"""Private sender-side plans. A step gets exactly one durable submission key."""
from __future__ import annotations

import base64
import json
import re
import uuid

from . import change_set, mailbox, orders, packets

STEP = re.compile(r"[a-z][a-z0-9-]{0,31}")
DIGEST = re.compile(r"[0-9a-f]{64}")
LIMIT = 128 * 1024
SETTINGS = ("harness", "model", "effort", "fast")
REQUIRED = {"version", "source", "project", "repo", "base_commit", "steps", *SETTINGS}


class InputTooLarge(ValueError):
    """The immutable prerequisites cannot fit in one private transfer."""


def require(condition, message="invalid workflow plan"):
    if not condition:
        raise ValueError(message)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def fresh():
    return uuid.uuid4().hex


def order(plan, flow, step, *, resume=None):
    fields = {k: plan[k] for k in ("project", "repo", "target", *SETTINGS) if k in plan}
    kind = step["kind"]
    fields.update(kind=kind, task=step["task"], persistent=True, workflow=flow)
    if kind == "coding":
        fields.update(scope="worktree", capture_changes=True, base_commit=plan["base_commit"])
    else:
        fields.update(scope="read-only", base_commit=plan["base_commit"])
    if resume:
        fields.update(resume)
    orders.validate(fields)
    return fields


def validate(plan, flow):
    require(matches(mailbox.KEY, flow), "invalid workflow ID")
    require(isinstance(plan, dict) and REQUIRED <= plan.keys() <= REQUIRED | {"target", "continue_from"}
            and type(plan["version"]) is int and plan["version"] == 1
            and matches(mailbox.SLUG, plan["source"])
            and matches(change_set.OID, plan["base_commit"])
            and isinstance(plan["steps"], list) and 1 <= len(plan["steps"]) <= 8)
    seen = set()
    for item in plan["steps"]:
        require(isinstance(item, dict) and {"id", "kind", "task"} <= item.keys() <= {"id", "kind", "task", "after"}
                and matches(STEP, item["id"]) and item["id"] not in seen and item["kind"] in ("coding", "review"))
        deps = item.get("after", [])
        require(isinstance(deps, list) and all(matches(STEP, k) for k in deps)
                and len(set(deps)) == len(deps) and set(deps) <= seen,
                "dependencies must be distinct earlier steps")
        require(item["kind"] == "coding" or deps, "a reviewer needs verified input")
        order(plan, flow, item)
        seen.add(item["id"])
    if "continue_from" in plan:
        source = plan["continue_from"]
        require(isinstance(source, dict) and set(source) in ({"workflow", "step", "digest"},
                                                           {"workflow", "step", "digest", "live"})
                and type(source.get("live", False)) is bool
                and matches(mailbox.KEY, source["workflow"]) and source["workflow"] != flow
                and matches(STEP, source["step"]) and matches(DIGEST, source["digest"])
                and sum(s["kind"] == "coding" for s in plan["steps"]) == 1 and "target" not in plan,
                "a continuation requires one task and a specific earlier snapshot")
    require(len(json.dumps(plan, allow_nan=False).encode()) <= mailbox.MAX_REQUEST - 4096,
            "workflow exceeds the private order limit")


def same(fd, name, value, limit=LIMIT):
    try:
        mailbox.publish(fd, name, value, limit)
    except FileExistsError:
        require(change_set.digest(mailbox.read(fd, name, limit)) == change_set.digest(value),
                "the saved workflow record changed")


def read(fd, flow, network, context, digest=None):
    require(matches(mailbox.KEY, flow))
    data = mailbox.read(fd, flow + ".workflow", LIMIT)
    plan = data["plan"]
    validate(plan, flow)
    require(data["workflow"] == flow and data["digest"] == change_set.digest(plan)
            and (digest is None or digest == data["digest"]) and data["context"] == context
            and plan["source"] == network.name and network.members[network.name] == data["device"],
            "unexpected workflow, initiator or approval")
    keys = data["keys"]
    require(keys.keys() == {x["id"] for x in plan["steps"]} and all(matches(mailbox.KEY, k) for k in keys.values())
            and len(set(keys.values())) == len(keys))
    return data


def create(fd, flow, plan, network, context, resume):
    digest = change_set.digest(plan)
    value = dict(workflow=flow, plan=plan, digest=digest, context=context, resume=resume,
                 device=network.members[network.name], keys={s["id"]: fresh() for s in plan["steps"]})
    try:
        mailbox.publish(fd, flow + ".workflow", value, LIMIT)
    except FileExistsError:
        pass
    return read(fd, flow, network, context, digest)


def frozen(fd, key):
    row = mailbox.read(fd, key + ".snapshot", change_set.MAX_ENVELOPE + LIMIT)
    require(change_set.digest(row["changes"]) == row["digest"], "corrupt private snapshot")
    return row


def attach(fd, keys, step, fields, finished):
    """Only verified diffs and reports travel to dependent tasks. No checkout or conversation history."""
    entries = {}
    size = 0
    for name in step["after"]:
        before = finished[name]
        if before["kind"] == "coding":
            record = frozen(fd, keys[name])
            require(record["digest"] == before["digest"])
            value = record["changes"]
            require(value["dirty"] is False and value["base"] == before["base"])
            blocks = {"changes.diff": value["diff"], "report.json": json.dumps({
                field: value[field] for field in ("base", "head", "summary", "tests")
            }, sort_keys=True)}
            if step["kind"] == "coding":
                # A patch alone cannot represent binary files. The integrator
                # also receives the exact committed file manifest as data.
                blocks["files.json"] = json.dumps(value["files"], separators=(",", ":"))
        else:
            blocks = {"review.md": before["review"]}
        for path, text in blocks.items():
            data = text.encode()
            size += len(data)
            if size > packets.LIMIT:
                raise InputTooLarge("combined inputs exceed the private transfer limit")
            entries[f"{name}/{path}"] = base64.b64encode(data).decode()
    # The receiver reads the installed directory back in sorted path order.
    # Hash and persist the exact same bytes regardless of dependency order.
    entries = dict(sorted(entries.items()))
    encoded = json.dumps(entries, separators=(",", ":")).encode()
    packets.unpack(encoded)
    same(fd, keys[step["id"]] + ".bundle", entries, packets.WIRE_LIMIT)
    fields.update(parent_task=finished[step["after"][0]]["task"], input_digest=packets.digest(encoded))
    orders.validate(fields)
