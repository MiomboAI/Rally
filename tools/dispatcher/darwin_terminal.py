"""Resolve an enrolled Mac task to its launcher's private tmux socket."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

from . import darwin, desktop, permit, scope, terminal


UNAVAILABLE = "No verified Rally-owned Mac terminal for this attempt."


def _receipt(folder, name):
    return json.loads(darwin.private(folder / name, file=True).read_text())


def _binding(row, job, verification):
    run = row["run"]
    native = desktop.reservation(row)["native"]
    darwin.authorize(native, Path(__file__).resolve().parents[1])
    admission = darwin.private(permit.directory(run))
    darwin.private(admission / "claimed.json", file=True)
    request = _receipt(admission, "approved.json")
    darwin.check_target(request)
    entry = _receipt(admission, "entered.json")
    expected = {k: verification[k] for k in ("settings", "scope", "input_digest", "version")}
    if (request != json.loads(row["request"]) or request["run"] != run or request["native"] != native
            or request["session"] != row["session"] or request["mib"] != row["mib"]
            or request["workspace"] != job["targets"][row["machine"]] or request["branch"] != job["branch"]
            or request["harness"] != job["harness"] or request["scope"] != "worktree"
            or (not job.get("worktree") and request.get("order_id") != job["order_id"])
            or any(request[k] != v for k, v in expected.items())
            or entry["run"] != run or entry["native"] != native or entry["confined"] is not True
            or entry["verification"] != expected or entry["limits"] != verification["limits"]
            or not desktop.limits_match(native, entry["limits"])):
        raise terminal.Unavailable(UNAVAILABLE)

    binding = entry["terminal"]
    folder = scope.STATE / run
    if (any(type(binding[k]) is not int or not 0 < binding[k] < 2**31 for k in ("server", "watcher", "child"))
            or not re.fullmatch(r"%[0-9]+", binding["pane"])
            or darwin.socket_identity(run) != binding["socket"]
            or os.path.lexists(folder / "finished.json")
            or os.getsid(binding["watcher"]) != binding["watcher"]
            or os.getsid(binding["child"]) != binding["watcher"]):
        raise terminal.Unavailable(UNAVAILABLE)
    return run, row["session"], binding


def attachment(store, task, generation):
    def current():
        record = terminal.recorded(store, task, generation, "Darwin")
        try:
            return _binding(*record)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            raise terminal.Unavailable(UNAVAILABLE) from None

    initial = current()

    def verify():
        if current() != initial:
            raise terminal.Unavailable(UNAVAILABLE)

    run, session, binding = initial
    prefix = (darwin.executable("tmux"), "-N", "-f", "/dev/null", "-S", str(scope.STATE / run / "mux"))
    pane = binding["pane"]
    identity = f'{session}_{binding["server"]}_{pane}_{binding["watcher"]}_0_0_0_1_1_0'
    return prefix, session, pane, identity, verify
