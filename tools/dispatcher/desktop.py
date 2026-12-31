"""Protected desktop policy shared by the coordinator, worker and recorder."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re


SESSION_POLICY = "protect-all"
REGISTRATION_POLICY = "add-missing"
OPERATIONS = frozenset({"probe", "hygiene", "sync-inspect", "sync-repair", "exchange"})
NATIVE_OPS = frozenset({"verify-workspace", "verify", "prepare", "status"})
BACKEND = "darwin-seatbelt-v1"
USER_BACKEND = "darwin-seatbelt-user-v1"
LIMITS = dict(processes=128, files=256, core=0, nice=10)


def existing_user(value):
    return (isinstance(value, dict) and set(value) == {"mode", "worker_uid"}
            and value["mode"] == "existing-user"
            and type(value["worker_uid"]) is int and value["worker_uid"] > 0)


def accounts(value):
    if existing_user(value):
        return True
    return (isinstance(value, dict) and set(value) == {"worker_uid", "desktop_uid"}
            and all(type(uid) is int and uid > 0 for uid in value.values())
            and value["worker_uid"] != value["desktop_uid"])


def enabled(node):
    return (node.get("os") == "Darwin" and node.get("role") == "worker"
            and accounts(node.get("native")) and type(node.get("light_only")) is bool
            and not (existing_user(node["native"]) and "request_route" in node)
            and type(node.get("slots")) is int and node["slots"] > 0
            and not node.get("filesystem", {}).get("mounts"))


def native_slots(request):
    """Older admissions assigned one slot. Capacity is separate from the login identity."""
    slots = request.get("native_slots", 1)
    if type(slots) is not int or slots <= 0:
        raise ValueError("invalid native slot count")
    return slots


def supervised(node):
    return node.get("role") == "worker" and (node.get("os") == "Linux" or enabled(node))


def pinned(path):
    return (isinstance(path, str) and Path(path).is_absolute() and ".." not in Path(path).parts
            and re.search(r"/\.local/share/rally-tools/releases/[0-9a-f]{40}/(?:rally|fh)-run$", path) is not None)


def policy(node):
    if not enabled(node):
        return None
    if not pinned(node.get("launcher")):
        raise ValueError("expected a pinned native launcher")
    backend = USER_BACKEND if existing_user(node["native"]) else BACKEND
    return dict(backend=backend, accounts=node["native"], launcher=node["launcher"])


def valid_policy(native):
    if not isinstance(native, dict) or not accounts(native.get("accounts")) or not pinned(native.get("launcher")):
        return False
    return native.get("backend") == (USER_BACKEND if existing_user(native["accounts"]) else BACKEND)


def limits_match(native, limits):
    """An interactive UID has a variable baseline. Verify each receipt independently."""
    if not valid_policy(native) or not isinstance(limits, dict) or any(type(v) is not int for v in limits.values()):
        return False
    if native["backend"] == BACKEND:
        return limits == LIMITS
    baseline = limits.get("uid_processes", 0)
    return baseline > 0 and limits == dict(LIMITS, uid_processes=baseline, processes=baseline + LIMITS["processes"])


def check_operation(system, op, native=None):
    """A declaration never opens destructive maintenance or fixture operations."""
    if native is not None and (system != "Darwin" or not valid_policy(native)):
        raise ValueError("invalid native policy")
    if system == "Darwin" and op not in OPERATIONS and not (native and op in NATIVE_OPS):
        raise ValueError("operation outside desktop maintenance policy")


def supports_additions(sample):
    return (sample.get("os") == "Darwin" and sample.get("session_policy") == SESSION_POLICY
            and sample.get("registration_policy") == REGISTRATION_POLICY)


def ready(node, sample):
    # A legacy launcher only supports one slot, even if the peer has been upgraded.
    slots = sample.get("native_slots", 1)
    return (enabled(node) and supports_additions(sample) and pinned(node.get("launcher"))
            and type(slots) is int and slots == node["slots"]
            and sample.get("native") == policy(node) and not sample.get("advisory")
            and limits_match(sample["native"], sample.get("verified_limits"))
            and (not existing_user(node["native"]) or sample.get("compiler_verified") is True))


def reservation(attempt):
    sample = attempt.get("sample") or {}
    return json.loads(sample) if isinstance(sample, str) else sample


def completed(status, run, mib, sample):
    """Require the controls recorded at reservation and a measured, quiet exit."""
    native = sample.get("native")
    if (not isinstance(status, dict) or not isinstance(native, dict) or not supports_additions(sample)
            or not limits_match(native, sample.get("verified_limits"))
            or (native["backend"] == USER_BACKEND and sample.get("compiler_verified") is not True)):
        return False
    ended, peak = status.get("ended"), status.get("peak_bytes")
    return (status.get("run") == run and status.get("native") == native
            and status.get("admitted") is True and status.get("entered") is True
            and status.get("budget_mib") == mib and limits_match(native, status.get("limits"))
            and type(ended) in (int, float) and math.isfinite(ended) and ended > 0
            and type(status.get("code")) is int and status.get("empty") is True
            and type(peak) is int and peak >= 0
            and (peak <= mib * 1024 * 1024 or bool(status.get("failure"))))


def verified(node, sample):
    """An advisory exclusion can be healthy only on an explicitly protected desktop."""
    return (node.get("os") == sample.get("os") == "Darwin" and node.get("role") == "probe"
            and sample.get("session_policy") == SESSION_POLICY and sample.get("advisory") is True
            and sample.get("launcher") == "none" and not sample.get("unreachable"))
