"""Explain a wait without exporting pool names, account identifiers or raw diagnostics."""
from __future__ import annotations

import time

from . import resources

CAUSES = {
    "weekly_quota": "Weekly quota exhausted",
    "quota": "Quota exhausted",
    "slots": "Provider slots occupied",
    "capped": "Provider limit reached",
    "signed_out": "Provider signed out",
    "login_changed": "Login changed during the check",
    "missing": "Provider measurement missing",
    "stale": "Provider measurement needs a fresh check",
    "checking": "Refreshing provider measurement",
    "unverified": "Provider measurement unverified",
}


def _instant(value):
    return type(value) in (int, float) and 0 < value < 253402300800


def public(value, *, now=None):
    """Validate again when reading a saved receipt. Expiration never implies a refill."""
    if not isinstance(value, dict):
        return {}
    cause = value.get("cause")
    if not isinstance(cause, str) or cause not in CAUSES:
        return {}
    result = dict(cause=cause)
    now = time.time() if now is None else now
    after = value.get("refresh_after")
    if cause in ("stale", "unverified", "login_changed") and _instant(after) and now < after <= now + 60:
        result["refresh_after"] = after
    if cause in ("weekly_quota", "quota"):
        at, until, reset = (value.get(k) for k in ("observed_at", "valid_until", "reset_at"))
        if not (all(map(_instant, (at, until, reset))) and at <= now < until <= reset):
            return dict(cause="stale")
        result.update(observed_at=at, valid_until=until, reset_at=reset)
    return result


def explain(reasons, pools=(), *, now=None):
    """Only attach a reset if every matching option has a verified zero window."""
    texts = [s.removeprefix("pool unavailable: ") for s in reasons if isinstance(s, str)]
    if "pool exhausted" in texts:
        windows = [resources.public_quota(p, now=now) for p in pools]
        if windows and all(w.get("quota_pct") == 0 for w in windows):
            first = min(windows, key=lambda w: w["quota_resets_at"])
            weekly = all(w.get("weekly_pct") == 0 and w.get("weekly_resets_at") == w["quota_resets_at"]
                         for w in windows)
            return public(dict(cause="weekly_quota" if weekly else "quota", observed_at=first["quota_at"],
                               valid_until=min(w["quota_until"] for w in windows),
                               reset_at=first["quota_resets_at"]), now=now)
        return dict(cause="capped")
    for prefixes, cause in (
        (("pool slots full", "worker share full", "no free provider slots"), "slots"),
        (("pool capped",), "capped"),
        (("pool absent from meter evidence", "provider meter file missing"), "missing"),
        (("provider observation stale", "pool window expired", "pool unverified or stale"), "stale"),
        (("unverified provider evidence", "suspect meter"), "unverified"),
    ):
        if any(text.startswith(prefixes) for text in texts):
            if cause == "unverified" and any("observation stale" in text for text in texts):
                return dict(cause="stale")
            return dict(cause=cause)
    for pattern, cause in (("provider signed out", "signed_out"), ("active login changed", "login_changed"),
                           ("active login refresh pending", "checking"), ("observation stale", "stale"),
                           ("active login", "unverified")):
        if any(pattern in text for text in texts):
            return dict(cause=cause)
    return {}


def details(reasons, pools, sample, harness, *, now=None):
    info = explain(reasons, pools, now=now)
    cooldowns = sample.get("provider_refresh_after")
    if info and isinstance(cooldowns, dict) and harness in cooldowns:
        return public(dict(info, refresh_after=cooldowns[harness]), now=now)
    return info


def queued(job, sample, reasons, now):
    """Use only the evidence from the same placement pass and exact requested pool."""
    pools = [p for p in sample.get("unavailable_pools", ())
             if p.get("harness") == job.get("harness") and p.get("model") == job.get("model")
             and (not job.get("provider") or p.get("provider") == job["provider"])]
    if info := details(reasons, pools, sample, job.get("harness"), now=now):
        return {"provider_wait": info}
    return {}
