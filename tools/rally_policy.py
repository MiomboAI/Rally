"""Worker write grants for a single project and its declared harness."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat

from dispatcher.layout import Layout
from dispatcher.worktree_git import PrivateGit, location
from rally_adapters import HARNESS_STATE


def project_root(home):
    return Path(home, "projects")


TOOL_HOME = Path(".cache", "rally-sandbox")   # one directory per project beneath it
LEGACY_TOOL_HOME = Path(".cache", "fh-sandbox")   # pre-rename name, soak compat


def tool_home_base(home):
    """Existing pre-rename cache keeps serving until it is moved.

    A symlink would fail the real-directory checks (and mailbox
    O_NOFOLLOW opens), so fall back to the legacy directory while it
    is the only one present; new installs get rally-sandbox."""
    if os.path.lexists(home / TOOL_HOME) or not os.path.lexists(home / LEGACY_TOOL_HOME):
        return home / TOOL_HOME
    return home / LEGACY_TOOL_HOME
# Terminal, shared-memory and runtime-socket locations every interactive tool needs.
DEVICE_FILES = ("/dev/null", "/dev/zero", "/dev/full", "/dev/random", "/dev/urandom", "/dev/tty", "/dev/ptmx")
RUNTIME_TREES = ("/dev/pts", "/dev/shm")
# A scratch directory outside the workshop must be a
# private directory inside one of these (or /run/user/<uid>), never the root itself.
TEMP_ROOTS = ("/tmp", "/var/tmp", "/dev/shm")
# Loose home-root dotfiles that tools rewrite by temp-file-and-rename inside $HOME.
# A confined process cannot create files in the home root, so each is redirected
# into granted state when it is unset or points at the home root.
STATE_REDIRECTS = (("HISTFILE", "bash/history"), ("PYTHON_HISTORY", "python/history"),
                   ("NODE_REPL_HISTORY", "node/repl_history"), ("LESSHISTFILE", "less/history"))
# Variables that move a tool's writable state into the tool home (variable, subdirectory).
TOOL_HOME_VARIABLES = (("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state"), ("npm_config_cache", "npm"),
                       ("GRADLE_USER_HOME", "gradle"))
SCRATCH_VARIABLES = ("TMPDIR", "TMP", "TEMP")


def _real_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


@dataclass(frozen=True)
class Grant:
    path: str    # absolute; a directory grants its whole hierarchy, a file only itself
    why: str


@dataclass(frozen=True)
class WriteSet:
    project: str
    harnesses: tuple
    workshop: str
    tmpdir: str
    tool_home: str   # confined work's own tool home; created before confinement (its parent stays read-only)
    grants: tuple    # Grant, in derivation order
    env: dict        # environment overrides for the confined process
    ensure: tuple    # granted state directories to create once confined
    notes: tuple     # declared locations deliberately not granted, and why
    git: PrivateGit | None = None

    def as_dict(self):
        return {"project": self.project, "harnesses": list(self.harnesses), "workshop": self.workshop,
                "tmpdir": self.tmpdir, "tool_home": self.tool_home,
                "grants": [{"path": g.path, "why": g.why} for g in self.grants],
                "env": dict(self.env), "ensure": list(self.ensure),
                "notes": list(self.notes)}


def _scratch_problem(resolved, home, workshop_path, uid):
    """Why a resolved directory may not serve as one launch's scratch, or None."""
    if resolved.is_relative_to(workshop_path.resolve()):
        return None
    home = Path(os.path.realpath(home))
    if not resolved.is_relative_to(home) and resolved not in home.parents:   # a home under /tmp stays a home
        for root in (*TEMP_ROOTS, f"/run/user/{uid}"):
            real = Path(os.path.realpath(root))
            if resolved != real and resolved.is_relative_to(real):
                return None
    return (f"tmpdir {resolved} must be a dedicated directory inside the workshop, or a "
            f"temp root ({', '.join(TEMP_ROOTS)}, /run/user/{uid})")


def scratch(tmpdir, home, workshop_path, uid=None):
    """A per-launch scratch directory: an existing real directory no one else's files share."""
    uid = os.getuid() if uid is None else uid
    path = Path(tmpdir)
    if not path.is_absolute() or not _real_dir(path):
        raise ValueError(f"tmpdir {tmpdir} must be an existing, absolute, non-symlink directory")
    resolved = path.resolve()
    problem = _scratch_problem(resolved, home, workshop_path, uid)
    if problem:
        raise ValueError(problem)
    if not resolved.is_relative_to(workshop_path.resolve()):
        info = os.stat(resolved)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(f"tmpdir {resolved} must be private to its owner (mode 0700), as rally-run creates it")
    return path


def scratch_base(home, workshop_path, environ, uid=None):
    """Where a launcher creates a per-launch scratch directory: $TMPDIR if it may hold one, else /tmp."""
    uid = os.getuid() if uid is None else uid
    for candidate in (environ.get("TMPDIR"), "/tmp"):
        if candidate and os.path.isabs(candidate) and _real_dir(candidate):
            child = Path(candidate).resolve() / "rally-scratch"
            if not _scratch_problem(child, home, workshop_path, uid):
                return Path(candidate)
    raise ValueError("no usable base for a per-task scratch directory ($TMPDIR or /tmp)")


