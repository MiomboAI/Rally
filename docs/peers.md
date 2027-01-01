# Rally peer deployment

Every peer can submit orders and inspect fleet activity. Workers also
receive and execute orders. Local development stays independent of Rally.

## Install and upgrade

Use Git and Python 3.11+ on Linux or macOS. Make sure `python3` on the
receiver PATH is the intended interpreter. Use a clean Git checkout,
including the executable bits. An archive without Git metadata works for
`tools/rally dashboard --demo`, but cannot produce a pinned installation.
For optional [managed rollouts](rollout.md), keep the checkout at
`~/projects/rally/Rally`. Standalone installations can use any checkout.

```sh
python3 -I tools/install.py --dry-run
python3 -I tools/install.py
export PATH="$HOME/.local/share/rally-tools/bin:$PATH"
rally --version
```

The first command checks the revision and proposed paths without writing.
Choose a trusted revision. The installer checks tool contents and modes
against the commit, publishes a versioned copy and links the private CLI
at `~/.local/share/rally-tools/bin/rally`. It also links `~/.local/bin/rally`
when that directory is safe. Repeating the install reuses an intact copy.
The installer leaves shell files, rosters and agent instructions alone.

- A group-writable `~/.local/bin` such as mode `0775` stays untouched. Use
  the private PATH above. The installer refuses a world-writable bin or
  shared write access to the release directories and their parents.
  Review the named directory's intended use before changing permissions.
  For a personal bin, `chmod go-w "$HOME/.local/bin"` removes shared writes.
- If HOME goes through a symlink, check the physical directory printed by
  the installer. Set HOME to that path for setup, CLI use and the receiver.
- If the command already belongs to another tool, use `tools/rally` from
  this checkout. For an older custom Rally wrapper, inspect it and move it
  to a backup before installing. The installer preserves unrelated files.

### Install a sender on a managed desktop

If your home folder must remain group-writable or its usual command is
a checkout symlink, use a separate private installation. Choose a
persistent, existing directory you own, mode `0700`, outside the shared
tree. Use its physical absolute path. Each ancestor must be owned by you
or the system and protected against shared writes. A system-owned
sticky directory may contain an existing private folder.

From a trusted clean checkout, use the same private path for preview,
installation and later upgrades. Replace the example path with the
directory provided for your account.

```sh
sender_root=/srv/private/sample
python3 -I -B tools/install.py --sender-root "$sender_root" --dry-run
python3 -I -B tools/install.py --sender-root "$sender_root"
export PATH="$sender_root/bin:$PATH"
rally --version
```

The installed command uses the private root as its home for this process
only. It checks the installation receipt, release pins and sender roster.
It leaves your ordinary launcher, permissions, services and logins alone.
A checkout command alone cannot establish `sender-verified`.

**Keep one outbox per sender.** This option never migrates state. On an
existing desk, arrange a trusted local handover of the private roster and
outbox under `$sender_root/.local/state/rally` on the same enrolled
device before switching clients. Preserve receipts and pending work.
Do not run competing outbox retries or submit the same order again.
Use the original sender for existing work until the handover is complete.

