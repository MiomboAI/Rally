#!/usr/bin/python3 -I
"""Landlock enforcement for the approved pane. Direct execution is refused.

Read access is unrestricted. Landlock write grants and capability drops
are inherited. A separate OS account is required against hostile same-user
code or a caller with access to unconfined privileged services.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
from pathlib import Path
import stat
import struct
import sys
import uuid

TOOLS = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, TOOLS)
from dispatcher import permit, worktree_git
from rally_policy import HARNESS_STATE, project_root, write_set  # noqa: E402

# landlock_create_ruleset / landlock_add_rule / landlock_restrict_self share these
# numbers on every Linux architecture (asm-generic, x86 and arm alike).
SYS_CREATE_RULESET, SYS_ADD_RULE, SYS_RESTRICT_SELF = 444, 445, 446
CREATE_RULESET_VERSION = 1
RULE_PATH_BENEATH = 1
PR_SET_NO_NEW_PRIVS, PR_CAPBSET_DROP, PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL = 38, 24, 47, 4
MIN_ABI = 3   # ABI 2 added REFER (cross-directory rename), ABI 3 added TRUNCATE.
FS = {name: 1 << bit for bit, name in enumerate((
    "EXECUTE", "WRITE_FILE", "READ_FILE", "READ_DIR", "REMOVE_DIR", "REMOVE_FILE", "MAKE_CHAR", "MAKE_DIR",
    "MAKE_REG", "MAKE_SOCK", "MAKE_FIFO", "MAKE_BLOCK", "MAKE_SYM", "REFER", "TRUNCATE"))}
# Handled = denied unless granted. Read, execute and device-ioctl rights stay unhandled (allowed).
WRITE_RIGHTS = sum(FS[n] for n in ("WRITE_FILE", "REMOVE_DIR", "REMOVE_FILE", "MAKE_CHAR", "MAKE_DIR", "MAKE_REG",
                                   "MAKE_SOCK", "MAKE_FIFO", "MAKE_BLOCK", "MAKE_SYM", "REFER", "TRUNCATE"))
# Device nodes are handled but never granted: a node made inside a grant would
# alias any device, the disk holding the home root included.
DIR_RIGHTS = WRITE_RIGHTS & ~(FS["MAKE_CHAR"] | FS["MAKE_BLOCK"])
FILE_RIGHTS = FS["WRITE_FILE"] | FS["TRUNCATE"]   # the only write rights a non-directory rule may carry
# Root capabilities that act beneath Landlock's path rules. SYS_ADMIN covers
# TIOCSTI into other terminals; SYS_RAWIO covers SCSI writes through a read-only
# disk descriptor. A confined process never needs any of them.
DROPPED_CAPABILITIES = {"LINUX_IMMUTABLE": 9, "SYS_MODULE": 16, "SYS_RAWIO": 17, "SYS_ADMIN": 21, "SYS_BOOT": 22,
                        "MKNOD": 27, "PERFMON": 38, "BPF": 39}
CAP_SETPCAP = 8
CAPABILITY_VERSION_3 = 0x20080522
EXIT_REFUSED, EXIT_NOT_EXECUTABLE, EXIT_NOT_FOUND = 125, 126, 127


class SandboxError(RuntimeError):
    """Confinement could not be established; the command must not run."""


_libc = ctypes.CDLL(None, use_errno=True)
_libc.syscall.restype = ctypes.c_long


def _syscall(number, *args):
    """libc syscall(2); integers travel as full-width longs, buffers and None as pointers."""
    result = _libc.syscall(ctypes.c_long(number), *(ctypes.c_long(a) if isinstance(a, int) else a for a in args))
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, f"syscall {number}: {os.strerror(error)}")
    return result


def _prctl(option, *args):
    return _libc.prctl(ctypes.c_int(option), *(ctypes.c_ulong(v) for v in (*args, 0, 0, 0, 0)[:4]))


def landlock_abi():
    """The kernel's Landlock ABI version; 0 when Landlock is absent or disabled."""
    if not sys.platform.startswith("linux"):
        return 0  # the syscall numbers below mean something else elsewhere
    try:
        return _syscall(SYS_CREATE_RULESET, None, 0, CREATE_RULESET_VERSION)
    except OSError:
        return 0


