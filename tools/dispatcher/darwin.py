"""One enrolled native worker. Only new private servers are addressable."""
from __future__ import annotations

import fcntl
import base64
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "dispatcher"
from . import darwin_process, desktop, native_app, permit, scope, scratch, seatbelt, sync_local, workspace
from .layout import Layout


def private(path, *, file=False):
    info = path.lstat()
    kind = stat.S_ISREG(info.st_mode) and info.st_nlink == 1 if file else stat.S_ISDIR(info.st_mode)
    if (not kind or info.st_uid != os.geteuid() or info.st_mode & 0o077
            or path.resolve(strict=True) != path):
        raise ValueError("expected a private worker-owned path")
    return path


def enrollment(expected):
    home = Path.home()
    uid = os.geteuid()
    if (not desktop.accounts(expected) or platform.system() != "Darwin"
            or uid != expected["worker_uid"] or uid != os.getuid()
            or home != Path(pwd.getpwuid(uid).pw_dir) or home.resolve(strict=True) != home
            or home.stat().st_uid != uid
            or any(os.environ.get(k) for k in ("TMUX", "SSH_AUTH_SOCK"))):
        raise ValueError("invalid native login or forwarded session")
    marker = private(home / ".local/share/rally-tools/native.json", file=True)
    accounts = json.loads(marker.read_text())
    if not desktop.accounts(accounts) or accounts != expected:
        raise ValueError("worker account not enrolled")
    if desktop.existing_user(accounts):
        return marker
    if uid == Path("/dev/console").stat().st_uid or {0, 80}.intersection(os.getgroups() + [os.getegid()]):
        raise ValueError("dedicated non-admin worker account required")
    desktop_home = Path(pwd.getpwuid(accounts["desktop_uid"]).pw_dir).resolve(strict=True)
    if home.is_relative_to(desktop_home) or desktop_home.is_relative_to(home):
        raise ValueError("overlapping account homes")
    return marker


def authorize(native, tools=None):
    desktop.check_operation(platform.system(), "verify", native)
    if not native:
        raise ValueError("missing worker policy")
    marker = enrollment(native["accounts"])
    launcher = Path(native["launcher"])
    base = marker.parent / "releases"
    if (launcher.parents[1] != base or launcher.parent.resolve(strict=True) != launcher.parent
            or launcher.resolve(strict=True) not in (launcher.parent / "tools/rally_run.py",
                                                     launcher.parent / "tools/fh_run.py")
            or not os.access(launcher, os.X_OK) or tools is not None and tools != launcher.parent / "tools"):
        raise ValueError("unverified native release")
    return marker


def executable(name):
    if name == native_app.BINARY:
        binary = native_app.installed()
        if binary:
            return str(binary)
    path = shutil.which(name, path=seatbelt.PATH)
    if not path or not Path(path).is_absolute():
        raise ValueError("missing native tool")
    binary = Path(path).resolve(strict=True)
    if not any(binary.is_relative_to(root) for root in ("/usr", "/opt/homebrew", "/bin", "/Applications/Xcode.app")):
        raise ValueError("tool outside native installation")
    return str(binary)


def _compiler():
    """Avoid launching Xcode's SDK discovery on every desktop probe."""
    developer = Path(seatbelt.DEVELOPER_DIR)
    clang = developer / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
    sdk = developer / "Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"
    header = sdk / "usr/include/sys/types.h"
    if not clang.is_file() or not header.is_file():
        return ["/usr/bin/xcrun", "--no-cache", "--sdk", "macosx", "clang"]
    if not all(p.resolve(strict=True).is_relative_to(developer) for p in (clang, sdk, header)):
        raise ValueError("unexpected developer tool location")
    return [str(clang), "-isysroot", str(sdk), "-fno-modules"]


