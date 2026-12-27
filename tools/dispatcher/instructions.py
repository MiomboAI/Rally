"""Portable Rally guidance and optional read-only integration diagnostics."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat

GUIDE = Path(__file__).with_suffix(".md")
SKILL = GUIDE.parents[1] / "skills/rally/SKILL.md"
SKILL_ROOTS = (".agents/skills", ".claude/skills", ".codex/skills")
LEGACY = {
    "proposal-only": r"\b(?:never a launch|launching still needs|lane plan ready to propose)\b",
    "profile-required": r"\b(?:submit (?:a |an )?(?:reviewed|approved|preapproved) profile|"
                        r"if no approved profile|awaiting profile|(?:request|dispatch)\.py submit <?profile)\b",
    "coordinator-required": r"\b(?:coordinator.{0,50}dispatcher is the only route|"
                            r"(?:only|must) (?:launch|route|submit|dispatch) (?:lanes? |work )?"
                            r"(?:via|through|to) the coordinator|coordinator picks requests up)\b",
    "local-work-blocked": r"\bnever (?:start|launch) (?:a |any )?lanes? locally\b",
}


def arguments(sub):
    cmd = sub.add_parser("instructions", allow_abbrev=False, help="show portable Rally guidance or check local integration")
    mode = cmd.add_mutually_exclusive_group()
    mode.add_argument("--guide", action="store_true", help="print the bundled guide (default)")
    mode.add_argument("--check", action="store_true", help="report stale guidance and local skill discovery, read-only")


def read(path):
    """Allow registered skill links. Ignore file bodies in all diagnostics."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected regular file")
        body = stream.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            raise ValueError("oversized instructions")
        return body.decode("utf-8")


def diagnostics(home):
    roots = [home / root for root in SKILL_ROOTS]
    guidance = [home / "AGENTS.md"]
    for root in roots:
        guidance.extend(sorted(root.glob("*[-_]router/SKILL.md")))
    skills = [root / "rally/SKILL.md" for root in roots]
    checked, matches, conflicts, unreadable = [], [], [], []
    for path in guidance + skills:
        label = "~/" + str(path.relative_to(home))
        try:
            body = read(path)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            unreadable.append(label)
            continue
        if path in skills:
            if re.search(r"(?m)^name:\s*rally\s*$", body):
                matches.append(label)
            else:
                conflicts.append(dict(path=label, rules=["invalid-rally-skill"]))
            continue
        checked.append(label)
        plain = " ".join(re.sub(r"[*`]", "", body.lower()).split())
        rules = [name for name, pattern in LEGACY.items() if re.search(pattern, plain)]
        if rules:
            conflicts.append(dict(path=label, rules=rules))
    return dict(ok=not (conflicts or unreadable), checked=checked, conflicts=conflicts, unreadable=unreadable,
                bundled_skill=SKILL.is_file(), rally_skill=matches)


def run(*, guide=False, check=False):
    if check:
        result = diagnostics(Path.home())
        print(json.dumps(result, indent=2))
        return int(not result["ok"])
    print(GUIDE.read_text(encoding="utf-8"), end="")
    return 0
