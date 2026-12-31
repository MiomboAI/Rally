"""Native execution policy. Only the isolated child inherits these restrictions."""
from __future__ import annotations

import json
import os
import subprocess

from . import desktop, native_app


PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
EXEC = "/usr/bin/sandbox-exec"
DEVELOPER_DIR = "/Applications/Xcode.app/Contents/Developer"
# The supervisor's Python may depend on paths outside the sandbox. Use
# Xcode's interpreter directly so the bootstrap needs no xcrun cache writes.
BOOTSTRAP_PYTHON = DEVELOPER_DIR + "/usr/bin/python3"
PROFILE = """
(version 1)
(deny default)
(allow process-fork process-exec)
(allow signal process-info* (target same-sandbox))
(allow sysctl-read (sysctl-name-prefix "hw.") (sysctl-name-prefix "machdep.cpu.")
    (sysctl-name "kern.osrelease") (sysctl-name "kern.ostype") (sysctl-name "kern.osversion")
    (sysctl-name "kern.osproductversion") (sysctl-name "kern.argmax")
    (sysctl-name "kern.hostname") (sysctl-name "kern.maxfilesperproc"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo")
    (global-name "com.apple.SystemConfiguration.DNSConfiguration")
    (global-name "com.apple.mDNSResponder") (global-name "com.apple.trustd.agent"))
(allow file-read* file-map-executable
    (subpath "/System") (subpath "/usr") (subpath "/bin") (subpath "/sbin")
    (subpath "/Library/Developer") (subpath "/Library/Apple")
    (subpath "/Applications/Xcode.app") (subpath "/opt/homebrew")
    (subpath "/private/var/select")
    (subpath "/private/etc") (subpath "/private/var/db/xcode_select_link")
    (subpath "/private/var/db/timezone") (subpath "/private/var/db/dyld")
    (subpath (param "WORK")) (subpath (param "HOME")) (subpath (param "TMP")))
(allow file-read-metadata (literal "/") (literal "/Applications") (literal "/Library"))
; The loader reads the root inode. Xcode checks its system preferences.
(allow file-read-data (literal "/"))
(allow file-read* (literal "/Library/Preferences/com.apple.dt.Xcode.plist"))
(allow file-read* (literal "/dev/random") (literal "/dev/urandom"))
(allow file-read* file-write-data file-ioctl
    (literal (param "PANE")) (literal "/dev/null") (literal "/dev/tty"))
(allow file-write-create file-write-data file-write-mode
    (subpath (param "WORK")) (subpath (param "HOME")) (subpath (param "TMP")))
(allow network-outbound (remote tcp "*:443"))
(deny network-outbound (remote ip "localhost:*"))
(deny file-write-unlink)
"""

# A fixed bootstrap runs inside the policy. No project import, agent code or
# untrusted argv is interpreted until the denial probe and readbacks succeed.
ENTRY = """
import json, os, resource, sys
fd, marker, settings = sys.argv[1:4]
limits = json.loads(settings)
for name, key in (("files", resource.RLIMIT_NOFILE), ("processes", resource.RLIMIT_NPROC),
                  ("core", resource.RLIMIT_CORE)):
    pair = (limits[name], limits[name])
    resource.setrlimit(key, pair)
    if resource.getrlimit(key) != pair:
        raise SystemExit(125)
if os.getpriority(os.PRIO_PROCESS, 0) < limits["nice"]:
    raise SystemExit(125)
for mode in (os.O_RDONLY, os.O_WRONLY):
    try:
        os.close(os.open(marker, mode))
    except PermissionError:
        continue
    raise SystemExit(125)
os.write(int(fd), b"verified")
os.close(int(fd))
os.execv(sys.argv[4], sys.argv[4:])
"""


def environment(home, tmp, work, run, project):
    return dict(PATH=PATH, HOME=str(home), TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp),
                PWD=str(work), RALLY_TASK=run, RALLY_PROJECT=project, RALLY_WORKDIR=str(work),
                FH_TASK=run, FH_PROJECT=project, FH_WORKDIR=str(work),
                DEVELOPER_DIR=DEVELOPER_DIR,
                LANG="en_US.UTF-8", TERM="xterm-256color", GIT_OPTIONAL_LOCKS="0")


def start(command, marker, env, *, probe=False, limits=desktop.LIMITS):
    """Return only a child that has closed its private admission channel."""
    tty = "/dev/null" if probe else os.ttyname(0)
    if not probe and (not os.isatty(1) or os.ttyname(1) != tty):
        raise ValueError("expected an interactive pane")
    params = dict(WORK=env["PWD"], HOME=env["HOME"], TMP=env["TMPDIR"], PANE=tty)
    # Lower only the new child's priority before confinement. Keep scheduling
    # changes denied inside the sandbox and verify the inherited value in ENTRY.
    argv = ["/usr/bin/nice", "-n", str(limits["nice"]), EXEC]
    for key, value in params.items():
        argv.extend(["-D", f"{key}={value}"])
    grants, policy = native_app.configure(command[0], env, PROFILE)
    argv += grants + ["-p", policy, BOOTSTRAP_PYTHON, "-I", "-B", "-S", "-c", ENTRY]
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as receipt:
        # Probe output is the return code only; tool diagnostics on stderr
        # must not contaminate the worker's framed JSON reply.
        with os.fdopen(writer, "wb"):
            child = subprocess.Popen([*argv, str(writer), str(marker), json.dumps(limits), *command],
                                     pass_fds=(writer,), cwd=env["PWD"], env=env,
                                     stdin=subprocess.PIPE if probe else None,
                                     stdout=subprocess.DEVNULL if probe else None,
                                     stderr=subprocess.DEVNULL if probe else None)
        if receipt.read(9) != b"verified":
            child.communicate()
            raise ValueError("native sandbox verification failed")
    return child
