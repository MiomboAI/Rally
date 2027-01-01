# Native macOS workers

An enrolled Mac can run concurrent jobs up to its configured capacity. It can
submit work and read shared status even when local execution is disabled.
Ordinary local work stays independent of Rally.
Keep the Mac initiator-only until its local worker is ready. Updating
the code never enrolls a login, creates an account or starts a job.

Rally runs local Tailscale identity checks one at a time in each macOS
process. Network connections to verified peers can still run in parallel.
When several desks connect together, an incoming connection can wait up
to 20 seconds for its turn. The fresh identity lookup gets up to 20
seconds within a combined 28-second limit. A client's shorter timeout
still applies. The receiver checks the caller before reading the order.
If the local checks time out, Rally reports the affected peers as
unreachable. Retry a preview freely. For a submitted order, recover its
[original receipt](requests.md) before considering another submission.

## Choose the authorized login

To reuse a standard harness login, set the local node's `native` field
and the Mac's private enrollment file to the same mapping. This example
uses a synthetic user ID. Replace `501` with the worker's numeric UID.

```json
{"mode": "existing-user", "worker_uid": 501}
```

Enroll an existing login only with permission from its owner. The
supervisor runs under that identity. Other programs running as the same
user outside the sandbox can access the user's files and supervisor state.

Only dispatch trusted work. Each task receives a separate environment
and sandbox. The task and its child processes can read the standard harness
login files. Machine credentials remain local. Existing session directories
stay outside the grant.

For sites with a dedicated non-admin worker, keep the distinct account
mapping, for example `{"worker_uid": 502, "desktop_uid": 501}`. That
worker must have a separate home and no console login. A repeated UID
in this mapping always fails. Never provision another account to satisfy
an existing-login request.

## Enable execution

1. Confirm the real and effective UID and the home in the account database.
   Use a non-root login without tmux inheritance or authentication forwarding.
   Create only a missing, private regular file at
   `~/.local/share/rally-tools/native.json` with mode `0600` and
   the chosen mapping. Stop on a mismatch between the configuration,
   marker and actual worker UID.
2. In the [worker configuration](peers.md), set `os` to `Darwin`, `role`
   to `worker` and `slots` to a positive integer. Set `light_only` to
   `false` to allow heavy jobs or `true` to accept only light work. Configure load,
   memory reserve, memory budget, probe lifetime, provider pools,
   capabilities and registration views. Leave volume grants empty.
   Require a clean Git checkout, Git, tmux, the requested harness, Xcode
   at `/Applications/Xcode.app` and the OS sandbox. Run the CLI and worker
   with Python 3.11 or newer. Inside the sandbox, Rally uses Xcode's bundled
   Python only to verify confinement and apply limits before starting the
   command. Rally leaves installation and credential management to the
   local administrator.
