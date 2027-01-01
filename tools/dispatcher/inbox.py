"""Private sender index. Queries never deliver pending work or open private artifacts."""
from __future__ import annotations

import base64
import hashlib
import json
import uuid

from . import activity, client, intake, mailbox, mesh

TOPICS = ("question", "review", "changes", "possibly_stalled", "held", "failed", "completed")
TITLES = ("Needs an answer", "Review ready", "Changes ready", "Possibly stalled", "Held", "Failed", "Completed")
FINISHED = ("failed", "succeeded")


def arguments(sub):
    cmd = sub.add_parser("inbox", allow_abbrev=False,
                         help="show this sender's results, questions and completed work")
    cmd.add_argument("--project", help="only this project")
    cmd.add_argument("--target", help="only this worker")
    view = cmd.add_mutually_exclusive_group()
    view.add_argument("--active", action="store_true", help="only sessions still running")
    view.add_argument("--ack", metavar="TASK_ID", help="archive one finished item on this sender")
    view.add_argument("--archived", action="store_true", help="show items acknowledged on this sender")
    cmd.add_argument("--before", help="continue with the returned cursor")
    cmd.add_argument("--human", action="store_true", help="show next commands")


def _entry(row):
    if not isinstance(row.get("job_id"), str) or not mailbox.KEY.fullmatch(row["job_id"]):
        return None
    state, marker = row["state"], activity.public(row)
    topic = marker.get("signal")
    if topic not in activity.READY:
        if marker.get("state") == "possibly_stalled":
            topic = "possibly_stalled"
        elif state in ("held", "failed", "succeeded"):
            topic = "completed" if state == "succeeded" else state
        else:
            return None
    item = {field: row[field] for field in ("id", "job_id", "generation", "project", "created", "state")}
    item.update(topic=topic)
    if topic in ("question", "changes") and row.get("revision") not in (None, "initial"):
        item["revision"] = row["revision"]
    return item


def page(store, config, source, context, body, observations):
    """Only this endpoint adds original request keys, after device and context checks."""
    before, project = body.get("before"), body.get("project")
    active = body.get("active", False)
    if (set(body) - {"action", "before", "project", "active"} or type(active) is not bool
            or before is not None and (type(before) is not int or not 0 < before < 2**63)
            or project is not None and (not isinstance(project, str) or not mailbox.SLUG.fullmatch(project))):
        raise ValueError("invalid inbox query")
    # Skip quiet pages, but bound the work even with years of ineligible history.
    for _ in range(mesh.HISTORY_PAGES):
        listing = intake.view(store, recipient=(source, context, config), project=project,
                              before=before, observations=observations, active_only=active)
        items = [item for row in listing["tasks"] if (item := _entry(row))]
        before = listing["before"]
        if items or before is None:
            break
    return dict(version=1, items=items, before=before)


def _checked(row, name, project):
    topic, state = row["topic"], row["state"]
    if (topic not in TOPICS or state not in ("running", "succeeded", "held", "failed")
            or topic == "completed" and state != "succeeded"
            or topic in ("question", "possibly_stalled") and state != "running"
            or topic in ("review", "changes") and state not in ("running", "succeeded")
            or topic in ("held", "failed") and state != topic
            or not mailbox.KEY.fullmatch(row["id"]) or not mailbox.KEY.fullmatch(row["job_id"])
            or not mailbox.SLUG.fullmatch(row["project"]) or project and project != row["project"]
            or type(row["generation"]) is not int or not 1 <= row["generation"] < 2**31
            or type(row["created"]) not in (int, float) or not 0 < row["created"] < 2**53):
        raise ValueError("invalid inbox entry")
    item = {k: row[k] for k in ("id", "job_id", "project", "generation", "created", "state", "topic")}
    if topic in ("question", "changes") and "revision" in row:
        if not mailbox.KEY.fullmatch(row["revision"]):
            raise ValueError("invalid revision")
        item["revision"] = row["revision"]
    return dict(item, worker=name)


def _marker(network, item):
    # A different worker, sender device or attempt must never inherit a dismissal.
    worker = item["worker"]
    identity = [network.name, network.members[network.name], worker, network.members[worker],
                item["project"], item["job_id"], item["id"], item["generation"], item["state"], item["topic"]]
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest() + ".seen"


def _archived(fd, network, item):
    if item["state"] not in FINISHED:
        return False
    try:
        return mailbox.read(fd, _marker(network, item), 16) is True
    except (OSError, ValueError):
        # A missing or damaged marker cannot hide work.
        return False


