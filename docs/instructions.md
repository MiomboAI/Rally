# Rally instructions

An orchestrator or harness can use the [shared guide](../tools/dispatcher/instructions.md)
directly or load the [Rally skill](../tools/skills/rally/SKILL.md) through
its own skill mechanism. Rally never writes `~/AGENTS.md` or changes an
agent's instructions. The integration is optional. It has no effect on
whether a peer can send work.

## Get the guide

```sh
tools/rally instructions --guide
```

`tools/rally instructions` prints the same Markdown. Supply this output to
the orchestrator as context, refreshing it after upgrades. The guide
needs no roster, credentials, network daemon or connection to another
machine. Use `tools/rally load` for the actual peer roles and capacity.

## Check for stale guidance

```sh
tools/rally instructions --check
```

This local, read-only check scans `~/AGENTS.md` and any
routing skills matching `*[-_]router/SKILL.md` in `~/.agents/skills`, `~/.claude/skills` or
`~/.codex/skills`. It flags common legacy wording that requires a profile
or coordinator, demands a second confirmation, or prevents local work. The JSON includes the checked
paths, rule names, unreadable paths and whether the bundled skill exists.
`rally_skill` lists local `rally/SKILL.md` files declaring the Rally skill.
A discovered file alone cannot confirm a harness has loaded the skill.

The command exits nonzero for possible conflicts or unreadable files.
Absent optional files are fine. The check recognizes common phrases and
may miss other wording or flag historical examples. Review each finding
with the owner of that instruction source. The check omits file contents,
makes no changes and never runs as a launch prerequisite.