def verify(native, *, compile_check=False):
    marker = authorize(native)
    executable("tmux")
    directory, _ = scratch.desktop(Path.home())
    env = seatbelt.environment(directory, directory, directory, "inspection", "inspection")
    # A shared login must prove the compiler can fork with its actual UID load.
    shared = desktop.existing_user(native["accounts"])
    compile_check = compile_check or shared
    limits = darwin_process.limits(darwin_process.snapshot()) if shared else desktop.LIMITS
    if compile_check:
        command = _compiler() + ["-x", "c", "-fsyntax-only", "-"]
    else:
        command = ["/usr/bin/xcrun", "--no-cache", "--sdk", "macosx", "--show-sdk-path"]
    child = seatbelt.start(command, marker, env, probe=True, limits=limits)
    child.communicate(b"#include <sys/types.h>\nsize_t example(void) { return 1; }\n" if compile_check else b"")
    if child.returncode != 0:
        raise ValueError("native SDK unavailable in sandbox")
    result = dict(native=native, verified_limits=limits)
    if compile_check:
        result["compiler_verified"] = True
    return result


def check_target(request):
    if (request.get("mounts") or request.get("restored") or request["worker"] != platform.node()
            or request.get("scope", "worktree") != "worktree" or request.get("input_digest")
            or request.get("resume_id")):
        raise ValueError("invalid native target")


def reservation(request):
    grant = dict(workspace=request["workspace"], branch=request["branch"])
    if "order_id" in request:
        info = Path(request["workspace"]).lstat()
        grant.update(order_id=request["order_id"], device=info.st_dev, inode=info.st_ino)
    return grant


def new_workspace(request):
    """Create only a generated checkout. A retry may verify its own unused reservation."""
    work = workspace.order_path(request)
    project = work.parts[-3]
    Layout(Path.home()).workshop(project)
    parent = scope.STATE / "homes" / project
    home = parent / work.name
    grant = parent / (work.name + ".workspace.json")
    used = parent / (work.name + ".used")
    for directory in (scope.STATE, parent.parent, parent):
        if directory.resolve() != directory:
            raise ValueError("redirected native runtime directory")
        directory.mkdir(mode=0o700, exist_ok=True)
        private(directory)
    if used.exists() or used.is_symlink():
        raise ValueError("native workspace already used")
    if work.exists() or work.is_symlink():
        if not grant.exists() or json.loads(private(grant, file=True).read_text()) != reservation(request):
            raise ValueError("existing checkout has no matching order reservation")
        return
    if any(path.exists() or path.is_symlink() for path in (home, grant)):
        raise ValueError("existing native runtime cannot be reassigned")
    workspace.provision(request, fresh=True)
    permit.check_workspace(request, work)
    home.mkdir(mode=0o700)
    view = request.get("view")
    if view:
        # Empty registration roots need no files or credentials from the desktop.
        roots = view["skills"] if isinstance(view["skills"], list) else [view["skills"]]
        for spec in roots:
            (home / sync_local.relative(spec["directory"])).mkdir(mode=0o700, parents=True, exist_ok=True)
        registry = home / sync_local.relative(view["mcp"]["registry"])
        registry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    permit.write_once(grant, reservation(request))


def verify_workspace(request, marker):
    check_target(request)
    with marker.open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if "order_id" in request:
            new_workspace(request)
        validate_workspace(request)
        result = permit.verify_workspace(request["workspace"], request["branch"], request.get("mounts", {}))
        return dict(result, scope="worktree")


