"""Verify a private review and publish a new file at the requester's path."""
from __future__ import annotations

import base64
import errno
import os
import uuid

from . import mailbox, packets

NO_LINKS = (errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENOSYS, errno.EMLINK)


def _publish(path, data):
    """Prefer a hard link, with exclusive rename for filesystems without links."""
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        name = ".review-" + uuid.uuid4().hex
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as staged:
                if os.fstat(staged.fileno()).st_mode & 0o077:
                    raise ValueError("Choose an output directory that supports private files.")
                staged.write(data)
                staged.flush()
                os.fsync(staged.fileno())
            try:
                os.link(name, path.name, src_dir_fd=directory, dst_dir_fd=directory)
            except OSError as exc:
                if exc.errno not in NO_LINKS and not isinstance(exc, PermissionError):
                    raise
                mailbox._rename_new(directory, name, path.name)
                name = None
        finally:
            if name is not None:
                os.unlink(name, dir_fd=directory)
    finally:
        os.close(directory)


def save(path, task, reply):
    if "error" in reply:
        error = dict(error=reply["error"], unavailable=reply.get("unavailable", {}))
        if reply.get("fallback"):
            error["fallback"] = reply["fallback"]
        return error
    value = reply.get("result")
    if reply.get("task") != task or not isinstance(value, dict):
        raise ValueError("no verified result for the requested task")
    encoded = value.get("content")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((packets.RETURN_LIMIT + 2) // 3):
        raise ValueError("missing or oversized review content (maximum 16 KiB)")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError("invalid base64 review content") from None
    if len(data) > packets.RETURN_LIMIT:
        raise ValueError("review exceeds the 16 KiB return limit")
    for field in ("length", "bytes"):
        if field in value and (type(value[field]) is not int or value[field] != len(data)):
            raise ValueError("review length mismatch")
    digest = packets.digest(data)
    if digest != value.get("sha256"):
        raise ValueError("review SHA-256 mismatch")

    try:
        _publish(path, data)
    except FileExistsError:
        raise ValueError(f"output already exists at {path}, choose a new file") from None
    except FileNotFoundError:
        raise ValueError(f"output directory does not exist at {path.parent}") from None
    return dict(task=task, output=str(path), bytes=len(data), sha256=digest)
