"""Stable session incarnation and digest shared by launch, audit and registration."""
import hashlib
import json
import re

IDENTITY_FIELDS = ("machine", "uid", "socket_path", "boot_id", "server_pid",
                   "server_start_ticks", "session_id", "session_created")


def digest(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    return hashlib.sha256(payload.encode()).hexdigest()


def identity_errors(identity):
    if not isinstance(identity, dict) or set(identity) != set(IDENTITY_FIELDS):
        return ["identity must include the complete immutable server/session incarnation"]
    errors = []
    for field in ("uid", "server_pid", "server_start_ticks", "session_created"):
        value = identity[field]
        if type(value) is not int or value < 0 or (field != "uid" and value == 0):
            errors.append("invalid identity " + field)
    for field in ("machine", "socket_path", "boot_id", "session_id"):
        if not isinstance(identity[field], str) or not identity[field].strip():
            errors.append("invalid identity " + field)
    if not re.fullmatch(r"\$[0-9]+", str(identity["session_id"])):
        errors.append("invalid tmux session_id")
    return errors


def identity_key(identity):
    errors = identity_errors(identity)
    if errors:
        raise ValueError("; ".join(errors))
    return digest(identity)
