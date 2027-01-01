"""Advisory session state, independent of the task, reservation and exit states."""
from __future__ import annotations

import time

from . import session_probe

IDLE = 5 * 60
QUIET = 60 * 60

# Only these short labels and numeric times travel with public task metadata.
LABELS = {"working": "Recent activity", "idle": "Idle", "possibly_stalled": "Possibly stalled",
          "waiting_for_input": "Waiting for input", "result_ready": "Result ready",
          "unknown": "Activity unknown"}
READY = {"review": "result_ready", "changes": "result_ready", "question": "waiting_for_input"}


def _state(state, signal):
    return dict(version=1, state=state, signal=signal)


def _timed(signal, observed, last, expires, now):
    if (signal not in ("terminal", "cpu")
            or not all(type(v) in (int, float) and 0 < v < 253402300800 for v in (observed, last, expires))
            or not last <= observed <= now + 15 or not observed < expires <= observed + session_probe.MAX_AGE
            or now >= expires):
        return _state("unknown", "unavailable")
    quiet = int(observed - last)
    state = "possibly_stalled" if quiet >= QUIET else "idle" if quiet >= IDLE else "working"
    return dict(_state(state, signal), observed_at=observed, last_activity_at=last,
                valid_until=expires, quiet_seconds=quiet)


def public(row, *, now=None):
    """Translate only known signals. A peer cannot inject a label, hint or private payload."""
    activity = row.get("activity")
    if (not isinstance(activity, dict) or type(activity.get("version")) is not int or activity["version"] != 1
            or row.get("state") not in ("running", "succeeded") or row.get("stale_at")
            or row.get("draining") and row["state"] == "running"
            or row.get("phase") in ("starting", "verification pending") or row.get("blocker")):
        return {}
    proof = row.get("verification")
    if not isinstance(proof, dict) or proof.get("confined") is not True:
        return {}
    signal = activity.get("signal")
    if isinstance(signal, str) and signal in READY:
        if signal == "review" and row.get("scope") != "read-only":
            return {}
        if signal in ("question", "changes") and (row.get("capture_changes") is not True
                or row.get("scope") != "worktree" or proof.get("execution") != "supervised process"
                or proof.get("scope") != "worktree"):
            return {}
        if signal == "question" and row.get("state") != "running":
            return {}
        return _state(READY[signal], signal)
    if row["state"] != "running":
        return {}
    return _timed(signal, activity.get("observed_at"), activity.get("last_activity_at"),
                  activity.get("valid_until"), time.time() if now is None else now)


def describe(store, job, row, proof, observations):
    """Only a verified current generation can publish evidence to any read surface."""
    if (row["state"] not in ("running", "succeeded") or not row["run"]
            or row["draining"] and row["state"] == "running"
            or not isinstance(proof, dict) or proof.get("confined") is not True
            or not job.get("request_origin", {}).get("source")):
        return {}, None
    if row.get("review") and job.get("scope") == "read-only":
        return _state("result_ready", "review"), None
    if job.get("capture_changes"):
        from . import coding
        signal, revision = coding.indicator(store, job, row, proof)
        if signal:
            return _state(READY[signal], signal), revision
    if row["state"] != "running" or row["finished"] is not None:
        return {}, None
    sample = (observations or {}).get(row["run"])
    if not sample:
        return _state("unknown", "unavailable"), None
    return _timed(sample["signal"], sample["observed"], sample["last"], sample["expires"], store.clock()), None