def _capabilities(header, data=None):
    """capget (data None) or capset; returns (effective, permitted, inheritable) as 64-bit masks."""
    buffer = data or ctypes.create_string_buffer(24)
    if (_libc.capset if data else _libc.capget)(header, buffer) != 0:
        raise SandboxError(f"cap{'set' if data else 'get'} failed: {os.strerror(ctypes.get_errno())}")
    e0, p0, i0, e1, p1, i1 = struct.unpack("=6I", buffer.raw)
    return e0 | e1 << 32, p0 | p1 << 32, i0 | i1 << 32


def drop_capabilities():
    """Remove DROPPED_CAPABILITIES for good: bounding set when permitted, then effective/permitted/inheritable."""
    mask = sum(1 << bit for bit in DROPPED_CAPABILITIES.values())
    header = ctypes.create_string_buffer(struct.pack("=Ii", CAPABILITY_VERSION_3, 0), 8)
    effective, permitted, inheritable = _capabilities(header)
    if effective & 1 << CAP_SETPCAP:
        for bit in DROPPED_CAPABILITIES.values():
            if _prctl(PR_CAPBSET_DROP, bit) != 0 and ctypes.get_errno() != errno.EINVAL:   # EINVAL: unknown here
                raise SandboxError(f"PR_CAPBSET_DROP failed: {os.strerror(ctypes.get_errno())}")
    sets = [value & ~mask for value in (effective, permitted, inheritable)]
    packed = struct.pack("=6I", *(v & 0xFFFFFFFF for v in sets), *(v >> 32 for v in sets))
    _capabilities(header, ctypes.create_string_buffer(packed, 24))
    _prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL)   # absent on old kernels; then nothing is ambient
    # With no_new_privs set, exec can never regain what permitted no longer holds.
    if any(value & mask for value in _capabilities(header)):
        raise SandboxError("capabilities survived the drop; refusing to run")


def confine(paths):
    """Irrevocably restrict this process (and its future children) to writing beneath ``paths``."""
    abi = landlock_abi()
    if abi < MIN_ABI:
        raise SandboxError(f"Landlock ABI {abi} is unavailable or older than {MIN_ABI}; refusing to run unconfined")
    try:
        ruleset = _syscall(SYS_CREATE_RULESET, ctypes.create_string_buffer(struct.pack("=Q", WRITE_RIGHTS), 8), 8, 0)
    except OSError as exc:
        raise SandboxError(f"Landlock ruleset creation failed: {exc}") from exc
    try:
        for path in paths:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except FileNotFoundError:
                continue  # vanished since derivation: ungranted means denied, never wider
            try:
                rights = DIR_RIGHTS if stat.S_ISDIR(os.fstat(fd).st_mode) else FILE_RIGHTS
                rule = struct.pack("=Qi", rights, fd)  # packed struct landlock_path_beneath_attr
                _syscall(SYS_ADD_RULE, ruleset, RULE_PATH_BENEATH, ctypes.create_string_buffer(rule, len(rule)), 0)
            finally:
                os.close(fd)
        if _prctl(PR_SET_NO_NEW_PRIVS, 1) != 0:
            raise SandboxError(f"PR_SET_NO_NEW_PRIVS failed: {os.strerror(ctypes.get_errno())}")
        _syscall(SYS_RESTRICT_SELF, ruleset, 0)
    except OSError as exc:
        raise SandboxError(f"Landlock setup failed: {exc}") from exc
    finally:
        os.close(ruleset)
    drop_capabilities()
    return abi


def preflight(home, placement=None):
    """Refusals knowable before anything starts: Landlock support, and where the enforcement code lives.

    The code that confines a launch must not be writable by any confined
    process: not inside a project workshop (a lane of that project could
    rewrite it, and a branch switch changes it), and not beneath a grant of
    this launch.
    """
    abi = landlock_abi()
    if abi < MIN_ABI:
        raise SandboxError(f"Landlock ABI {abi} is unavailable or older than {MIN_ABI}; refusing to run unconfined")
    code = Path(TOOLS)
    # Both roots when they differ: the fleet root and the coordinator root
    # (one root on a fleet machine). The enforcement code must lie outside
    # every project workshop, wherever this machine keeps them.
    selected = Path(placement.workshop).parent if placement else project_root(home)
    roots = sorted({selected, Path(home, "projects")}) + [
        Path(g.path) for g in (placement.grants if placement else ()) if os.path.isdir(g.path)]
    for root in roots:
        if code.is_relative_to(os.path.realpath(root)):
            raise SandboxError(f"enforcement code {code} lies inside {root}, where confined work can rewrite it; "
                               "run rally-run/rally-sandbox from the machine's pinned Rally tools")
    return abi


