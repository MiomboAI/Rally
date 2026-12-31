"""Opt-in, receiver-local GLM evidence. Never take quota or slots from another meter."""
from __future__ import annotations

import http.client
from pathlib import Path
import subprocess
import time

from . import glm_probe, mailbox, meter, refresh
from .glm_probe import HARNESS, MODEL, PROVIDER
from .placement import number

SOURCE = "rally-glm-v1"
STALE = "active login observation stale or in the future"
UNKNOWN = "active login or quota not verified"
ISSUES = {
    "login": "active login not verified by Pi",
    "login_changed": "active login changed during collection",
    "model": "active login model unavailable in Pi",
    "auth": "active login denied quota access",
    "quota": "active login quota check unavailable",
}


def requested(order):
    return (order.get("harness", HARNESS) == HARNESS and order.get("provider", PROVIDER) == PROVIDER
            and order.get("model", MODEL) == MODEL
            and ("harness" in order or "model" in order or "provider" in order))


def location(path):
    return path.absolute().with_name(path.name + ".glm")


def policy(config, ttl):
    pool, path, limit = (config.get("glm_" + key) for key in ("pool", "cache", "slots"))
    node = config["node"]
    pools = node.get("pools", {})
    if (not isinstance(pool, str) or not pool or node.get("os") != "Linux" or pools.get(HARNESS) != pool
            or any(k != HARNESS and v == pool for k, v in pools.items()) or config.get("dedicated_pool")
            or pool == config.get("login_pool") or pool in config.get("shares", {})
            or not isinstance(path, str) or not Path(path).is_absolute() or not path.endswith(".glm")
            or path in (config.get("login_cache"), config.get("pool_cache"), config.get("provider_cache"))
            or type(limit) is not int or type(node.get("slots")) is not int or not 0 < limit <= node["slots"]):
        raise ValueError("provider GLM requires a distinct Pi pool, private cache and local limit")
    ages = (ttl, node["ttl"], config.get("provider_ttl", 90))
    if not all(number(age) and age > 0 for age in ages):
        raise ValueError("provider GLM requires a positive observation lifetime")
    return limit, min(90, *ages)


def configured(config, ttl, now, *, include_quota):
    limit, ttl = policy(config, ttl)
    pool = config["glm_pool"]
    now = time.time() if now is None else now
    identity = dict(harness=HARNESS, provider=PROVIDER)

    def deny(reason):
        raise meter.PoolUnavailable(reason, pool, identity, until=now + ttl)

    try:
        cache = mailbox.read(None, config["glm_cache"], mailbox.MAX_REQUEST)
        at = cache["observed_at"]
        if cache.get("source") != SOURCE or set(cache["pools"]) != {pool}:
            deny(UNKNOWN)
        if not number(at) or not 0 <= now - at < ttl:
            deny(STALE)
        row = cache["pools"][pool]
        if row.get("harness") != HARNESS or row.get("provider") != PROVIDER or "slots" in row:
            deny(UNKNOWN)
        if row.get("status") == "unavailable":
            deny(ISSUES.get(row.get("issue"), UNKNOWN))
        if (row.get("auth_state") != "signed_in" or row.get("auth_verified") is not True
                or row.get("model_verified") is not True or row.get("model") != MODEL):
            deny(UNKNOWN)
        if row.get("login_stamp") != glm_probe.login_stamp():
            deny(ISSUES["login_changed"])
        windows = row["windows"]
        if (not isinstance(windows, list) or len(windows) != 2
                or {w["window_minutes"] for w in windows} != {300, 10080}):
            deny(UNKNOWN)
        timed = []
        for window in windows:
            pct = window["pct_remaining"]
            if (not number(pct) or pct > 100 or type(window["window_minutes"]) is not int
                    or window["status"] != ("exhausted" if pct == 0 else "ok")):
                deny(UNKNOWN)
            if window.get("idle") is True:
                if pct != 100 or "resets_at" in window:
                    deny(UNKNOWN)
                continue
            reset = window["resets_at"]
            if not number(reset) or reset >= 253402300800:
                deny(UNKNOWN)
            if reset <= now:
                deny(STALE)
            timed.append(window)
        # Untimed windows are verified full. They cannot be tighter than
        # any timed window. No timer means only the observation TTL applies.
        summary = (meter._quota_summary(timed, at, at + ttl, now) if timed else
                   dict(quota_pct=100, quota_idle=True, quota_at=at, quota_until=at + ttl))
        for window in windows:
            if window.get("idle") is True:
                label = "five_hour" if window["window_minutes"] == 300 else "weekly"
                summary[label + "_pct"] = 100
                summary[label + "_idle"] = True
        exhausted = summary["quota_pct"] == 0
        if (row.get("status") != ("exhausted" if exhausted else "ok")
                or not {"five_hour_pct", "weekly_pct"} <= summary.keys()):
            deny(UNKNOWN)
        until = summary["quota_until"]
        identity.update(model=MODEL)
        if exhausted:
            raise meter.PoolUnavailable("pool exhausted", pool, identity, local_limit=limit,
                                        quota=summary if include_quota else {})
        return dict(id=pool, at=at, until=until, verified=True, free=limit, local_limit=limit,
                    provider_slots=None, **identity, **(summary if include_quota else {}))
    except meter.PoolUnavailable:
        raise
    except (OSError, KeyError, AttributeError, TypeError, ValueError, OverflowError, RecursionError):
        deny(UNKNOWN)


