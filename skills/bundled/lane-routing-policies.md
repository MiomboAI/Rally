# Route a Rally order

Any peer can order work on a worker. Preserve exact requested
settings. Use `--target` if specified. Otherwise let Rally select a host.
The default is the best known model and maximum effort. Codex defaults
to ultra. `--persistent` requires a saved, resumable session independent
of effort. `--fast` selects fast mode. Direct orders include audit
attribution automatically.

Each worker enforces capacity, meter freshness, current harness versions,
workspace scope and resource limits. Read `tools/rally status ID` for the
current blocker and `tools/rally load` for available capacity. Never
downgrade, substitute targets, or invoke a launch helper by hand.

A [native macOS worker](../../docs/native-macos.md) uses its configured
slots and work class. Ordinary worktree orders get a fresh checkout and
a private tmux session. A private input packet, a read-only review or a
saved session requires a compatible Linux worker. For a named destination,
preserve the target and report any incompatibility.
