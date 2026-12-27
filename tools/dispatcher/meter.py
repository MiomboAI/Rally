"""Read private provider evidence without exporting cache contents to history."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import time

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

    def __init__(self, reason, pool, provider=None, *, until=None):
        super().__init__(reason)
        self.reason = reason
        self.pool = pool
        self.until = until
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


def configured(config, pool, ttl, now=None):
    """Use a local serial limit only for the explicitly dedicated account."""
    dedicated = bool(config.get("dedicated_pool")) and config["dedicated_pool"] == pool
    provider_path = config.get("provider_cache")
    if dedicated and (config.get("shares") or provider_path is not None):
        raise ValueError("provider evidence for a dedicated pool cannot use shares or provider_cache")
    return read(config["pool_cache"], pool, ttl, now, provider_path, dedicated=dedicated)


def read(path, pool, ttl, now=None, provider_path=None, *, dedicated=False):
    """Quota and provider attestations may come from independent observations."""
    if dedicated and provider_path is not None:
        raise ValueError("provider evidence for a dedicated pool requires a single observation file")
    now = time.time() if now is None else now
    cache = json.loads(Path(path).read_text())
    providers = json.loads(Path(provider_path).read_text()) if provider_path else cache
    for evidence in (cache, providers):
        if not isinstance(evidence, dict) or not isinstance(evidence.get("pools"), dict):
            raise ValueError("invalid meter shape")
    if dedicated:
        from .collector import HARNESS, SOURCE
        if cache.get("source") != SOURCE or set(cache["pools"]) != {pool}:
            raise ValueError("provider collector must attest exactly the configured dedicated pool")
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
    if dedicated and (provider.get("harness") != HARNESS or "slots" in provider):
        raise ValueError("provider collector requires its supported harness and no slots field")
    if provider_path:
        check_independent(providers["pools"], pool)
        if accounts(quota) and accounts(provider) and not accounts(quota) & accounts(provider):
            raise SuspectMeter("suspect meter: quota and provider identities disagree")
    times = [timestamp(data["observed_at"]) for data in (cache, providers)]
    times.extend(timestamp(row["observed_at"]) for row in (quota, provider) if "observed_at" in row)
    if not number(ttl) or ttl <= 0 or any(not 0 <= now - at <= ttl for at in times):
        raise ValueError("provider observation stale or in the future")
    if provider.get("auth_state") == "signed_out":
        if provider.get("auth_verified") is not False:
            raise ValueError("provider sign-in evidence conflicts")
        # An explicit fresh negative observation can exist without a quota
        # window. A requested or configured model cannot inform auto-selection.
        identity = dict(harness=provider.get("harness"), provider=provider.get("provider"))
        if provider.get("model_verified") is True:
            identity["model"] = provider.get("model")
        raise PoolUnavailable(SIGNED_OUT, pool, identity, until=min(times) + ttl)
    if dedicated and provider.get("status") == "unavailable":
        raise ValueError(COLLECTOR_UNAVAILABLE)
    if "auth_state" in provider and provider["auth_state"] != "signed_in":
        raise ValueError("provider sign-in state unknown")
    windows = quota.get("windows") if dedicated else quota["windows"]
    if quota["status"] in ("capped", "exhausted"):
        raise PoolUnavailable("pool " + quota["status"], pool, provider)
    if dedicated and not windows:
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
    if not dedicated and (type(slots) is not int or slots < 1):
        raise ValueError("missing measured pool capacity")
    resets = []
    if not windows:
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
            resets.append(min(times) + ttl)
    for window in windows:
        pct = window["pct_remaining"]
        reset = timestamp(window["resets_at"])
        if window["status"] in ("capped", "exhausted") or (number(pct) and pct == 0):
            raise PoolUnavailable("pool exhausted", pool, provider)
        if window["status"] != "ok" or not number(pct) or not 0 < pct <= 100 or reset <= now:
            raise ValueError("unknown or expired quota window")
        resets.append(reset)
    result = dict(id=pool, at=min(times), until=min(resets), verified=True,
                  free=DEDICATED_LIMIT if dedicated else slots,
                  harness=provider["harness"], model=provider["model"])
    if dedicated:
        result.update(provider_slots=None, local_limit=DEDICATED_LIMIT)
    if provider["harness"] == "pi":
        result["provider"] = provider["provider"]
    return result