class DemandRefresh(refresh.DemandRefresh):
    success_delay = 0  # A measured reset or a login swap can be due immediately.

    def __init__(self, config, config_path, wake):
        super().__init__(config, config_path, wake, harness=HARNESS, pool_key="glm_pool")

    def enabled(self):
        return super().enabled() and self.config.get("glm_cache") == str(location(self.path))

    def retryable(self, denied):
        return denied["reason"].startswith("active login ")

    def _due(self):
        row, denied = self._read()
        evidence = row or denied
        if not evidence.get("quota_until"):
            return True
        _, lifetime = policy(self.config, self.config["node"]["ttl"])
        return time.time() >= min(evidence["quota_until"], evidence["quota_at"] + lifetime / 2)

    def poll(self):
        """Called by the normal worker cycle. Never wait on network I/O here."""
        if self.enabled() and self._due():
            self._join()

    def _authorized(self, fd):
        saved = refresh.saved(fd, self.path.name)
        # Startup can update registration pins in the runtime view. They have
        # no bearing on the owner's provider choice or the right to read quota.
        keys = ("members", "workers", "glm_pool", "glm_cache", "glm_slots", "provider_ttl")
        node_keys = ("pools", "role", "os", "slots", "ttl")
        return (all(saved.get(k) == self.config.get(k) for k in keys)
                and all(saved["node"].get(k) == self.config["node"].get(k) for k in node_keys)
                and policy(saved, saved["node"]["ttl"]) == policy(self.config, self.config["node"]["ttl"]))

    def collect(self):
        if not self.enabled():
            return False
        path = location(self.path)
        pool_id = self.config["glm_pool"]
        with refresh.locked(path.parent, roster=self.path.name) as fd:
            if not self._authorized(fd):
                return False
            try:
                old = mailbox.read(fd, path.name, mailbox.MAX_REQUEST)
                if old.get("source") != SOURCE or set(old["pools"]) != {pool_id}:
                    return False
            except FileNotFoundError:
                pass
            if not self._due():
                return True
            started = time.time()
            try:
                row = glm_probe.probe(path.parent)
            except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError, RecursionError,
                    http.client.HTTPException, subprocess.SubprocessError) as exc:
                issue = str(exc) if isinstance(exc, glm_probe.Unavailable) and str(exc) in ISSUES else "quota"
                row = dict(harness=HARNESS, provider=PROVIDER, status="unavailable", issue=issue)
            if not self._authorized(fd):
                return False
            refresh.publish(fd, path.name, pool_id, dict(source=SOURCE, observed_at=started, pools={pool_id: row}))
            return row["status"] in ("ok", "exhausted") and not self._due()