def _acknowledge(network, home, context, names, project, task):
    if not isinstance(task, str) or not mailbox.KEY.fullmatch(task):
        raise ValueError("expected a task ID from rally inbox")
    # Status returns the original job ID only to its sender in the right project context.
    key = uuid.uuid4().hex
    query = dict(request=key, project=context, body=dict(action="status", task=task))
    reports = network.gather(query, cursors=dict.fromkeys(names))
    matches = [(n, r) for n, r in reports.items() if isinstance(r.get("task"), dict) and r["task"].get("id") == task]
    if len(matches) != 1:
        raise ValueError("cannot confirm one worker for this task, check rally inbox or specify --target")
    name, reply = matches[0]
    row = reply["task"]
    if (reply.get("request") != key or reply.get("destination") != name or "error" in reply
            or reply.get("pending") or reply.get("unreachable") or reply.get("redirect")
            or row.get("source") != network.name or row.get("machine") != name
            or row.get("state") not in FINISHED or row.get("draining") is not False
            or type(row.get("finished")) not in (float, int) or not 0 < row["finished"] < 2**53):
        raise ValueError("only the original sender can acknowledge a finished, fully exited task")
    entry = _entry(dict(row, job_id=reply.get("job_id")))
    if entry is None:
        raise ValueError("confirm this task on its original sender and in its original project context")
    item = _checked(entry, name, project)
    with mailbox.directory(home, context, create=True) as fd:
        try:
            mailbox.publish(fd, _marker(network, item), True, 16)
        except FileExistsError:
            if not _archived(fd, network, item):
                raise ValueError("invalid inbox acknowledgement") from None
    return dict(version=1, sender=network.name, worker=name, archived=task, generation=item["generation"], ready=True)


def inspect(network, home, *, project=None, target=None, before=None, active=False, ack=None, archived=False):
    if active and archived:
        raise ValueError("active sessions cannot be archived")
    if target is not None and target not in network.workers:
        raise ValueError("choose an enrolled worker for the inbox")
    if project is not None and not mailbox.SLUG.fullmatch(project):
        raise ValueError("expected a project name")
    context = mailbox.local_project(home)
    names = [target] if target else sorted(network.workers)
    if not names:
        raise ValueError("no workers enrolled")
    if ack is not None:
        if before is not None or active or archived:
            raise ValueError("--ack takes one task ID and cannot be combined with a view or cursor")
        return _acknowledge(network, home, context, names, project, ack)
    filters = dict(view="archived" if archived else "inbox", sender=network.name, device=network.members[network.name],
                   context=context, project=project, target=target, active=active)
    cursors = client.history_positions(network, filters, before) if before else dict.fromkeys(names)
    if cursors.keys() - set(names):
        raise ValueError("invalid inbox cursor")
    body = dict(action="inbox")
    if project:
        body["project"] = project
    if active:
        body["active"] = True
    key = uuid.uuid4().hex
    query = dict(request=key, project=context, body=body)
    items, missing, more = [], {}, {}
    reports = network.gather(query, cursors=cursors)
    for name, last in cursors.items():
        reply = reports.get(name) or {}
        try:
            if (not isinstance(reply, dict) or reply.get("request") != key or reply.get("destination") != name
                    or reply.get("pending") or "error" in reply or reply.get("unreachable")
                    or type(reply.get("version")) is not int or reply["version"] != 1
                    or not isinstance(reply.get("items"), list) or len(reply["items"]) > intake.PAGE):
                raise ValueError("unconfirmed worker")
            position = reply["before"]
            if position is not None and (type(position) is not int or not 0 < position < (last or 2**63)):
                raise ValueError("invalid inbox position")
            batch = [_checked(row, name, project) for row in reply["items"]]
            if (len({item["id"] for item in batch}) != len(batch)
                    or active and any(item["state"] != "running" for item in batch)):
                raise ValueError("inconsistent inbox page")
        except mesh.ERRORS:
            offline = isinstance(reply, dict) and reply.get("unreachable")
            missing[name] = "worker unavailable" if offline else "inbox unsupported or unconfirmed"
            if last is not None:
                more[name] = last
            continue
        if position is not None:
            more[name] = position
        items.extend(batch)
    cursor = None
    if more:
        raw = json.dumps([client.history_scope(network, filters), more], separators=(",", ":")).encode()
        cursor = base64.urlsafe_b64encode(raw).decode()
    if items and not active:
        try:
            with mailbox.directory(home, context) as fd:
                items = [i for i in items if _archived(fd, network, i) == archived]
        except FileNotFoundError:
            if archived:
                items = []
    items.sort(key=lambda r: (TOPICS.index(r["topic"]), -r["created"], r["id"]))
    return dict(version=1, sender=network.name, items=items, before=cursor, unavailable=missing, ready=not missing)


def command(row):
    task, topic = row["id"], row["topic"]
    if topic == "review":
        return f"rally result {task}"
    if topic in ("question", "changes"):
        revision = " --revision " + row["revision"] if "revision" in row else ""
        return (f"rally changes {task} --target {row['worker']} --order {row['job_id']} "
                f"--generation {row['generation']}" + revision)
    return f"rally status {task} --human"


def render(result):
    from . import cli_views
    if "archived" in result:
        return f"Archived {result['archived']} on this sender. Find it with rally inbox --archived --human."
    rows = [(TITLES[TOPICS.index(i["topic"])], i["worker"], i["project"], command(i)) for i in result["items"]]
    lines = cli_views._table(("INBOX", "WORKER", "PROJECT", "NEXT"), rows) if rows else ["No items on this page."]
    for name, detail in result["unavailable"].items():
        lines.append(f"Unavailable  {name}  {detail}")
    if result["before"]:
        lines.append("Continue with the same options and --before " + result["before"])
    return "\n".join(lines)