def assert_home_refuses(home):
    """Fail closed unless a new file in the home root is now refused."""
    probe = Path(home, f".rally-sandbox-probe-{uuid.uuid4().hex}")
    try:
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600))
    except PermissionError:
        return
    except OSError as exc:
        raise SandboxError(f"home-root probe inconclusive: {exc}") from exc
    probe.unlink()
    raise SandboxError("home root still accepts new files after confinement; refusing to run")


def make_tool_home(placement):
    """Create the project's tool home. Runs before confinement, safely: no confined process can write its parent."""
    os.makedirs(placement.tool_home, mode=0o700, exist_ok=True)
    for path in (os.path.dirname(placement.tool_home), placement.tool_home):
        info = os.lstat(path)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise SandboxError(f"tool home {path} must be a real directory owned by this user")


def prepare(placement):
    """Create granted state directories. Runs confined, so a planted symlink cannot redirect it."""
    for directory in placement.ensure:
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            print(f"rally-sandbox: note: cannot create {directory}: {exc}", file=sys.stderr)

def enter(placement, environ, home):
    """Check, confine, provision and probe; return the environment the confined command must run with."""
    preflight(home, placement)
    make_tool_home(placement)
    if placement.git:
        placement.git.prepare(home)
    abi = confine(g.path for g in placement.grants)
    prepare(placement)
    assert_home_refuses(home)
    env = worktree_git.clean(environ) if placement.git else dict(environ)
    env.update(placement.env)
    env.update(RALLY_PROJECT=placement.project, RALLY_SANDBOX=f"landlock-abi{abi}",
               FH_PROJECT=placement.project, FH_SANDBOX=f"landlock-abi{abi}")
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rally-sandbox", description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", required=True, help="owning project slug under the registered projects root")
    parser.add_argument("--tmpdir", required=True, help="existing per-task scratch directory")
    parser.add_argument("--harness", action="append", default=[], choices=sorted(HARNESS_STATE),
                        help="a harness the command runs; grants that harness's own state (repeatable)")
    parser.add_argument("--home", default=os.path.expanduser("~"), help="machine home root (default: ~)")
    parser.add_argument("--scope", choices=["worktree", "read-only"])
    parser.add_argument("--run-id", help="dispatcher run inside its verified scope")
    parser.add_argument("--explain", action="store_true", help="print the derived write set and exit")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- command [args...]")
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    home = os.path.abspath(args.home)
    try:
        if args.explain:
            placement = write_set(home, args.project, args.tmpdir, args.harness)
            print(json.dumps(dict(placement.as_dict(), landlock_abi=landlock_abi(), minimum_abi=MIN_ABI), indent=2))
            return 0
        if not command:
            parser.error("a command is required after --")
        if not args.run_id or Path(home) != Path.home():
            raise ValueError("use Rally for fleet work")
        with permit.enter(args.run_id, argv) as mounts:
            placement = write_set(home, args.project, args.tmpdir, args.harness, mounts=mounts,
                                  access=args.scope, run=args.run_id, workspace=Path.cwd())
            env = enter(placement, os.environ, home)
    except (SandboxError, ValueError, OSError) as exc:
        print(f"rally-sandbox: refusing to run: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    try:
        os.execvpe(command[0], command, env)
    except FileNotFoundError:
        print(f"rally-sandbox: {command[0]}: command not found", file=sys.stderr)
        return EXIT_NOT_FOUND
    except OSError as exc:
        print(f"rally-sandbox: {command[0]}: {exc}", file=sys.stderr)
        return EXIT_NOT_EXECUTABLE


if __name__ == "__main__":
    sys.exit(main())
