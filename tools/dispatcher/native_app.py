"""Resolve supported signed native harness bundles without allowing general home access."""
from pathlib import Path
import re
import subprocess


BINARY = "claude"
REQUIREMENT = ('=anchor apple generic and identifier "com.anthropic.claude-code" '
               'and certificate leaf[subject.OU] = "Q6L2SF6YDW"')


def installed():
    home = Path.home()
    binary = home / ".local/bin" / BINARY
    if not binary.exists():
        return None
    target = binary.resolve(strict=True)
    root = home / ".local/share/claude/versions/bundles"
    if not target.is_relative_to(root):
        return None  # A package-manager installation uses the system search path.
    parts = target.relative_to(root).parts
    if (len(parts) != 5 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}@[a-z0-9.]+", parts[0])
            or parts[1:] != ("claude.app", "Contents", "MacOS", BINARY)):
        raise ValueError("unrecognized native application layout")
    # A cold bundle check on a busy desktop can take longer than ten seconds.
    # Keep the check mandatory and leave time for the rest of the worker probe.
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "-R" + REQUIREMENT, str(target)],
                   check=True, timeout=30, capture_output=True)
    return target


def search_path(declared, default):
    binary = installed() if BINARY in (declared or {}).values() else None
    return f"{binary.parent}:{default}" if binary else default


def configure(binary, env, policy):
    """Use the machine's standard signed-in CLI with a task-specific project directory."""
    path = Path(binary)
    if path.name != BINARY:
        return [], policy
    if path.is_relative_to(Path.home()) and path != installed():
        raise ValueError("native harness changed")
    run = env.get("RALLY_TASK") or env["FH_TASK"]
    if run != "inspection" and not re.fullmatch("[0-9a-f]{32}", run):
        raise ValueError("invalid native task identity")
    home = Path.home()
    config = home / ".claude"
    project = "rally-" + run
    # Keep HOME isolated. The official CLI reads the same login used for
    # local work. No account data is parsed or copied by the launcher.
    locations = dict(LOGIN_HOME=home, CONFIG=config, PREFS=home / ".claude.json",
                     SETTINGS=config / "settings.json", AUTH=config / ".credentials.json")
    policy += """
(allow file-read-metadata (literal (param "LOGIN_HOME")) (literal (param "CONFIG")))
(allow file-read* (literal (param "PREFS")) (literal (param "SETTINGS")) (literal (param "AUTH")))
"""
    if run != "inspection":
        locations.update(PROJECTS=config / "projects", TRANSCRIPT=config / "projects" / project)
        policy += """
(allow file-read-metadata (literal (param "PROJECTS")))
(allow file-read* file-write-create file-write-data file-write-mode (subpath (param "TRANSCRIPT")))
"""
    if path.is_relative_to(home):
        locations.update(APP=path.parents[2])
        policy += '\n(allow file-read* file-map-executable (subpath (param "APP")))'
    if any(p.resolve() != p for p in locations.values()):
        raise ValueError("redirected native harness state")
    env.update(CLAUDE_CONFIG_DIR=str(config), CLAUDE_CODE_PROJECT_DIR_NAME=project)
    return [v for k, p in locations.items() for v in ("-D", f"{k}={p}")], policy