def validate_workspace(request, *, claimed_by=None):
    check_target(request)
    work = Layout(Path.home()).worktree(request["workspace"])
    if work.stat().st_uid != os.geteuid():
        raise ValueError("wrong worktree owner")
    project = work.parents[1]
    marker = (work / ".git").read_text().strip()
    gitdir = Path(marker.removeprefix("gitdir: "))
    if (not marker.startswith("gitdir: ") or len(gitdir.parents) < 4 or gitdir.resolve(strict=True) != gitdir
            or gitdir.parent.name != "worktrees" or gitdir.parents[1].name != ".git"
            or gitdir.parents[3] != project or gitdir.parents[2].name == "worktrees"
            or (gitdir / "gitdir").read_text().strip() != str(work / ".git")
            or (gitdir / "commondir").read_text().strip() != "../.."):
        raise ValueError("expected a worker-local linked checkout")
    home = private(private(scope.STATE) / "homes" / project.name / work.name)
    if "order_id" in request:
        if (workspace.order_path(request) != work or gitdir.parents[2] != workspace.repository(
                Layout(Path.home()), project.name, request.get("repo"))):
            raise ValueError("workspace linked to wrong clone")
    if "order_id" in request or desktop.existing_user(request["native"]["accounts"]):
        # An existing personal worktree is never eligible just because its branch matches.
        grant = private(home.parent / (work.name + ".workspace.json"), file=True)
        if json.loads(grant.read_text()) != reservation(request):
            raise ValueError("workspace not reserved for native execution")
    if request.get("view") is not None:
        harness = request["harness"]
        report = sync_local.inspect(home, {harness: request["view"]})[harness]
        if report["issues"] or report["missing"]:
            raise ValueError("isolated home registrations incomplete")
    claim = home.parent / (work.name + ".used")
    if claimed_by is not None:
        if json.loads(private(claim, file=True).read_text()) != dict(run=claimed_by):
            raise ValueError("unclaimed native workspace")
    elif claim.exists() or claim.is_symlink():
        raise ValueError("native workspace already used")
    return work, home


