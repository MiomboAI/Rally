"""Short-lived helpers get an independent working directory and temp environment."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys
import tempfile


def desktop(home):
    """Reuse one private directory for desktop observations without a cleanup step."""
    path = home
    for part in (".local", "state", "rally", "worker-scratch"):
        path /= part
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("untrusted desktop scratch path")
    if info.st_mode & 0o077:
        raise ValueError("desktop scratch must be private")
    return path, {key: str(path) for key in ("PWD", "TMPDIR", "TMP", "TEMP")}


@contextmanager
def private():
    if sys.platform == "darwin":
        yield desktop(Path.home())
        return
    # Never derive this from a caller's cwd or possibly home-pointing TMPDIR.
    path = Path(tempfile.mkdtemp(prefix="rally-helper-", dir="/tmp")).resolve()
    try:
        yield path, {key: str(path) for key in ("PWD", "TMPDIR", "TMP", "TEMP")}
    finally:
        # A helper may have left evidence. Only discard an empty scratch directory.
        # Cleanup must never make a completed transport look like a failed send.
        try:
            path.rmdir()
        except OSError:
            pass