def write_set(home, project, tmpdir, harnesses=(), environ=None, uid=None, *, mounts=None, access=None, run=None, workspace=None):
    """Everything a process launched for ``project``, running ``harnesses``, may create, write, rename or delete."""
    environ = dict(os.environ if environ is None else environ)
    uid = os.getuid() if uid is None else uid
    harnesses = tuple(dict.fromkeys(harnesses))
    unknown = [h for h in harnesses if h not in HARNESS_STATE]
    if unknown:
        raise ValueError(f"no declared state for harness {', '.join(unknown)} (declared: {', '.join(HARNESS_STATE)})")
    home = Path(home)
    layout = Layout(home, mounts)
    shop = layout.workshop(project)
    tmp = scratch(tmpdir, home, shop, uid)
    grants = [Grant(str(shop.resolve()), "project workshop"), Grant(str(tmp.resolve()), "per-task scratch")]
    grants.extend(Grant(str(v), "declared project volume") for v in layout.volumes(project))
    git = None
    if access:
        from dispatcher import scope
        scope.unit(run)
        grants = [Grant(str(tmp.resolve()), "per-task scratch")]
        if access == "read-only":
            target = scope.STATE / "returns" / run
            if target.resolve(strict=True) != target or not _real_dir(target):
                raise ValueError("invalid private return path")
            grants.append(Grant(str(target), "private return directory"))
        elif access == "worktree":
            logical = layout.root / project / "worktrees" / Path(workspace).name
            if layout.worktree(logical) != Path(workspace):
                raise ValueError("expected the assigned physical worktree")
            if tmp.resolve().is_relative_to(shop) and not tmp.resolve().is_relative_to(workspace):
                raise ValueError("worktree scratch cannot grant writes outside the assigned checkout")
            git = PrivateGit(location(home, project, logical.name), Path(workspace))
            grants.append(Grant(str(workspace), "assigned worktree"))
            grants.append(Grant(str(git.writable), "private worktree Git state"))
        else:
            raise ValueError("unknown write scope")
    notes = []
    tool_home = tool_home_base(home) / project
    for path in (home / ".cache", tool_home.parent, tool_home):
        if os.path.lexists(path) and not _real_dir(path):
            raise ValueError(f"tool home {path} must be a real directory")
    grants.append(Grant(str(tool_home), "project tool home"))
    declared = [(relative, f"{harness} state") for harness in harnesses for relative in HARNESS_STATE[harness]]
    for relative, why in declared:
        path = home / relative
        if _real_dir(path) and path.resolve() == path:
            grants.append(Grant(str(path), why))
        elif os.path.lexists(path):
            notes.append(f"~/{relative}: declared {why} is not a real directory; not granted")
    runtime = Path("/run/user", str(uid))
    if _real_dir(runtime):
        grants.append(Grant(str(runtime), "runtime sockets"))
    grants.extend(Grant(p, "terminals and shared memory") for p in RUNTIME_TREES if _real_dir(p))
    for device in DEVICE_FILES:
        try:
            if stat.S_ISCHR(os.stat(device).st_mode):
                grants.append(Grant(device, "device"))
        except OSError:
            continue
    unique = {}
    for grant in grants:
        unique.setdefault(grant.path, grant)   # first reason wins
    unique = tuple(unique.values())
    env, ensure = _environment(home, tmp, tool_home, environ)
    if access:
        env.update(RALLY_INPUT_DIR=str(scope.STATE / "inputs" / run), RALLY_RETURN_DIR="",
                   FH_INPUT_DIR=str(scope.STATE / "inputs" / run), FH_RETURN_DIR="")
        if access == "read-only":
            env["RALLY_RETURN_DIR"] = env["FH_RETURN_DIR"] = str(target)
            if any(Path(g.path).is_relative_to(shop) or shop.is_relative_to(Path(g.path))
                   or Path(workspace).is_relative_to(Path(g.path)) for g in unique):
                raise ValueError("read-only order has a project write grant")
    if git:
        env.update(git.environment())
    return WriteSet(project, harnesses, str(shop), str(tmp), str(tool_home), unique, env, ensure, tuple(notes), git)


def _environment(home, tmp, tool_home, environ):
    env = {name: str(tmp) for name in SCRATCH_VARIABLES}
    ensure = []
    for name, relative in TOOL_HOME_VARIABLES:
        env[name] = str(tool_home / relative)
        ensure.append(env[name])
    maven = f"-Dmaven.repo.local={tool_home / 'maven'}"
    env["MAVEN_OPTS"] = f"{environ['MAVEN_OPTS']} {maven}" if environ.get("MAVEN_OPTS") else maven
    browsers = home / ".cache" / "ms-playwright"   # installed browsers stay usable, read-only
    if not environ.get("PLAYWRIGHT_BROWSERS_PATH") and _real_dir(browsers):
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    state = Path(env["XDG_STATE_HOME"])
    for name, relative in STATE_REDIRECTS:
        current = environ.get(name)
        if not current or Path(current).parent == home:
            target = state / relative
            env[name] = str(target)
            ensure.append(str(target.parent))
    return env, tuple(ensure)
