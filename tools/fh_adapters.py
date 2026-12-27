"""Interactive harness settings shared by intake, recorder and worker readback."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
import subprocess

ADAPTERS = {"codex": "codex", "pi": "pi", "claude-code": "claude"}
MAX_EFFORT = {"codex": "ultra", "pi": "max", "claude-code": "max"}
DEFAULT_HARNESS = "claude-code"
PACKAGES = {"codex": "@openai/codex", "pi": "@earendil-works/pi-coding-agent",
            "claude-code": "@anthropic-ai/claude-code"}
HARNESS_STATE = {"codex": (".codex",), "pi": (".pi",),
                 "claude-code": (".claude", ".cache/tmp-agent")}
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]*")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")


def settings(job):
    harness = job["harness"]
    if harness not in ADAPTERS:
        raise ValueError("unsupported interactive harness")
    result = {k: job[k] for k in ("harness", "model", "provider", "fast", "persistent") if k in job}
    result["effort"] = job.get("effort", MAX_EFFORT[harness])
    return result


def validate_modes(job):
    """Reject combinations the adapter cannot express, even before a worker probe."""
    options = settings(job)
    harness, effort = options["harness"], options["effort"]
    if any(key in options and type(options[key]) is not bool for key in ("fast", "persistent")):
        raise ValueError("fast and persistent must be boolean")
    if options.get("persistent") and harness != "codex":
        raise ValueError("ordered persistence cannot be verified for " + harness)
    if effort not in ("low", "medium", "high", "xhigh", "max", MAX_EFFORT[harness],
                       "persistent" if harness == "codex" else "max"):
        raise ValueError("unsupported effort for " + harness)
    if harness != "pi" and "provider" in options:
        raise ValueError("provider selection requires pi")
    if harness == "pi" and "fast" in options:
        raise ValueError("pi cannot set fast mode")
    if harness != "pi" and options.get("persistent") is False:
        raise ValueError("interactive " + harness + " sessions require persistence")
    if "model" in options and (not isinstance(options["model"], str) or not MODEL.fullmatch(options["model"])):
        raise ValueError("invalid model ID")
    if harness == "claude-code" and "model" in options and not re.fullmatch(
            r"claude-[a-z0-9][a-z0-9.-]*", options["model"]):
        raise ValueError("unsupported claude model")
    return options


def dispatch_command(job, resume=False):
    options = validate_modes(job)
    harness, model, effort = options["harness"], job["model"], options["effort"]
    if harness == "claude-code":
        command = ["claude", "--model", model, "--effort", effort, "--permission-mode", "acceptEdits"]
        if "fast" in options:
            command.extend(["--settings", json.dumps({"fastMode": options["fast"]})])
    elif harness == "pi":
        if not MODEL.fullmatch(job.get("provider", "")):
            raise ValueError("missing provider for pi")
        command = ["pi", "--provider", job["provider"], "--model", model, "--thinking", effort]
        if options.get("persistent") is False:
            command.append("--no-session")
    else:
        # Keep execution inside the supervised pane. Do not override unspecified tiers.
        command = ["codex", "--no-daemon", "--model", model, "-c", "model_reasoning_effort=" + effort,
                   "--sandbox", "danger-full-access"]
        if "fast" in options:
            enabled = options["fast"]
            command += ["-c", "features.fast_mode=" + str(enabled).lower(),
                        "-c", "service_tier=" + ("fast" if enabled else "default")]
        if options.get("persistent"):
            command += ["-c", "history.persistence=save-all"]
    if resume:
        identity = job["resume_id"]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", identity):
            raise ValueError("invalid native session id")
        command += [{"claude-code": "--resume", "codex": "resume", "pi": "--session"}[harness], identity]
    return command


def verify_support(binary, options):
    """Read the installed CLI's advertised capabilities, independent of requested flags."""
    def read(*flags):
        try:
            return subprocess.run([binary, *flags], capture_output=True, text=True, check=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("installed harness failed capability probe: " + type(exc).__name__) from exc

    harness = options["harness"]
    if harness == "codex":
        catalog = json.loads(read("debug", "models", "--bundled"))["models"]
        match = next((m for m in catalog if m["slug"] == options["model"]), None)
        if not match:
            raise ValueError("ordered model absent from installed model catalog")
        if options["effort"] not in [r["effort"] for r in match["supported_reasoning_levels"]]:
            raise ValueError("ordered effort unavailable on model")
        if options.get("fast") and "fast" not in match.get("additional_speed_tiers", []):
            raise ValueError("ordered fast mode unavailable on model")
        if options.get("persistent") and "SESSION_ID" not in read("resume", "--help"):
            raise ValueError("installed harness cannot resume a saved session by ID")
        if "fast" in options:
            flags = dispatch_command(options)
            overrides = [value for i, value in enumerate(flags) if i and flags[i-1] == "-c"]
            feature_info = read(*(arg for value in overrides for arg in ("-c", value)), "features", "list")
            values = [line.split()[-1] for line in feature_info.splitlines()
                      if line.split()[:1] == ["fast_mode"]]
            if values != [str(options["fast"]).lower()]:
                raise ValueError("ordered fast mode differs from installed harness readback")
    else:
        help_text = read("--help")
        if options.get("persistent"):
            raise ValueError("ordered persistence cannot be verified for " + harness)
        if options.get("persistent") is False and (harness != "pi" or "--no-session" not in help_text):
            raise ValueError("installed harness cannot disable session persistence")
        if ("--thinking" if harness == "pi" else "--effort") not in help_text:
            raise ValueError("installed harness cannot set effort")
        if "fast" in options and "--settings" not in help_text:
            raise ValueError("installed harness cannot set fast mode")


def saved_thread(home, request, since):
    """Read only the new interactive thread's index metadata, never prompts or transcripts."""
    if __package__:
        from .dispatcher.layout import Layout
    else:
        from dispatcher.layout import Layout
    options = request["settings"]
    if options["harness"] != "codex" or not options.get("persistent"):
        return None
    work = Layout(home, request.get("mounts", {})).worktree(request["workspace"])
    folder = home / ".codex"
    if folder.resolve() != folder:
        raise ValueError("redirected harness home")
    versions = {int(p.stem[6:]): p for p in folder.glob("state_*.sqlite") if p.stem[6:].isdigit()}
    if not versions:
        return None
    # Never substitute a stale index when the current one is busy or cannot be read.
    db = versions[max(versions)]
    if db.is_symlink() or not db.is_file():
        return None
    try:
        connection = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(threads)")}
            sql = """SELECT id,model,reasoning_effort,rollout_path FROM threads
                     WHERE cwd=? AND archived=0 AND source='cli'"""
            values = [str(work)]
            timestamp = "updated_at" if request.get("resume_id") else "created_at"
            if timestamp + "_ms" in columns:
                sql += f" AND {timestamp}_ms>=?"
                values.append(int(since * 1000))
            else:
                sql += f" AND {timestamp}>=?"
                values.append(int(since))
            if request.get("resume_id"):
                sql += " AND id=?"
                values.append(request["resume_id"])
            rows = connection.execute(sql + " LIMIT 2", values).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    if len(rows) != 1:
        return None
    identity, model, effort, path = rows[0]
    if (not isinstance(identity, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", identity)
            or model != options["model"] or effort != options["effort"] or not isinstance(path, str)):
        return None
    rollout = Path(path)
    if (rollout.is_relative_to(folder / "sessions") and rollout.resolve() == rollout
            and rollout.is_file() and rollout.stat().st_size):
        return dict(id=identity, model=model, effort=effort)
    return None
