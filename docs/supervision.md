# Automation desk supervision

Rally destinations run [independent services](peers.md). A desk outage
pauses report collection and any scheduled work managed there. Direct
peer submissions, execution and fleet queries continue.

Use a recurring job on the coordinator. The account needs a local, persistent
state directory and an existing scheduler that runs after boot without login.
Its jobs must allow a detached process to outlive the invoking shell. Give
the job the same noninteractive helper environment and private paths as
the desk operator. Use absolute paths in the configuration. Keep the old
user service inactive when using this supervisor.

## Choose the trigger the platform actually has

The watchdog is one short command; something outside the dispatcher must
run it every minute or few minutes, including after a reboot. Pick exactly
one trigger the desk platform really provides, and verify it exists before
relying on it:

| Desk platform | Trigger | Template |
| --- | --- | --- |
| Linux with crontab | User crontab line | [cron](../templates/dispatcher-watchdog.cron) |
| Linux with a systemd user manager | User timer + oneshot service | [timer](../templates/dispatcher-watchdog.timer) and [service](../templates/dispatcher-watchdog.service) |
| macOS coordinator | LaunchAgent (`RunAtLoad` + `StartInterval`) | [launchd plist](../templates/dispatcher-watchdog.launchd.plist) |
| No crontab, no systemd user bus, no launchd (for example a hosted VM whose only scheduler is the hosting platform's recurring job) | That external recurring job, invoking the same `watchdog` command | The cron line's command, adapted to the scheduler |

Check, do not assume: `command -v crontab`, `systemctl --user status`
(needs `/run/user/<uid>` and a session bus), or `launchctl` on macOS. A
desk with none of these cannot bootstrap itself after a reboot — no code
in this repository can create a scheduler the platform does not offer.
That residual belongs to the platform/operator: provide one recurring
trigger, however hosted, and recovery is automatic from its first tick.
A five-minute external tick bounds post-reboot recovery to five minutes;
a one-minute tick bounds it to one. No worker receives this schedule.

## Start and verify

Install the chosen trigger once, preserving all other entries, and adjust
interpreter and checkout paths. For cron, check the line appears once in
`crontab -l`. From the desk checkout run

```sh
dispatch() { python3 -I tools/dispatch.py --config dispatcher.json "$@"; }
dispatch watchdog
dispatch start
dispatch service-status
dispatch watchdog
dispatch service-status
```

The first watchdog on an unconfigured desk stays idle. `start` durably enables
recovery and starts a detached foreground loop. Repeated starts and ticks
return the existing owner. Every `start`, `watchdog`, `stop` and
`service-status` result names `restarted` (this call launched the owner)
and `verified` (observed state matches intent: enabled, running, not
stale). After a reboot the first tick on an enabled desk must report
`restarted` and `verified` true; later ticks report `restarted` false and
`verified` true with a stable PID. Expect mode `serve` and an advancing
Unix timestamp in `last_cycle` after each completed cycle. Confirm the
same after a scheduled tick — keep the tick's logged output, never discard
it — and inspect `latest.json` for probe and cycle errors.

## Recovery boundaries

* `watchdog.json` stores explicit intent. Every tick the watchdog restarts
  a missing enabled owner and verifies the child owns the lock before
  returning. After a desk reboot recovery begins on the first successful
  scheduled tick with the checkout, config and storage available. No user
  service bus or interactive login is required on the desk itself; the
  trigger's own boot/login policy is the platform's (systemd lingering,
  launchd login, cron boot, or the external scheduler's guarantee).
* The owner heartbeats `last_cycle` at cycle phase boundaries (each
  attempt observation, the node probe, each queued task), because a
  production cycle routinely runs longer than the stale bound. A running
  owner whose heartbeat stops advancing past three intervals
  (at least 120 seconds) is reported `stale` with `cycle_age_seconds` and
  `verified` false. The watchdog never kills or replaces a stale owner —
  it may be mid-cycle on a slow probe — so a stale report is an operator
  alert, not a silent restart. Ownership alone never proves cycling.
* `control.lock` serializes starts, stops and watchdog ticks.
  `dispatcher.lock` excludes concurrent foreground loops and single cycles.
  Kernel locks release on exit or reboot. A stale `dispatcher.pid` never
  authorizes signals or blocks startup. Never unlink a lock to force entry.
* The database, its WAL and private checkpoint storage must survive together.
  A claimed send is reconciled against the recorded run after restart. Missing
  evidence holds the reservation. A desk restart cannot revive a lost worker
  or fix a missing schedule, damaged disk or hung owner. The watchdog never
  kills a process.
* Configuration edits hot-reload: `serve` re-reads the config file at each
  cycle boundary when its mtime or size changes, validates the fresh config
  (desk-only, interval, unchanged state path) before swapping it in, and
  records `config_reloaded_at` in `latest.json`. Never stop/start the
  dispatcher to publish a configuration edit — draining flaps `enabled`
  for minutes and reads as an outage. A malformed edit keeps the last good
  config and records `config_reload_error` in `latest.json`; fix the file
  and the next cycle picks it up. Verify a reload in `latest.json`, not by
  restarting.
* Stop/start is only for code changes, state path changes, rollback, or
  rollout. Before one of those, run `dispatch stop` and poll
  `dispatch service-status` until both booleans are false. The current cycle
  may still launch queued work while draining. Stop persists across reboots,
  leaves running workers alone and blocks background starts. An explicit
  `once` can still run a manual cycle. After reviewing queued and in-flight
  tasks, run `dispatch start` to resume. Every `start`/`stop` is appended to
  `control.log` with time, action, pid and ppid, so any `enabled` flip is
  attributable.

## Crash drill

Run `dispatch restart-proof`. Keep the returned
`restart-proof/<id>/evidence.json`. This uses a fresh database, the real
dispatcher engine, process locks and watchdog, and a simulated worker. It
kills only its own disposable dispatcher after a send and before receipt,
checks the pending effect, runs two watchdog ticks,
and checks that one replacement reconciles one launch, accepts one result,
rejects a duplicate and honors stop. It contacts no worker.

At the next planned desk reboot, record `dispatch status` and
`dispatch service-status` before shutdown. Leave recovery enabled. After
the first scheduled tick, check both commands again, require a new `since`
and advancing `last_cycle`, and inspect `dispatch status "$task"` for each
in-flight task. Match run IDs, generations and effects against the pre-boot
record. Investigate any unexplained new attempt. The crash drill alone
cannot validate the scheduler's boot policy.

## Desktop supervision

Every enrolled peer can submit orders and read shared task status. An
optional desk probe can collect advisory observations from a machine
without a receiver. Only workers listed in the peer roster can accept
Rally tasks. Check `rally load` for current roles and reachability.

[Native macOS execution](native-macos.md) requires login enrollment, a
pinned launcher and verified confinement. The supervisor uses a private
tmux server for each task. The hygiene report marks macOS sessions as
protected. The LaunchAgent example supervises the optional automation
desk and runs only while that user is logged in.
