"""Start or reconcile an explicitly approved plan on the initiating peer."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import sys

from . import change_set, coding, mailbox, mesh, preflight, workflow_batch, workflow_step
from . import workflow_plan as plans
from .workflow_plan import fresh, matches, require

STOP = {"failed", "cancelled", "skipped"}


def arguments(parser):
    actions = parser.add_subparsers(dest="operation", required=True)
    for action, help_text in (
        ("preview", "check placement without sharing task text or saving a plan"),
        ("start", "save an approved JSON plan from stdin and submit independent steps"),
        ("advance", "recover the same orders and send any newly eligible steps"),
        ("answer", "reply to a pending question using JSON from stdin"),
        ("changes", "retrieve one frozen private snapshot by step ID"),
    ):
        item = actions.add_parser(action, help=help_text, allow_abbrev=False)
        item.add_argument("flow", metavar="WORKFLOW_ID")
        if action in ("changes", "answer"):
            item.add_argument("step", metavar="STEP_ID")
        if action not in ("preview", "start"):
            item.add_argument("--plan-digest", help="require this exact approved plan digest")


def _resume(network, home, context, plan):
    if "continue_from" not in plan:
        return None
    source = plan["continue_from"]
    with mailbox.directory(home, context) as fd:
        prior = plans.read(fd, source["workflow"], network, context)
        require(all(plan[k] == prior["plan"][k] for k in ("project", "repo", "base_commit", *plans.SETTINGS))
                and source["step"] in prior["keys"], "follow-up settings must match the original order")
        key = prior["keys"][source["step"]]
        origin = (prior.get("resume") or {}).get("origin", key)
        require(matches(mailbox.KEY, origin))
        fields = mailbox.read(fd, origin + ".order", mailbox.MAX_REQUEST)
        require(fields.pop("action") == "submit" and (origin != key or fields["workflow"] == source["workflow"]))
        return workflow_step.continuation(fd, network, home, context, fields, key, origin, source)


def preview(network, home, flow, plan, context):
    resume = _resume(network, home, context, plan)
    checks = {}
    if resume and "origin" in resume:
        checks["coding"] = dict(ready=resume["waiting"], worker=resume["worker"], selection="session",
                                reason_codes=[] if resume["waiting"] else ["feedback_closed"])
    reports = []
    roots = [s["id"] for s in plan["steps"] if not s.get("after")]
    batch = None
    for step in plan["steps"]:
        if step["kind"] not in checks:
            order = plans.order(plan, flow, step, resume=resume if step["kind"] == "coding" else None)
            evidence = {}
            report = preflight.inspect(network, home, fresh(), order, evidence=evidence)
            if step["kind"] == "coding" and not resume and len(roots) > 1:
                # Independent roots share placement labels, never prompts.
                from . import batch_plan
                batch = batch_plan.compare({key: (order, report, evidence) for key in roots})
            target = report["target"]
            row = report["workers"].get(target, {})
            codes = row.get("reason_codes", [])
            if not target:
                codes = sorted({code for w in report["workers"].values() for code in w["reason_codes"]})
            checks[step["kind"]] = dict(ready=report["ready"], worker=target,
                                         selection=report["selection"], reason_codes=codes)
            if row.get("provider_wait"):
                checks[step["kind"]]["provider_wait"] = row["provider_wait"]
        reports.append(dict(id=step["id"], kind=step["kind"], **checks[step["kind"]]))
    result = dict(workflow=flow, digest=change_set.digest(plan), source=network.name, steps=reports)
    if batch:
        result["advisory_plan"] = batch
        for step in reports:
            proposed = batch["jobs"].get(step["id"])
            if not proposed or not step["ready"]:
                continue
            step.update(worker=proposed["worker"], selection="batch")
            if not proposed["worker"]:
                # Each step was eligible by itself, but they cannot all use
                # the same last slot. This never binds the eventual order.
                codes = {c for values in proposed["blocked"].values() for c in values}
                step.update(ready=False, reason_codes=[
                    "probe" if "inconsistent_or_expired" in codes else "batch_capacity"])
    return result


def advance(fd, network, home, data, *, batch=None):
    plan, keys = data["plan"], data["keys"]
    finished = {}

    def run(step):
        key = keys[step["id"]]
        try:
            resume = data["resume"] if step["kind"] == "coding" else None
            live = resume if resume and "origin" in resume else None
            fields = plans.order(plan, data["workflow"], step, resume=None if live else resume)
            if step.get("after"):
                plans.attach(fd, keys, step, fields, finished)
            result = workflow_step.advance(fd, network, home, data["context"], key, fields, live=live, batch=batch)
            return dict(result, kind=step["kind"])
        except plans.InputTooLarge:
            return dict(state="failed", reason_codes=["input_too_large"])
        except (AttributeError, *mesh.ERRORS):
            # Missing evidence is never permission to choose a fresh order.
            return dict(state="unconfirmed", reason_codes=["verification"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        while len(finished) < len(keys):
            next_steps = {}
            for step in plan["steps"]:
                name = step["id"]
                if name in finished or not set(step.get("after", [])) <= finished.keys():
                    continue
                deps = [finished[k] for k in step.get("after", [])]
                if any(row["state"] in STOP or row.get("dirty") for row in deps):
                    finished[name] = dict(state="skipped", reason_codes=["dependency"])
                elif any(row["state"] != "ready" for row in deps):
                    finished[name] = dict(state="waiting")
                else:
                    next_steps[name] = pool.submit(run, step)
            for name, future in next_steps.items():
                finished[name] = future.result()
    rows = [dict(finished[step["id"]], id=step["id"], kind=step["kind"]) for step in plan["steps"]]
    return dict(workflow=data["workflow"], digest=data["digest"], source=network.name, steps=rows)


def dispatch(network, home, operation, flow, *, step=None, plan_digest=None, payload=None):
    context = mailbox.local_project(home)
    require(matches(mailbox.KEY, flow) and operation in ("start", "preview", "advance", "changes", "answer"))
    if operation in ("preview", "start"):
        plans.validate(payload, flow)
        require(network.name == payload["source"] and (not context or context == payload["project"]),
                "unexpected workflow origin")
        if operation == "preview":
            return preview(network, home, flow, payload, context)
        plan_digest = change_set.digest(payload)
    with mailbox.directory(home, context, create=operation == "start") as fd:
        try:
            data = plans.read(fd, flow, network, context, plan_digest)
        except FileNotFoundError:
            if operation != "start":
                raise ValueError("no matching local workflow") from None
            resume = _resume(network, home, context, payload)
            data = plans.create(fd, flow, payload, network, context, resume)
        if operation in ("start", "advance"):
            with workflow_batch.start(fd, data) as batch:
                return advance(fd, network, home, data, batch=batch)
        require(matches(plans.STEP, step) and step in data["keys"], "unknown step")
        key = data["keys"][step]
        reply = dict(workflow=flow, plan_digest=data["digest"], source=network.name, step=step)
        if operation == "changes":
            return dict(reply, **plans.frozen(fd, key))
        require(isinstance(payload, dict) and payload.keys() == {
            "task", "worker", "generation", "question", "digest", "answer"
        })
        body = {k: v for k, v in payload.items() if k != "worker"}
        if "origin" in (data.get("resume") or {}):
            require(step == data["plan"]["steps"][0]["id"])
            key = data["resume"]["origin"]
            body["revision"] = flow
        result = coding.send(network, home, fresh(), dict(body, target=payload["worker"], order=key, action="answer"))
        return dict(reply, answered=result["answered"], digest=result["digest"])


def cli(network, home, args):
    fields = {k: v for k, v in args.items() if k != "action"}
    if fields["operation"] in ("start", "preview", "answer"):
        raw = sys.stdin.buffer.read(mailbox.MAX_REQUEST + 1)
        require(0 < len(raw) <= mailbox.MAX_REQUEST, "expected a bounded JSON document on stdin")
        fields["payload"] = json.loads(raw)
    return dispatch(network, home, **fields)