def occupied():
    """Count only incomplete local admissions. Never contact a default tmux server."""
    if not scope.STATE.exists():
        return []
    rows = []
    for folder in private(scope.STATE).iterdir():
        if re.fullmatch("[a-f0-9]{32}", folder.name):
            private(folder)
            record = folder / "finished.json"
            try:
                end = json.loads(private(record, file=True).read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                # A concurrent watcher may still be publishing its exit.
                end = {}
            if not isinstance(end, dict) or end.get("run") != folder.name or end.get("empty") is not True:
                rows.append(folder.name)
    return rows


def launch(args, argv, command, work, tools):
    run = args.run_id
    approval = permit.directory(run) / "approved.json"
    request = json.loads(private(approval, file=True).read_text())
    marker = authorize(request["native"], tools)
    if (args.restored or request["session"] != args.tmux or request["mib"] != args.memory_mib
            or request["harness"] != args.harness or str(work) != request["workspace"]):
        raise ValueError("wrong native launch")
    with marker.open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if len(occupied()) >= desktop.native_slots(request):
            raise ValueError("native slots occupied")
        work, home = validate_workspace(request)
        folder = scope.STATE / run
        tmp = folder / "tmp"
        socket = folder / "mux"
        if len(os.fsencode(socket)) >= 104:
            raise ValueError("private socket path too long")
        command = [executable(command[0]), *command[1:]]
        flags = ["--run-id", run, "--", *command]
        mux = executable("tmux")
        os.environ["PATH"] = seatbelt.PATH
        permit.consume(run, argv, work)
        permit.bind(run, flags)
        folder.mkdir(mode=0o700)
        tmp.mkdir(mode=0o700)
        permit.write_once(home.parent / (work.name + ".used"), dict(run=run))
        permit.write_once(folder / "starting.json", dict(argv=argv, flags=flags))
        env = seatbelt.environment(Path.home(), tmp, work, run, args.project)
        tmux = [mux, "-f", "/dev/null", "-S", str(socket), "new-session", "-d",
                "-s", args.tmux, "-c", str(work), sys.executable, "-I", "-B", str(Path(__file__).resolve()), run]
        subprocess.run(tmux, env=env, cwd=work, check=True, capture_output=True)
    print(json.dumps(dict(run=run, session=args.tmux, project=args.project, harnesses=[args.harness],
                          workdir=str(work), tmpdir=str(tmp))))
    return 0


def socket_identity(run):
    """Use only the socket inside this launcher's private run directory."""
    scope.unit(run)
    mux = private(scope.STATE / run) / "mux"
    info = mux.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
        raise ValueError("invalid private server socket")
    return dict(device=info.st_dev, inode=info.st_ino)


def terminal_binding(run, server, pane, child):
    """Record the pane leader and its confined child without querying a tmux server."""
    try:
        watcher = os.getpid()
        if (len(server) == 3 and int(server[1]) == os.getppid() and re.fullmatch(r"%[0-9]+", pane)
                and os.getsid(0) == watcher and os.getsid(child.pid) == watcher):
            return dict(socket=socket_identity(run), server=int(server[1]), pane=pane,
                        watcher=watcher, child=child.pid)
    except (OSError, ValueError):
        pass
    # An unavailable terminal must never prevent supervision of the running task.
    return None


def watch(run):
    admission = permit.directory(run)
    folder = private(scope.STATE / run)
    server = os.environ.pop("TMUX", "").rsplit(",", 2)
    pane = os.environ.pop("TMUX_PANE", "")
    if server[0] != str(folder / "mux"):
        raise ValueError("expected the assigned private server")
    request = json.loads(private(admission / "approved.json", file=True).read_text())
    native = request["native"]
    marker = authorize(native, Path(__file__).resolve().parents[1])
    data = json.loads(private(folder / "starting.json", file=True).read_text())
    argv, flags = data["argv"], data["flags"]
    os.environ["PATH"] = seatbelt.PATH
    recorded = argv[argv.index("--") + 2:]
    if "--encoded-brief" in argv[:argv.index("--")]:
        recorded[-1] = base64.b64decode(recorded[-1], validate=True).decode()
    if (not (admission / "claimed.json").is_file() or request["digest"] != permit.digest(argv)
            or flags[3] != executable(argv[argv.index("--") + 1])
            or json.loads((admission / "sandbox.json").read_text()) != permit.workload(flags)
            or flags[:3] != ["--run-id", run, "--"] or recorded != flags[4:]):
        raise ValueError("unapproved native workload")
    work, home = validate_workspace(request, claimed_by=run)
    if permit.check_workspace(request, Path.cwd()) != work:
        raise ValueError("native checkout changed")
    env = seatbelt.environment(home, private(folder / "tmp"), work, run, work.parents[1].name)
    monitor = darwin_process.Monitor(desktop.existing_user(native["accounts"]))
    permit.check_window(request, run)
    permit.write_once(folder / "watch.json", dict(at=time.time()))
    child = seatbelt.start(flags[3:], marker, env, limits=monitor.limits)
    entry = dict(run=run, at=time.time(), confined=True, native=native, limits=monitor.limits,
                 verification=permit.verification(request, flags))
    if entry["verification"]:
        entry["terminal"] = terminal_binding(run, server, pane, child)
    permit.write_once(admission / "entered.json", entry)
    end = monitor.drain(child)
    if end["code"]:
        end["failure"] = "native exit"
    elif end["peak_bytes"] > request["mib"] * scope.MIB:
        end["failure"] = "native memory budget exceeded"
    permit.write_once(folder / "finished.json", dict(end, run=run))
    return end["code"]


def status(native, run):
    admission = permit.directory(run)
    result = dict(run=run, native=native, admitted=(admission / "claimed.json").is_file(),
                  entered=permit.entered(run))
    if not result["admitted"] or not result["entered"]:
        return dict(result, unknown="native entry unconfirmed")
    approval = json.loads(private(admission / "approved.json", file=True).read_text())
    receipt = json.loads(private(admission / "entered.json", file=True).read_text())
    if approval["native"] != native or approval["run"] != run or receipt["native"] != native:
        raise ValueError("wrong native receipt")
    result.update(limits=receipt["limits"], budget_mib=approval["mib"], verification=receipt.get("verification"))
    final = scope.STATE / run / "finished.json"
    if final.exists():
        outcome = json.loads(private(final, file=True).read_text())
        if outcome["run"] != run or set(outcome) - {"run", "code", "peak_bytes", "empty", "ended", "failure"}:
            raise ValueError("invalid native exit")
        result.update(outcome)
    return result


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(watch(sys.argv[1]))
