"""Read the GLM Coding Plan windows for the receiver's exact Pi login and model."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import stat
import subprocess
import time

from .placement import number

HARNESS, PROVIDER, MODEL = "pi", "zai-coding-cn", "glm-5.4"
MINUTES = {3: (5, 300), 6: (1, 10080)}
MAX_BYTES = 65536


class Unavailable(ValueError):
    """Only fixed issue codes cross the probe boundary."""


def login_stamp():
    """Invalidate cached capacity on local replacement, without reading or hashing a secret."""
    directory = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent")
    try:
        info = (directory / "auth.json").lstat()
    except OSError:
        raise Unavailable("login") from None
    if (not directory.is_absolute() or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise Unavailable("login")
    return [info.st_ino, info.st_ctime_ns]


def _pi(directory, *args):
    # The credential stays in an anonymous pipe, never in argv, logs or the cache.
    return subprocess.run([HARNESS, *args], cwd=directory, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)


def _credential(directory):
    result = _pi(directory, "auth", "check", "--provider", PROVIDER, "--model", MODEL,
                 "--json", "--no-refresh", "--credentials")
    data = json.loads(result.stdout)
    secret = data.get("credentials")
    if (result.returncode != 0 or data.get("status") != "ready" or data.get("provider") != PROVIDER
            or data.get("authType") != "api_key" or not isinstance(secret, str)
            or not 0 < len(secret) <= 4096 or not secret.isascii() or not secret.isprintable() or " " in secret):
        raise Unavailable("login")
    return secret


def _quota(secret):
    # Pin the origin. Do not forward the credential through redirects or a roster-supplied URL.
    conn = http.client.HTTPSConnection("open.bigmodel.cn", timeout=6)
    try:
        conn.request("GET", "/api/monitor/usage/quota/limit",
                     headers={"Authorization": secret, "Accept": "application/json"})
        response = conn.getresponse()
        if response.status in (401, 403):
            raise Unavailable("auth")
        if response.status != 200:
            raise Unavailable("quota")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise Unavailable("quota")
        return json.loads(body)
    finally:
        conn.close()


def windows(data, now):
    """Require both token windows. The separate tool-call budget cannot authorize coding."""
    if data.get("success") is not True or type(data.get("code")) is not int or data["code"] != 200:
        raise Unavailable("quota")
    found = {}
    for limit in data["data"]["limits"]:
        unit = limit.get("unit")
        if unit == 5 and limit.get("type") == "TIME_LIMIT":
            continue
        if (limit.get("type") != "TOKENS_LIMIT" or type(unit) is not int or unit not in MINUTES
                or unit in found or type(limit.get("number")) is not int or limit["number"] != MINUTES[unit][0]):
            raise Unavailable("quota")
        used, reset = limit.get("percentage"), limit.get("nextResetTime")
        if not number(used) or used > 100:
            raise Unavailable("quota")
        window = dict(status="exhausted" if used == 100 else "ok", pct_remaining=100 - used,
                      window_minutes=MINUTES[unit][1])
        # After a reset the provider reports zero usage without a running
        # timer. A missing timer on a used window is never valid.
        if used == 0 and "nextResetTime" not in limit:
            window["idle"] = True
        elif type(reset) is int and now < reset / 1000 < 253402300800:
            window["resets_at"] = reset / 1000
        else:
            raise Unavailable("quota")
        found[unit] = window
    if found.keys() != MINUTES.keys():
        raise Unavailable("quota")
    return [found[unit] for unit in MINUTES]


def probe(directory):
    stamp = login_stamp()
    key = _credential(directory)
    catalog = _pi(directory, "--no-extensions", "--no-skills", "--no-prompt-templates",
                  "--no-themes", "--list-models", MODEL)
    if catalog.returncode or not any(line.split()[:2] == [PROVIDER, MODEL]
                                     for line in catalog.stdout.decode().splitlines()):
        raise Unavailable("model")
    result = _quota(key)
    if key != _credential(directory) or stamp != login_stamp():
        raise Unavailable("login_changed")
    measured = windows(result, time.time())
    return dict(harness=HARNESS, provider=PROVIDER, model=MODEL, login_stamp=stamp, auth_verified=True,
                model_verified=True, auth_state="signed_in", windows=measured,
                status="exhausted" if any(w["pct_remaining"] == 0 for w in measured) else "ok")