3. For a standalone installation, use the
   [installer](peers.md#install-and-upgrade) from your chosen checkout
   and set `node.launcher` to its returned `launcher` path. Run
   `rally doctor` as the enrolled user to check the marker and tools.
   For a managed installation, publish the local release from the clean
   canonical checkout at `~/projects/rally/Rally` using
   `python3 -I -B tools/release.py "$(git rev-parse HEAD)" --apply --native "$mapping"`.
   Set `mapping` to the same JSON object. An existing login uses its
   enrollment file as a lock. Set `launcher` to the returned absolute
   `releases/<revision>/rally-run` path.
4. Include the Mac in `workers` on its own peer, start its receiver and
   check the local `latest.json` before advertising the new capability
   to other peers. Confirm the protected session policy, UID, backend,
   launcher, limits and private workspace. For parallel jobs, confirm that
   the probe reports `native_slots` equal to the configured slot count.
   Legacy workers support only one slot. An existing login requires
   fresh compiler evidence from a syntax-only C compilation with SDK
   headers under the actual sandbox and limits. The probe uses the
   default compiler and macOS SDK in the configured Xcode bundle directly
   when both are present. Other layouts use SDK discovery through
   `xcrun`. A failed compilation always blocks the probe. Keep the Mac
   initiator-only if checks fail. The native worker rejects destructive
   proof operations.
5. To disable new work, pause incoming placements. Continue status
   polling until all existing reservations have verified exits. The
   supervisor operates on each task's private tmux server. Its maintenance
   interface excludes session termination and file cleanup. Keep the
   receiver and active workspaces intact until the existing tasks finish.

Sites that use the [optional managed rollout](rollout.md) should match
the login and settings in the private desk configuration, and use its
`probe`, `inspect` and `conformance` checks. For optional report collection
omit `request_route` for an existing login. A dedicated worker can preserve
the interactive account's mailbox by giving `request_route` its desktop
`helper`, `worker` and optional `protocol` fields.

## Workspaces

Ordinary worktree orders need only the project and task. Use `--repo NAME`
if the project has several canonical clones. Rally creates a fresh linked
checkout named `order-<task-id>` on branch `lane/<task-id>`, a private
runtime home and a matching reservation for each task. A retry can verify
the same unused reservation. Rally refuses unrelated checkouts, existing
runtime homes without a matching reservation and previously claimed work.

### Optional explicit checkout

Prepare a fresh worker-owned linked checkout on the required branch at
`~/projects/<project>/worktrees/<name>`. Its Git metadata must belong to
the project's canonical clone. Never use a personal worktree. Prepare a
private, unused runtime home at
`~/.local/state/rally-lanes/homes/<project>/<name>`. Use mode `0700` for
the state directory and runtime home. Provide only approved local harness
setup, including any required trust and skill registrations. Use the
standard harness login for the machine.
The worker checks the runtime registrations against the reviewed view and
never seeds desktop trust.

An existing login also needs a private, single-link regular file beside
the runtime home named `<name>.workspace.json`. Write it with mode `0600`
only for the new checkout. Match the absolute path and branch exactly.

```json
{"workspace": "/Users/operator/projects/sample/worktrees/fresh", "branch": "fresh"}
```

Select that checkout with `--worktree NAME --branch BRANCH` matching
its reservation. Parallel jobs each need a different checkout, runtime
home and private tmux socket. Include tool executables in `capabilities` and use
`--requires` for any extra dependencies. The destination checks the branch,
meter, login, occupancy and launcher pin. A single-use marker prevents
reuse. Native execution excludes private input packets, read-only review
returns, resume, checkpoint restore, proof and termination operations.
A Mac can still order these reviews on a supported Linux destination.

## Task terminals

To allow interactive access to new Rally tasks, configure
[trusted dashboard hosts](dashboard.md#choose-trusted-dashboard-hosts)
on the Mac worker. The dashboard checks the viewer’s Tailscale login.
The worker checks the host and the selected task’s active attempt.
It uses only the private tmux socket that Rally created for that run.
A missing or mismatched native receipt prevents attachment.

The Mac supports the streaming terminal only. The older snapshot endpoint
remains unavailable. Rally never contacts the default tmux server,
personal sessions or desktop apps. Closing the terminal detaches the
viewer and leaves the task running.

## What the supervisor verifies

- The worker starts a private tmux server on a new socket with its own
  configuration. It never addresses a personal server. The workload
  receives its own home, checkout, scratch and pane. It has no server
  address, desktop environment or agent forwarding.
- The sandbox denies access by default. It allows selected system and
  developer paths, the isolated checkout, runtime home and scratch.
  Writes are restricted to private paths and required devices. Unlink
  is denied throughout. External HTTPS is allowed. GUI automation,
  personal application state and other home directories remain outside
  the grant. Tools requiring deletion, atomic replacement, broad Git
  access, signing or desktop services may fail. Report incompatibilities.
- The child verifies denial of read and write access to the enrollment
  file, 256 descriptors per process, core dumps disabled and priority
  lowered by 10. A private pipe carries the entry receipt. The dedicated
  worker uses a 128-process UID ceiling. For an existing login only the
  new child gets a ceiling of the observed UID count plus 128, with
  another 128 slots required below the inherited limit at admission.
  The count can change with desktop activity. This limit controls forks
  across the UID. The desktop's limits stay unchanged.
- The observer samples numeric process metadata. For either login type
  it counts only the private pane's POSIX session, including other
  process groups within it. Memory is a placement budget. A sampled
  overrun fails the result after exit. Sampling can miss short peaks
  and descendants that detach between observations. Use foreground
  tools only. An observed detached child, lost monitor or uncertain
  exit leaves the reservation unresolved. Completion requires the
  child's exit and two quiet samples. Reconcile on the destination.
- Placement estimates available memory from free pages. Under normal
  kernel pressure it adds half the smaller of inactive pages and file-backed
  pages after subtracting speculative pages from the file-backed count.
  This allowance leaves room for active or dirty cache. Compressed pages
  and purgeable pages receive no separate credit. Missing cache or pressure
  data disables the allowance. The configured memory reserve still applies.

## Native application selection

When the installed user CLI points into a supported signed application
bundle, the worker verifies the publisher signature and uses that exact
binary for discovery, mode checks and launch. Its sandbox can read the
bundle. It uses the normal machine login, a fresh working directory
and a separate transcript directory for each order. Its global settings
and login files are read-only. The launcher never signs in or copies
credentials. Changing the binary invalidates a pending admission.
Check the signed-in CLI inside the same sandbox before reporting capacity.
A credential store that cannot be read in confinement remains a visible
blocker. Never ask for another sign-in per job.
