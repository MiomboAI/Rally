"""One owner-confirmed task through the same preflight and durable outbox as the CLI."""
from __future__ import annotations

from pathlib import Path
import re
import threading
import time
import uuid

from . import cli_views, client, mailbox, mesh, orders, queue_reasons, sync
from .workspace import LINK_ONLY


OPTIONS = {"project", "repo", "harness", "target", "scope"}
PREVIEW_SECONDS = 300
MAX_PREVIEWS = 128
UNCONFIRMED = "Submission unconfirmed. Check the request ID on the dashboard host."
PROVIDER_MESSAGES = {
    "pool exhausted": "Provider quota exhausted. Check Machines for the reset time.",
    "pool capped": "Provider usage cap reached.",
    "pool window expired": "Waiting for a new provider quota reading.",
    "provider observation stale": "Waiting for a fresh provider reading.",
    "provider observation stale or in the future": "Waiting for a fresh provider reading.",
    "active login observation stale or in the future": "Waiting for a fresh login reading.",
    "active login changed during collection": "Login changed during collection. Waiting for a complete reading.",
    "active login or quota not verified, check rally collect":
        "Could not verify the active login or quota. Check rally collect on the worker.",
    "provider signed out in worker runtime": "The worker is signed out of the provider.",
}


def _reason(text):
    """Show capacity facts and remedies without forwarding arbitrary worker errors."""
    if isinstance(text, str):
        agent, _, reason = text.partition(" ")
        if agent in orders.ADAPTERS and reason in PROVIDER_MESSAGES:
            return PROVIDER_MESSAGES[reason]
        if text in PROVIDER_MESSAGES:
            return PROVIDER_MESSAGES[text]
    if text in ("project checkout unavailable", "no free provider slots", "worker probe stale or not yet complete",
                "no pool for the selected harness and model", "work kind unavailable"):
        return text
    if text == "multiple canonical clones, specify --repo":
        return "Multiple checkouts. Specify a repository."
    if text == LINK_ONLY:
        return "This checkout link has no write approval. Choose the current project and repository."
    if text == "canonical clone missing for project":
        return "Checkout missing. Check the project and repository or choose another worker."
    if isinstance(text, str) and text.partition(" ")[0] in orders.ADAPTERS:
        if hint := sync.registration_advice(text):
            return "Required registration unavailable. " + hint
    if text == "native worker cannot serve this workspace or mode":
        return "This worker needs a new worktree. Choose Allow edits or use another worker."
    if isinstance(text, str) and len(text) <= 160 and re.fullmatch(
            r"session limit \(\d+/\d+ worker slots occupied\)|one-minute load [\d.]+ must be below [\d.]+"
            r"|insufficient memory \(\d+ MiB spare, \d+ MiB requested\)|requested \d+ MiB exceeds worker limit of \d+ MiB",
            text):
        return text
    return "Not available. Check the worker in Machines."


def _worker(row, unreachable):
    if unreachable:
        result = dict(ready=False, reasons=["Worker unreachable."])
        if "reason_codes" in row:
            result.update(reason_codes=["offline"], guidance=queue_reasons.guidance(dict(reason_codes=["offline"])))
        return result
    reasons = list(dict.fromkeys(_reason(reason) for reason in row["reasons"]))
    if not row["ready"] and (detail := cli_views.provider_hint(row)):
        reasons = [detail, *(reason for reason in reasons if reason not in PROVIDER_MESSAGES.values())]
    result = dict(ready=row["ready"] is True, reasons=reasons)
    if "reason_codes" in row:
        result.update(reason_codes=queue_reasons.public_codes(row["reason_codes"]),
                      guidance=queue_reasons.guidance(row))
    if type(row.get("mib")) is int:
        result["mib"] = row["mib"]
    return result


class Dispatch:
    """Keep only short-lived placement options in memory. Never cache task briefs."""
    def __init__(self, views):
        self.views = views
        self.lock = threading.Lock()
        self.previews = {}

    def preview(self, data):
        if not isinstance(data, dict) or "project" not in data or data.keys() - OPTIONS:
            return 400, dict(error="Supply a project and placement options only.")
        options = {"scope": "read-only", **data}
        try:
            orders.validate(dict(options, task="preview"))
        except ValueError:
            return 400, dict(error="Check the project, repository, agent, worker and access.")
        network = mesh.Mesh(self.views.config, self.views.wait)
        if "target" in options and options["target"] not in network.workers:
            return 400, dict(error="Choose an enrolled worker.")
        source = network.name
        report = client.send(network, Path.home(), uuid.uuid4().hex, dict(options, action="preflight"))
        workers = {name: _worker(row, name in report["unavailable"])
                   for name, row in report["workers"].items() if name in network.workers}
        target = report["target"]
        harness, model = report["harness"], report["model"]
        if (target is not None and target not in workers
                or harness is not None and harness not in orders.ADAPTERS
                or model is not None and not orders.MODEL.fullmatch(model)):
            return 503, dict(error="Could not confirm the worker’s settings.")
        ready = report["ready"] is True and target in workers and workers[target]["ready"]
        result = dict(source=source, ready=ready, workers=workers, target=target,
                      harness=harness, model=model)
        if ready:
            # A browser can confirm only a preview issued by this dashboard. Automatic
            # placement stays automatic and runs again with fresh worker evidence.
            key = uuid.uuid4().hex
            with self.lock:
                if len(self.previews) >= MAX_PREVIEWS:
                    self.previews.pop(next(iter(self.previews)))
                self.previews[key] = (time.monotonic() + PREVIEW_SECONDS, source, options)
            result["request"] = key
        return 200, result

    def submit(self, data):
        if (not isinstance(data, dict) or set(data) != {"request", "task"}
                or not isinstance(data["request"], str) or not mailbox.KEY.fullmatch(data["request"])):
            return 400, dict(error="Expected the preview request ID and task.")
        key = data["request"]
        with self.lock:
            preview = self.previews.get(key)
        if not preview or preview[0] <= time.monotonic():
            return 409, dict(error="Placement preview expired. Check any earlier submission before previewing again.")
        _, source, options = preview
        order = dict(options, task=data["task"])
        try:
            orders.validate(order)
        except ValueError:
            return 400, dict(error="Write a nonempty task of at most 16,384 UTF-8 bytes.")
        network = mesh.Mesh(self.views.config, self.views.wait)
        if network.name != source:
            return 409, dict(error="The sending machine changed. Check the request on the original host.")

        # Repeating an identical confirmation must recover the same receipt. The
        # outbox atomically rejects a different brief under an existing key.
        try:
            reply = client.send(network, Path.home(), key, dict(order, action="submit"))
        except ValueError:
            return 409, dict(error=UNCONFIRMED)
        result = dict(request=key, source=source)
        if reply.get("pending"):
            if reply.get("target") in network.workers:
                result["target"] = reply["target"]
            return 202, dict(result, pending=True, blocker="Delivery pending. Check the original receipt.")
        if ("error" in reply or reply.get("request") != key or reply.get("destination") not in network.workers
                or not isinstance(reply.get("id"), str) or not mailbox.KEY.fullmatch(reply["id"])
                or reply.get("state") not in ("queued", "running", "succeeded", "failed", "held", "cancelled")):
            return 409, dict(error=UNCONFIRMED)
        result.update(id=reply["id"], target=reply["destination"], state=reply["state"])
        return 200, result
