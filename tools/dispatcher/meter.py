"""Read private provider evidence without exporting cache contents to history."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import time

from . import mailbox
from .placement import number


SIGNED_OUT = "provider signed out in worker runtime"
COLLECTOR_UNAVAILABLE = "provider collector could not verify the dedicated pool"
DEDICATED_LIMIT = 1


def timestamp(value):
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("ambiguous observation time")
        value = parsed.timestamp()
    if not number(value):
        raise ValueError("invalid observation time")
    return value


class SuspectMeter(ValueError):
    """Two apparently independent pools could spend the same quota."""


class PoolUnavailable(ValueError):
    """The pool is capped, exhausted, removed or explicitly signed out.

    Distinct from invalid evidence (stale, malformed, unverified or suspect),
    which stays a plain ValueError. Unavailability is a capacity fact, not a
    deployment fault: placement still refuses the work, but conformance
    reports it as unavailable instead of failing an otherwise valid order.
    Carries the pool identity the evidence still attests, when it does, so
    placement can tell which orders the unavailability actually blocks.
    """

    def __init__(self, reason, pool, provider=None, *, until=None, quota=None, local_limit=None):
        super().__init__(reason)
        self.reason = reason
        self.pool = pool
        self.until = until
        self.local_limit = local_limit
        self.quota = quota or {}
        provider = provider if isinstance(provider, dict) else {}
        for field in ("harness", "model", "provider"):
            value = provider.get(field)
            setattr(self, field, value if isinstance(value, str) and value.strip() else None)


def accounts(row):
    identities = set()
    if isinstance(row, dict):
        for key in ("account", "account_id", "account_email", "email", "principal", "subject"):
            value = row.get(key)
            if isinstance(value, dict):
                identities.update(accounts(value))
                value = value.get("id")
            if type(value) in (str, int) and str(value).strip():
                identities.add(str(value).strip().casefold())
    return identities


def signature(row):
    """Normalize reset times and disregard ordering, labels and cosmetic metadata."""
    try:
        return sorted((window["pct_remaining"], timestamp(window["resets_at"]))
                      for window in row["windows"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def check_independent(pools, pool):
    row = pools[pool]
    identities = accounts(row)
    windows = signature(row)
    for other, candidate in pools.items():
        if other != pool and (identities & accounts(candidate) or (windows and windows == signature(candidate))):
            raise SuspectMeter("suspect meter: repeated account or identical quota windows")


def login_slots(config):
    """An active login has quota windows but no measured concurrency limit."""
    from .collector import HARNESS
    pool, node = config.get("login_pool"), config.get("node") or {}
    pools = node.get("pools") or {}
    slots = node.get("slots")
    cache = config.get("login_cache")
    if (not isinstance(pool, str) or not pool or not isinstance(cache, str)
            or not Path(cache).is_absolute() or not cache.endswith(".login")
            or node.get("os") != "Linux" or pools.get(HARNESS) != pool or config.get("dedicated_pool")
            or any(h != HARNESS and p == pool for h, p in pools.items())
            or pool in config.get("shares", {}) or type(slots) is not int or slots < 1):
        raise ValueError("provider active login requires a distinct worker pool without allocated shares")
    return slots


def login_evidence(config, now, provider_evidence):
    """Resolve models from the same login as admission. Keep other meters independent."""
    from . import collector, glm
    if config.get("glm_pool"):
        key, harness, provider = "glm_pool", glm.HARNESS, glm.PROVIDER
    else:
        key, harness, provider = "login_pool", collector.HARNESS, None
    external = dict(config)
    pool = external.pop(key)
    identity = dict(harness=harness)
    if provider:
        identity["provider"] = provider
    pools, best = {}, {}
    try:
        data = provider_evidence(external, now)
    except ValueError:
        pass  # A failed sibling meter must not strand an independent login.
    else:
        pools.update({k: row for k, row in data["pools"].items()
                      if k != pool and (row.get("harness") != harness or
                                        (provider and row.get("provider") != provider))})
        best.update({k: v for k, v in data["best_models"].items() if k != harness})
    try:
        observed = configured(config, pool, config["node"].get("ttl", 90), now)
        row = dict(identity, model_verified=True, model=observed["model"])
    except PoolUnavailable as exc:
        row = dict(identity, status="unavailable", model_verified=False)
        if exc.reason == SIGNED_OUT:
            row["auth_state"] = "signed_out"
        elif exc.model and exc.reason in ("pool capped", "pool exhausted"):
            row.update(status="exhausted", model=exc.model, model_verified=True)
    pools[pool] = row
    if provider and row["model_verified"]:
        best[harness] = row["model"]
    return dict(pools=pools, best_models=best)


def configured(config, pool, ttl, now=None, *, include_quota=False):
    """Use explicit local limits only with the corresponding built-in collector."""
    dedicated = bool(config.get("dedicated_pool")) and config["dedicated_pool"] == pool
    provider_path = config.get("provider_cache")
    if dedicated and (config.get("shares") or provider_path is not None):
        raise ValueError("provider evidence for a dedicated pool cannot use shares or provider_cache")
    if config.get("glm_pool") == pool or (
            any(k in config for k in ("glm_slots", "glm_cache")) and
            config.get("node", {}).get("pools", {}).get("pi") == pool):
        from . import glm
        return glm.configured(config, ttl, now, include_quota=include_quota)
    if config.get("login_pool") == pool:
        from .collector import HARNESS
        slots = login_slots(config)
        now = time.time() if now is None else now
        age = config.get("provider_ttl", 90)
        if not number(age) or not number(ttl) or min(age, ttl) <= 0:
            raise ValueError("provider active login requires a positive observation lifetime")
        ttl = min(ttl, age)
        try:
            return read(config["login_cache"], pool, ttl, now, local_slots=slots, include_quota=include_quota)
        except PoolUnavailable:
            raise
        except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError) as exc:
            reason = ("active login observation stale or in the future" if str(exc) == "provider observation stale or in the future"
                      else "active login or quota not verified, check rally collect")
            raise PoolUnavailable(reason, pool, dict(harness=HARNESS), until=now + ttl) from None
    row = read(config["pool_cache"], pool, ttl, now, provider_path, dedicated=dedicated,
               provider_ttl=config.get("provider_ttl", 90), include_quota=include_quota)
    if config.get("glm_pool"):
        from . import glm
        if row["harness"] == glm.HARNESS and row.get("provider") == glm.PROVIDER:
            raise ValueError("provider GLM conflicts with another meter for this login")
    if config.get("login_pool"):
        from .collector import HARNESS
        if row["harness"] == HARNESS:
            raise ValueError("provider active login conflicts with a second pool for this harness")
    return row


def _quota_summary(windows, observed, deadline, now):
    """Expose the tightest window and unambiguous durations, never raw labels."""
    if not windows or not isinstance(windows, list):
        return {}
    checked, timed = [], {300: [], 10080: []}
    for window in windows:
        if not isinstance(window, dict) or window.get("status") not in ("ok", "capped", "exhausted"):
            return {}
        pct = window.get("pct_remaining")
        try:
            reset = timestamp(window.get("resets_at"))
        except (ValueError, OverflowError):
            return {}
        if not number(pct) or pct > 100 or reset <= now:
            return {}
        checked.append((pct, reset))
        minutes = window.get("window_minutes")
        if type(minutes) is int and minutes in timed:
            timed[minutes].append((pct, reset))
        deadline = min(deadline, reset)
    # If multiple windows are exhausted they must all reset. Show the
    # last blocking reset, never the earlier reset of a still-empty account.
    pct, reset = min(checked, key=lambda point: (point[0], -point[1] if point[0] == 0 else point[1]))
    result = dict(quota_pct=pct, quota_resets_at=reset, quota_at=observed, quota_until=deadline)
    for duration, label in ((300, "five_hour"), (10080, "weekly")):
        if len(timed[duration]) == 1:
            result[label + "_pct"], result[label + "_resets_at"] = timed[duration][0]
    return result


def read(path, pool, ttl, now=None, provider_path=None, *, dedicated=False, local_slots=None,
         include_quota=False, provider_ttl=90):
    """Quota and provider attestations may come from independent observations."""
    if (dedicated or local_slots is not None) and provider_path is not None:
        raise ValueError("provider evidence for a dedicated pool requires a single observation file")
    now = time.time() if now is None else now
    cache = (mailbox.read(None, path, mailbox.MAX_REQUEST) if local_slots is not None
             else json.loads(Path(path).read_text()))
    providers = json.loads(Path(provider_path).read_text()) if provider_path else cache
    for evidence in (cache, providers):
        if not isinstance(evidence, dict) or not isinstance(evidence.get("pools"), dict):
            raise ValueError("invalid meter shape")
    builtin = dedicated or local_slots is not None
    if builtin:
        from .collector import HARNESS, SOURCE, LOGIN_SOURCE
        source = SOURCE if dedicated else LOGIN_SOURCE
        if cache.get("source") != source or set(cache["pools"]) != {pool}:
            raise ValueError("provider collector must attest exactly the configured dedicated pool or active login")
    if pool not in cache["pools"] or pool not in providers["pools"]:
        # Producers omit capped pools and drop removed ones. Absence from
        # fresh evidence is honest unavailability, not corrupt evidence.
        raise PoolUnavailable("pool absent from meter evidence (capped or removed)", pool,
                              providers["pools"].get(pool) or cache["pools"].get(pool))
    quota = cache["pools"][pool]
    check_independent(cache["pools"], pool)
    provider = providers["pools"][pool]
    if not isinstance(provider, dict) or not isinstance(quota, dict):
        raise ValueError("invalid meter shape")
    if builtin and (provider.get("harness") != HARNESS or "slots" in provider):
        raise ValueError("provider collector requires its supported harness and no slots field")
    if provider_path:
        check_independent(providers["pools"], pool)
        if accounts(quota) and accounts(provider) and not accounts(quota) & accounts(provider):
            raise SuspectMeter("suspect meter: quota and provider identities disagree")
    # A fresh login cannot refresh yesterday's quota. A fresh quota cannot
    # keep an expired login alive. Check both the file and its pool entry.
    quota_times = [timestamp(cache["observed_at"])]
    login_times = [timestamp(providers["observed_at"])]
    if "observed_at" in quota:
        quota_times.append(timestamp(quota["observed_at"]))
    if "observed_at" in provider:
        login_times.append(timestamp(provider["observed_at"]))
    times = quota_times + login_times
    if not number(ttl) or ttl <= 0 or any(not 0 <= now - at <= ttl for at in times):
        raise ValueError("provider observation stale or in the future")
    deadline = min(times) + ttl
    if provider_path:
        if not number(provider_ttl) or not provider_ttl:
            raise ValueError("provider requires a positive observation lifetime")
        deadline = min(deadline, min(login_times) + provider_ttl)
    if (provider_path or local_slots is not None) and deadline <= now:
        raise ValueError("provider observation stale or in the future")
    if provider.get("auth_state") == "signed_out":
        if provider.get("auth_verified") is not False:
            raise ValueError("provider sign-in evidence conflicts")
        # An explicit fresh negative observation can exist without a quota
        # window. A requested or configured model cannot inform auto-selection.
        identity = dict(harness=provider.get("harness"), provider=provider.get("provider"))
        if provider.get("model_verified") is True:
            identity["model"] = provider.get("model")
        raise PoolUnavailable(SIGNED_OUT, pool, identity, until=deadline)
    if builtin and provider.get("status") == "unavailable":
        if local_slots is not None and provider.get("issue") == "login_changed":
            raise PoolUnavailable("active login changed during collection", pool, dict(harness=HARNESS),
                                  until=deadline)
        raise ValueError(COLLECTOR_UNAVAILABLE)
    if "auth_state" in provider and provider["auth_state"] != "signed_in":
        raise ValueError("provider sign-in state unknown")
    if local_slots is not None and (provider.get("auth_state") != "signed_in"
            or provider.get("auth_verified") is not True or provider.get("model_verified") is not True
            or not isinstance(provider.get("model"), str) or not provider["model"].strip()):
        raise ValueError("provider active login is unverified")
    windows = quota.get("windows") if builtin else quota["windows"]
    if provider_path:
        for entry in (quota, provider):
            if entry.get("credential_expires_at") is not None:
                deadline = min(deadline, timestamp(entry["credential_expires_at"]))
        if deadline <= now:
            raise ValueError("credential expired")
    summary = {}
    if include_quota and provider.get("auth_verified") is True and provider.get("model_verified") is True:
        summary = _quota_summary(windows, min(quota_times), deadline, now)
    if quota["status"] in ("capped", "exhausted"):
        raise PoolUnavailable("pool " + quota["status"], pool, provider, quota=summary, local_limit=local_slots)
    if builtin and not windows:
        raise ValueError("provider collector requires quota windows")
    if quota["status"] != "ok" or not isinstance(windows, list):
        raise ValueError("quota unavailable")
    if provider.get("auth_verified") is not True:
        raise ValueError("provider sign-in unverified")
    if (provider.get("model_verified") is not True
            or any(not isinstance(provider.get(k), str) or not provider[k].strip()
                   for k in ("harness", "model"))):
        raise ValueError("provider authority or model unknown")
    slots = provider.get("slots")
    if not builtin and (type(slots) is not int or slots < 1):
        raise ValueError("missing measured pool capacity")
    resets = []
    if not windows and not provider_path:
        # Some providers expose login state only, no quota readout. Admission
        # then rests on verified auth/model plus a fresh observation; no
        # quota percentage is invented. A known credential expiry bounds
        # admission further; without one, admission lasts only until the
        # observation itself goes stale (observed_at + ttl), so a pool
        # whose evidence stops refreshing stops admitting work.
        expiry = provider.get("credential_expires_at", quota.get("credential_expires_at"))
        if expiry is not None:
            resets.append(timestamp(expiry))
            if resets[0] <= now:
                raise ValueError("credential expired")
        else:
            resets.append(deadline)
    for window in windows:
        pct = window["pct_remaining"]
        reset = timestamp(window["resets_at"])
        if window["status"] in ("capped", "exhausted") or (number(pct) and pct == 0):
            raise PoolUnavailable("pool exhausted", pool, provider, quota=summary, local_limit=local_slots)
        if window["status"] != "ok" or not number(pct) or not 0 < pct <= 100 or reset <= now:
            raise ValueError("unknown or expired quota window")
        resets.append(reset)
    if local_slots is not None or provider_path:
        resets.append(deadline)
    result = dict(id=pool, at=min(times), until=min(resets), verified=True,
                  free=DEDICATED_LIMIT if dedicated else local_slots or slots,
                  harness=provider["harness"], model=provider["model"], **summary)
    if builtin:
        result.update(provider_slots=None, local_limit=result["free"])
    if local_slots is not None:
        result["active_login"] = True
    if provider["harness"] == "pi":
        result["provider"] = provider["provider"]
    return result
