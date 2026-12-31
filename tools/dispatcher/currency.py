"""Look up stable releases on the execution host. Upgrade installed worker tools only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time
import urllib.request

if __package__.startswith("tools."):
    from ..rally_adapters import ADAPTERS, PACKAGES
else:
    from rally_adapters import ADAPTERS, PACKAGES

TTL = 90


def version(value):
    if not isinstance(value, str):
        return None
    match = re.search(r"(?<![\d.])\d+(?:\.\d+)+(?![\d.-])", value)
    return tuple(map(int, match[0].split("."))) if match else None


def latest(harness, feed=None):
    """A private mirror may publish the same stable tags with a collection time."""
    if feed:
        data = json.loads(Path(feed).read_text())
        if not 0 <= time.time() - data["observed_at"] <= TTL:
            raise ValueError("release feed expired")
        tag = data["versions"][harness]
    else:
        url = "https://registry.npmjs.org/" + PACKAGES[harness].replace("/", "%2f") + "/latest"
        with urllib.request.urlopen(url, timeout=5) as response:
            tag = json.loads(response.read(1024 * 1024))["version"]
    if not isinstance(tag, str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", tag):
        raise ValueError("invalid stable release tag")
    return tag


class Releases:
    def __init__(self, config):
        self.feed = config.get("release_cache")
        self.tags = {}
        self.update_retries = {}

    def attach(self, sample, node):
        releases, errors = {}, {}
        for harness in ADAPTERS.keys() & node.get("capabilities", {}).keys():
            if not sample.get("harness_versions", {}).get(harness):
                continue
            try:
                stamp, tag = self.tags.get(harness, (0, None))
                if not tag or not 0 <= time.time() - stamp < TTL:
                    stamp = time.time()
                    tag = latest(harness, self.feed)
                    if not self.feed:
                        self.tags[harness] = stamp, tag
                releases[harness] = tag
            except (OSError, KeyError, TypeError, ValueError) as exc:
                errors[harness] = type(exc).__name__
        sample.update(harness_latest=releases, release_errors=errors)


def rejection(harness, node, sample):
    observed = sample.get("harness_versions", {}).get(harness)
    latest_tag = sample.get("harness_latest", {}).get(harness)
    floor = node.get("harness_versions", {}).get(harness)
    have = version(observed)
    if not have:
        return "harness version unknown: " + harness
    if floor and not version(floor):
        return "invalid harness version requirement: " + harness
    if not version(latest_tag):
        detail = sample.get("release_errors", {}).get(harness, "no fresh release evidence")
        return f"latest release unknown: {harness} ({detail})"
    required = max(version(latest_tag), version(floor) or ())
    if have < required:
        return "harness stale: %s %s < required %s" % (
            harness, ".".join(map(str, have)), ".".join(map(str, required)))
    return None


def update(args):
    """Worker endpoint. Never run caller-supplied upgrade commands or install a missing CLI."""
    if args["worker"] != platform.node() or platform.system() != "Linux":
        raise ValueError("wrong update target")
    harness = args["harness"]
    binary = shutil.which(ADAPTERS[harness])
    if not binary or not Path(binary).is_absolute():
        raise ValueError("harness not installed")
    installed = Path(binary).resolve(strict=True)
    if installed.is_relative_to(Path.home() / "projects"):
        raise ValueError("unexpected installation path")
    if harness == "claude-code" and installed.parent == Path.home() / ".local/share/claude/versions":
        command = [binary, "update"]
    else:
        # Use only the package manager that owns the current executable. In particular
        # never restart a managed background service through a CLI self-update.
        prefix = Path(binary).parent.parent
        package = prefix / "lib/node_modules" / PACKAGES[harness]
        if not installed.is_relative_to(package) or not (package / "package.json").is_file():
            raise ValueError("unsupported installation, update with owning package manager")
        command = ["npm", "update", "--global", "--prefix", str(prefix), "--no-audit", "--no-fund",
                   PACKAGES[harness]]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
    if result.returncode:
        raise ValueError(f"harness upgrade exited {result.returncode}")
    return dict(worker=platform.node(), harness=harness, updated=True)


def maintain(routes, samples):
    """One update per observed stale installation, re-probe before making it eligible."""
    results = {}
    for name, sample in list(samples.items()):
        node = routes.nodes[name]
        if node.get("role") != "worker" or sample.get("worker") != node.get("worker_name", name):
            continue
        for harness in sample.get("harness_latest", {}):
            reason = rejection(harness, node, sample)
            key = (name, harness)
            if not reason or not reason.startswith("harness stale"):
                if not reason:
                    routes.releases.update_retries.pop(key, None)
                continue
            entry = results.setdefault(name, {})
            if node["os"] != "Linux":
                entry[harness] = "protected desktop requires a non-destructive update"
                continue
            previous, delay, due = routes.releases.update_retries.get(key, (None, 0, 0))
            if previous == reason and time.monotonic() < due:
                entry[harness] = f"{reason}, retry scheduled after {delay}s"
                continue
            try:
                routes.request(name, "upgrade-harness", dict(worker=sample["worker"], harness=harness), timeout=100)
                sample = samples[name] = routes.sample(name)
                remaining = rejection(harness, node, sample)
                if not remaining:
                    entry[harness] = "updated and reverified"
                    routes.releases.update_retries.pop(key, None)
                    continue
                entry[harness] = remaining
            except (KeyError, TypeError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                entry[harness] = "upgrade failed: " + type(exc).__name__
            # Keep probing on every cycle. Rate-limit just the failed upgrade
            # while the exact installed and required versions stay unchanged.
            delay = min(900, delay * 2) if previous == reason else 60
            routes.releases.update_retries[key] = (reason, delay, time.monotonic() + delay)
            entry[harness] += f", retry scheduled after {delay}s"
    return results
