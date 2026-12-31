"""Worker end of a guarded revision audit or update. No service or lane starts."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import tempfile


WORKER = Path("tools/dispatcher/worker.py")
SCOPE = Path("templates/rally-lane.scope.in")
RUN = Path("tools/rally_run.py")
# fh-run is the pre-rename launcher name; releases keep it as a
# compatibility symlink throughout the transition described in docs/rollout.md.
LEGACY_RUN = Path("tools/fh_run.py")
LAUNCHERS = ("rally-run", "fh-run")


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], timeout=30)


LEGACY_SCOPE = Path("templates/fh-lane.scope.in")


def generation(files):
    """(launcher names, script) for a release tree, either generation.

    Pre-rename releases ship only fh-run -> tools/fh_run.py; renamed
    releases ship rally-run plus the fh-run compatibility symlink.
    Rollback to a pre-rename revision must keep working."""
    if RUN in files:
        return LAUNCHERS, RUN
    return ("fh-run",), LEGACY_RUN


def manifest(revision):
    """Git object names bind both the checkout and launcher to the requested commit."""
    files = {}
    for row in git("ls-tree", "-rz", revision, "--", "tools",
                   str(SCOPE), str(LEGACY_SCOPE)).split(b"\0"):
        if not row:
            continue
        header, name = row.decode().split("\t", 1)
        mode, kind, oid = header.split()
        path = Path(name)
        if (path.is_absolute() or ".." in path.parts or kind != "blob"
                or mode not in ("100644", "100755")):
            raise ValueError("unsupported release entry")
        files[path] = (oid, mode == "100755")
    launchers, script = generation(files)
    scope = SCOPE if script == RUN else LEGACY_SCOPE
    if not {WORKER, script, scope}.issubset(files) or not files[script][1]:
        raise ValueError("incomplete tools tree")
    return files


def verify(directory, files):
    for path, (oid, executable) in files.items():
        item = directory / path
        if not item.is_file() or item.resolve(strict=True) != item:
            raise ValueError(f"missing or unexpected file at {path}")
        data = item.read_bytes()
        digest = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        if oid != digest or executable != bool(item.stat().st_mode & stat.S_IXUSR):
            raise ValueError(f"file content or mode differs from git at {path}")


INSTALL_RECORD = "installation.json"
RECORD = {"product": "rally", "format": 1}


def verify_record(marker):
    info = marker.lstat()
    if (not stat.S_ISREG(info.st_mode) or marker.resolve(strict=True) != marker
            or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1
            or json.loads(marker.read_text()) != RECORD):
        raise ValueError(f"invalid private install receipt at {marker}")
    return marker


def installation(base):
    """Accept an existing tools installation or the explicit local install receipt."""
    for legacy in (base / RUN, base / LEGACY_RUN):
        if legacy.is_file():
            return legacy
    try:
        return verify_record(base / INSTALL_RECORD)
    except FileNotFoundError:
        raise ValueError("No Rally installation found. Run python3 -I tools/install.py first.") from None


def launcher(home, revision, files, apply, *, enrollment=None):
    base = home / ".local/share/rally-tools"
    # An explicitly enrolled desktop already runs the verified checkout.
    # Publish only its versioned copy, without installing a global launcher.
    installed = installation(base) if enrollment is None else enrollment
    if installed.resolve(strict=True) != installed or not installed.is_file():
        raise ValueError("missing existing tool installation")
    return publish(base, revision, files, apply, lock=installed)


def publish(base, revision, files, apply, *, lock):
    """Build and verify a versioned snapshot without changing an active pin."""
    releases = base / "releases"
    target = releases / revision
    if target.resolve() != target:
        raise ValueError("release directory must not be redirected")
    if apply and not target.exists():
        releases.mkdir(mode=0o700, exist_ok=True)
        staged = Path(tempfile.mkdtemp(prefix=".stage-", dir=releases))
        directories = {parent for path in files for parent in path.parents if parent != Path(".")}
        for directory in sorted(directories, key=lambda p: len(p.parts)):
            (staged / directory).mkdir(mode=0o700)
        for path, (_, executable) in files.items():
            item = staged / path
            with item.open("xb") as stream:
                stream.write(git("show", f"{revision}:{path}"))
            item.chmod(0o700 if executable else 0o600)
        verify(staged, files)
        names, script = generation(files)
        for name in names:
            (staged / name).symlink_to(script)
        # Serialize publication and preserve even an incomplete existing release.
        with lock.open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            if not target.exists() and not target.is_symlink():
                staged.rename(target)
    verify(target, files)
    names, script = generation(files)
    link = target / names[0]
    links = {target / name for name in names}
    for item in (target, *target.rglob("*")):
        if item in links:
            continue
        info = item.lstat()
        path = item.relative_to(target)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022 or item.is_symlink():
            raise ValueError(f"unsafe ownership, permissions or link in release at {path}")
        if path in files:
            continue
        cache = item.parent.name == "__pycache__" and item.suffix == ".pyc" and item.is_file()
        if item.is_symlink() or not (item.is_dir() or cache):
            raise ValueError(f"unexpected release entry at {path}")
    for name in names:
        candidate = target / name
        if (not candidate.is_symlink() or os.readlink(candidate) != str(script)
                or not os.access(candidate, os.X_OK)):
            raise ValueError("unverified launcher")
    return str(link)


def check(revision, apply, stage=False, native=None):
    canonical = Path.home() / "projects/rally/Rally"
    checkout = canonical.parent / "worktrees" / ("Rally+candidate-" + revision) if stage else canonical
    if (not re.fullmatch("[0-9a-f]{40}", revision) or Path.cwd() != checkout
            or git("branch", "--show-current").strip() != (b"" if stage else b"main")
            or git("rev-parse", "HEAD").decode().strip() != revision
            or git("status", "--porcelain", "--untracked-files=normal")):
        raise ValueError("expected a clean checkout at the requested revision")
    if stage:
        common = Path(git("rev-parse", "--git-common-dir").decode().strip()).resolve()
        if (not (checkout / ".git").is_file() or (checkout / ".git").is_symlink()
                or common != canonical / ".git"):
            raise ValueError("candidate is not linked to the canonical clone")
    elif not (canonical / ".git").is_dir():
        raise ValueError("expected canonical checkout")
    files = manifest(revision)
    verify(checkout, files)
    system = platform.system()
    if system not in ("Linux", "Darwin"):
        raise ValueError("unexpected platform")
    enrollment = None
    if native is not None:
        if system != "Darwin":
            raise ValueError("native release requires Darwin")
        sys.path.insert(0, str(checkout / "tools"))
        from dispatcher import darwin, desktop
        if not desktop.accounts(native):
            raise ValueError("invalid native accounts")
        marker = darwin.enrollment(native)
        if desktop.existing_user(native):
            enrollment = marker
    publish = system == "Linux" or native is not None
    command = launcher(Path.home(), revision, files, apply or stage, enrollment=enrollment) if publish else None
    return dict(ok=True, os=system, worker_name=platform.node(), worker=str(checkout / WORKER),
                launcher=command, revision=revision, files=len(files),
                tree=git("rev-parse", revision + "^{tree}").decode().strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--native", type=json.loads)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--stage", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(check(args.revision, args.apply, args.stage, args.native)))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)))
