"""Guarded helpers accept either an argv command or a framed RUN request."""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import subprocess

from . import scratch


def _tail(raw, limit=800):
    text = raw.decode(errors="replace").strip() if isinstance(raw, bytes) else str(raw or "").strip()
    return " ".join(text.split())[-limit:]


def invoke(command, *, data=None, timeout=30):
    with scratch.private() as (directory, overrides):
        result = subprocess.run(command, input=data, capture_output=True, timeout=timeout,
                                cwd=directory, env={**os.environ, **overrides}, umask=0o077)
    if result.returncode:
        detail = _tail(result.stderr) or _tail(result.stdout)
        raise RuntimeError(
            f"command failed rc={result.returncode}" + (f": {detail}" if detail else ""))
    return result.stdout


def framed(helper, line, timeout):
    if "\n" in line or "\r" in line:
        raise ValueError("expected one helper line")
    wire = invoke(helper, data=("RUN " + line + "\nEXIT\n").encode(), timeout=timeout)
    header, sep, body = wire.partition(b"STDOUT:")
    if not sep:
        header, sep, body = wire.partition(b"STDERR:")
    rc = re.search(rb"RC=\s*(-?\d+)", header)
    if not sep or not rc or int(rc[1]) or b"__END__" not in body:
        detail = _tail(body.rsplit(b"__END__", 1)[0])
        raise ValueError(
            "guarded helper failed or returned incomplete evidence"
            + (f" rc={rc[1].decode() if rc else '?'}: {detail}" if detail else ""))
    return body.rsplit(b"__END__", 1)[0].strip().removeprefix(b"\\n").removesuffix(b"\\n").strip()


def remote(node, op, args=None, *, data=None, binary=False, timeout=30):
    request = dict(args or {})
    helper = node["helper"]
    text = node.get("protocol") == "run"
    if text and data is not None:
        if op == "proof-restore" and len(data) <= 8192:
            # Only the public synthetic counter may appear in a RUN line.
            request["counter_bundle"] = base64.b64encode(data).decode()
        else:
            helper = node["stream_helper"]
            text = False
    if text and binary:
        request["text_output"] = True
    line = shlex.join(["python3", "-I", node["worker"], op, json.dumps(request, separators=(",", ":"))])
    if text:
        output = framed(helper, line, timeout)
        if binary:
            return base64.b64decode(json.loads(output)["bundle"], validate=True)
    else:
        output = invoke([*helper, line], data=data, timeout=timeout)
    return output if binary else json.loads(output)