For a new sender, follow [Connect two machines](#connect-two-machines)
using `--peer` for this device. Use the default private roster and
explicit `workers`, without a local `node`. Use `--project` explicitly
for checkouts outside the private root. Confirm the installation on the
sender with `rally verify --target laptop-a --human`, replacing
`laptop-a` with the enrolled sender name. For an upgrade or rollback,
keep `--sender-root "$sender_root"` on the installer command. This mode
only supports releases that include the managed sender checks.

### Check and switch an existing installation

From a clean checkout of the reviewed revision, run the following as the
owner of an existing standalone installation with the default private
roster. A preview reads local state and Git. It makes no network requests
and never stages files or starts services.

```sh
tools/rally upgrade --check --human
tools/rally upgrade --apply "$plan" --human
```

Use the full plan value printed by the preview. For a different working
directory, pass `--checkout /path/to/checkout` to both commands. The same
workflow accepts `--rollback "$previous"` for a verified installed revision.
The normal upgrade must fast-forward the current CLI. The plan binds the
local owner, checkout, installed and selected commits, and exact roster.

An active receiver, managed service overrides or a native worker require
the corresponding [receiver](#run-the-worker-receiver),
[managed](rollout.md) or [native](native-macos.md) procedure. The command
never stops a service or session. It can switch an idle standalone Linux
worker or an initiator's CLI. Apply verifies the previous and staged
release, imports the candidate against the local roster offline, then
switches the CLI and the worker launcher pin under the receiver lock.
It checks the selected command again. On an activation error it restores
unchanged, owned pins and checks the previous installation. If another
writer changed either value, inspect both before starting the receiver.
An interrupted process or power loss also requires checking both pins.
Older releases remain available. Verify service health after startup with
`rally verify --workers --human` on a [verification peer](fleet-checks.md#grant-verification-only).
Check each sender-only CLI locally.

### Switch the CLI independently

To switch the CLI, run `python3 -I tools/install.py --upgrade` from a clean
checkout of the desired revision. Save the returned `previous` commit ID.
To switch back, set `previous` to that full ID and use a checkout that
contains the commit in its local Git history.

```sh
python3 -I tools/install.py --rollback "$previous" --dry-run
python3 -I tools/install.py --rollback "$previous"
rally --version
```

Rollback verifies the saved release against Git before switching the
link. A missing or changed snapshot stops the switch. Both operations
keep older releases and running services intact. The standalone receiver
loads the selected CLI **on its next start**, including after a reboot.
Coordinate a worker switch with the [restart procedure](#run-the-worker-receiver)
and update `node.launcher` to the matching `launcher` from the installer.

On Linux both switches also advance [bundled Rally skill](sync.md#bundled-rally-skill)
links that Rally still owns on the previous release. The receiver checks
its own launcher pin at startup, including when a worker uses a published
release without switching the CLI. It leaves custom links in place.
If the CLI and worker use different revisions during a rollout, a skill
warning can appear until the worker restarts with the matching launcher.

On the default Linux roster the running receiver also retries missed
updates to receipt-owned bundled links at most once a minute. It checks
the saved roster, release pins and installer lock first. A changed roster
or a different CLI revision suspends these updates and appears as a
maintenance warning in `rally load --human`. The receiver leaves external
links, permissions, login credentials and service configuration alone.
Normal discovery continues to check declared registrations separately.

On connection refusal or a lost route, an unpinned direct sender can
refresh the local peer map once before sending any bytes. A new address
must still identify the same enrolled machine. A failed write or missing
response stays with the original delivery and its receipt.

## Connect two machines

In this example `laptop-a` only sends and `node-a` both sends and runs tasks.
Use Python 3.11+ and the `tailscale` command on PATH on both devices.
On macOS, check both from the terminal, even when the app is connected.
Replace these names with the first DNS label of each device shown in
`tailscale status`. Both devices must be signed in, visible to each other
and able to reach the worker over the tailnet on TCP 47128. Each named
device can submit real work. Name only trusted peers and repeat the same
list on each machine. Unlisted devices stay outside Rally.

**On the laptop**, preview the roster and create it.

```sh
rally init --peer laptop-a --worker node-a --dry-run
rally init --peer laptop-a --worker node-a
rally doctor
```

**On the Linux worker**, prepare these dependencies first.

- Git, tmux and Python 3.11+ at `/usr/bin/python3` for the launcher.
- [Landlock ABI 3](https://manpages.ubuntu.com/manpages/noble/man7/landlock.7.html)
  (upstream Linux 6.2+) and a systemd user manager with
  [`systemd-run --expand-environment`](https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html)
  (systemd 254+). The user manager needs cgroup v2 with the CPU, memory
  and PID controllers delegated. Distribution backports and boot settings
  vary, so use `rally doctor` to check the features on the actual host.
- A current harness on the receiver PATH with a working local login.
  Automatic version checks use outbound HTTPS to `registry.npmjs.org`
  or a [private release feed](../tools/dispatcher/README.md#workers).
- A Git checkout under `~/projects/sample/`, for example
  `~/projects/sample/Sample/.git`, for the README task. Replace `sample`
  with the project slug you actually use. Rally creates separate worktrees
  for orders that request edits.

**Choose one source of provider evidence.** With a Codex account used
only by this worker, use the [included collector](collector.md). It
uses a local concurrency limit of one. Leave the collector running.

```sh
rally init --peer laptop-a --worker node-a --harness codex --pool pool-a --dedicated
rally collect --watch
```

If the local login can change and only quota windows are reported,
use [`--active-login`](collector.md) in place of `--dedicated`. Keep
`rally collect --watch` running or enable the optional Linux
[receiver fallback](collector.md#let-the-receiver-recover-stale-readings)
with `--recover-login`. Quota and model evidence then follow the
current login. The worker uses its own resource limits without assuming a
provider concurrency cap.

For a measured concurrency limit, allocated shares or another harness,
use `--meter` in place of `--dedicated`. Set up a local
[collector](../tools/dispatcher/README.md#provider-evidence) to publish
fresh measurements at the given path within 90 seconds. Configure
[pool shares](#configure-execution-on-a-worker) before serving shared pools.
The [example file](../templates/dispatcher.example-cache.json) is synthetic
and expired.

```sh
rally init --peer laptop-a --worker node-a --harness codex \
  --pool pool-a --meter "$HOME/.local/state/rally/meter.json"
```

In a second terminal on the worker, run `rally doctor`. Fix any reported
errors. New Linux configurations use one slot per CPU and reserve up to
1024 MiB for the system. The default budget for one agent is half the
remaining physical memory, capped at 8192 MiB and the worker ceiling.
The generated ceiling also leaves headroom for the OS. Use `--slots` and
`--max-mib` to adjust limits at setup. See [resource policy](resources.md).
Starting the receiver enables private peer requests and automatic updates
for supported existing Linux harness installations.

```sh
rally serve
```

Leave the receiver running. **From the laptop** run `rally doctor --live`
and `rally load --human`. Wait for the first worker probe before sending
the [first task](../README.md#send-your-first-task). No central service
is needed. For a macOS receiver, use [native enrollment](native-macos.md).

### Diagnose setup

`rally doctor` reads the local roster and checks device identity. On
workers it checks launcher and resource configuration, executables,
registration declarations, platform prerequisites and provider evidence.
It uses the current process environment. Run it under the same account
and PATH as the service. The optional `--live` flag requests load from
each worker. On a worker it also compares installed harness versions
against the current release feed. A configured local feed is checked
even without `--live`. An unreachable device is an error. A busy pool or a revision
difference can give a warning. Use `rally load --human` for details.
Diagnostics never launch tasks or change configuration. Only a real
launch can confirm the effective settings.

Use `rally doctor --live --project sample` to check the canonical
checkout on each worker. Add `--repo example` to disambiguate multiple
checkouts. A missing checkout produces a warning for that worker.
If no worker confirms the checkout, the command reports an error.
Check the spelling and any declared mount or
select another worker. The check sends only the project and optional
repository selectors with the load request. It never clones a project,
creates a worktree or moves an order. The report also gives recovery
steps for stale readings, login changes and registration drift.

Skill and MCP drift is advisory by default. Use
[`node.required_registrations`](sync.md#choosing-what-blocks-admission) to
require specific registrations for a harness. Executable and other
capability checks still apply to every order.

`rally init` creates a private file once. For additional harnesses,
membership changes, proxy access or advanced options, edit the local
roster on the relevant peers and plan a safe receiver restart. Use
`rally --config FILE doctor` to check an alternate roster.

## Configure any peer

Start with Python 3.11+, the Rally checkout and access to your private
tailnet. Keep `~/.local/state/rally/` private (0700). Save
the shared roster as `config.json` (0600) there, or supply `--config FILE`.
This example is the complete configuration for an initiator-only laptop.

```json
{
  "members": {
    "laptop-a": "exampleDeviceA",
    "node-a": "exampleDeviceB",
    "node-b": "exampleDeviceC"
  },
  "workers": ["node-a", "node-b"]
}
```

- `members` maps **all** peers to the stable Tailscale device IDs from
  `Self` and `Peer` entries in `tailscale status --json`. Replace the
  example values with their `ID` fields. Keep the roster outside git.
- `workers` lists peers with receivers. Every member can send to every
  worker. A member outside this list is initiator-only. An empty list
  describes a fleet with no workers. Older rosters that omit the field
  query every member for compatibility. Keep both fields in sync across
  peers when membership or execution capability changes.
- Allow outbound tailnet connections from each initiator to the workers'
  TCP port (default 47128, configurable with `port`). Each receiver binds
  only its local tailnet IPv4 address. The transport uses the local
  Tailscale daemon's `whois --json` mapping to verify stable device IDs.
  No provider credentials or remote shell access are needed to submit.

An initiator without a local Tailscale daemon — for example a hosted desk
whose tailnet access is an HTTP CONNECT tunnel — instead names itself and
pins addresses in its private roster: add `"self": "<member>"`,
`"addresses": {"<worker>": "<tailnet IPv4>", ...}` and
`"connect_proxy": "<host>:<port>"`. It still needs its own stable device ID
in every peer's `members`, and receivers verify it by `whois` as usual; a
self-named peer can never be a worker.

**An initiator-only peer is ready here.** Use `rally load` and
`rally list`. It needs no `node` section, launcher, provider meter,
listener or service. It appears as `initiator-only` in load and contributes
no slots. An explicit order to it returns an immediate error naming the
workers. No pending job is created.

## Configure execution on a worker

Extend the same roster with the local values in the
[worker example](../templates/rally.example.json). On an existing Linux
installation, publish the pinned launcher locally from a clean canonical
checkout on `main` at the intended revision.

```sh
cd "$HOME/projects/rally/Rally"
python3 -I -B tools/release.py "$(git rev-parse HEAD)" --apply
```

Verify `ok` and the revision in the returned JSON. Use its `launcher` path
in `node`. The release tool requires an existing installation. For a first install,
use [the installer](#install-and-upgrade). See [native macOS](native-macos.md) for desktop execution.

- Copy only the local worker's resource, platform, capability, mount, sync
  and pool declarations into `node`. Use the real `launcher` path and the
  actual executable search path of the service. The receiver always invokes
  the sibling worker and the pinned launcher locally.
- Set `pool_cache` to a **locally refreshed** provider meter. The
  [example evidence](../templates/dispatcher.example-cache.json) shows
  the schema with expired synthetic times. If quota and model observations
  are separate, also give `provider_cache`. Run your provider
  collectors on each worker. Verify freshness, login, quota windows,
  model and measured slots. An unavailable or stale collector parks
  affected tasks with a reason.
- A dedicated pool can use its measured slots. For a shared measured limit,
  give every participating worker the same `shares` map for that pool.
  Allocate disjoint shares whose sum fits its measured slots. The worker
  cannot borrow another member's share during an outage. Keep dedicated
  pools distinct. Use `pools` keyed by harness for multiple local pools.
- Use the optional `best_models` map in fresh provider evidence to rank
  unrelated model families. A single family is ordered by numeric release.
  A capped newer model still counts when selecting the default. Avoid
  ambiguous cross-family choices. Optional `default_project` and
  `default_mib` set local defaults. Per-order settings remain authoritative.
- The release check uses published stable package versions or an optional
  local `release_cache` containing `observed_at` and `versions` by harness.
  The receiver updates supported existing installations on Linux and
  measures again. If the same upgrade fails, it retries after one minute,
  doubling up to 15 minutes while still checking versions on each cycle.
  An unknown release, unsupported updater or protected
  desktop needing an update remains visible. A stale harness cannot start.
- Desktop execution still requires the [native runtime](native-macos.md)
  and its supported isolation. A desktop can always send to other workers
  independently of its ability to host a given order.

For optional [task terminals](dashboard.md#choose-trusted-dashboard-hosts),
configure `terminal_hosts` on the receiving Linux or macOS worker. The default
allows no hosts. Only list machines where every process can be trusted
with live terminal output and input.

## Run the worker receiver

Use `rally serve` from the installed release or `python3 -I -B tools/request.py serve`
from a checkout. Keep `peer.sqlite`, `inputs/` and `latest.json` with the
service state. Run one receiver per account. A second process exits 75
when the first holds the lock. The example service avoids retrying that
exit code. Let existing tasks finish before switching from a foreground
receiver to a service.

For a first Linux user service, copy the [unit](../templates/rally.service)
from the checkout. For an existing unit, review the changes and preserve
local settings.

```sh
mkdir -p "$HOME/.config/systemd/user"
install -m 600 templates/rally.service "$HOME/.config/systemd/user/rally.service"
```

Check the unit's PATH for Python, Git, tmux, Tailscale and the installed
harness. Add only trusted executable directories. The unit follows the
private CLI link. For [managed rollouts](rollout.md#select-the-receiver),
add the managed override before starting the service. Once the roster
and provider meter are ready, start the receiver and check it.

```sh
systemctl --user daemon-reload
systemctl --user enable --now rally.service
systemctl --user status rally.service
rally doctor --live
```

For startup before login and operation after logout, an administrator
can enable lingering with `loginctl enable-linger "$USER"`. Check the
service after a reboot.

On Linux the launcher creates its tmux client in a separate user scope.
A new terminal server and its pane observers inherit that independent
scope. Each harness still runs under its own measured resource limits.
The receiver can restart without stopping these sessions.

On Linux, an observer writes a status update immediately when measured
memory peaks or event counters change and when the process exits. If the
readings stay the same, it writes a heartbeat every ten seconds. This
reduces disk activity while waiting for an interactive session to finish.
Only verified exit can release the reservation.

**Before restarting an older receiver**, inspect its process tree with
`systemd-cgls --user-unit rally.service`. An existing terminal server keeps
its original control group. If the receiver still owns a tmux server, a
pane observer or a launch in progress, defer its restart until those
processes have exited naturally. Never terminate the server to hurry a
rollout. Install and verify the new launcher pin as part of the cutover.
Run `systemctl --user daemon-reload` for a changed unit. Restart the
receiver with `systemctl --user restart rally.service`, then confirm the
original task IDs still appear in `rally list`. Check `receiver_revision` and
`launcher_revision` in `rally load` against the intended commit.

If a Linux pane observer disappears without an exit receipt, Rally checks
both the exact tmux session and the run's cgroup. A detached descendant
keeps the reservation, even after cancellation. Unknown liveness keeps it
too. After three minutes without launch or observer activity, confirmed
session absence and an empty or gone scope release the slot. An observed
run with no exit receipt fails, or stays held for unresolved effects.
Rally never infers success or retries that run. Native macOS still
requires its explicit exit evidence.

The client saves the original order, selected route and receipt under its
private requests directory. It retries a lost response at the same
destination. A worker retries remaining interactive outbox entries each
cycle. On an initiator-only peer without `node`, `rally serve`
optionally runs just this retry loop without opening a listener. A confined
project or standalone client can recover its own receipt with `rally receipt REQUEST_ID`.
`rally load` includes the last dated observation if a previously
seen machine is offline. Stale observations cannot supply spare capacity.

## Verify the deployment

Follow the [peer checks](conformance.md#peer-checks) from both an
initiator-only peer and a worker. Confirm the displayed roles match the
roster and all workers report their actual capacity. Compare each worker’s
`receiver_revision` and `launcher_revision` in `rally load` or the dashboard
with the deployed commit. The first records the running service at
startup. The second identifies its configured launcher. An upgrade may
leave these out of sync until both are switched and the receiver restarts.
Use the local release check to verify the files. Older receivers and
peers without an execution role may omit these fields.
