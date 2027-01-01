# Collect login and quota observations

For Pi workers, see [Check GLM Coding Plan quota](#check-glm-coding-plan-quota).

## Codex

On a Linux worker with a standard Codex installation signed in through
ChatGPT, Rally can follow the login in the receiver's own environment.
Choose the policy that matches how the account is managed.

* Use `--active-login` if the account can change or is shared and the
  provider reports quota windows without a concurrency limit. The worker
  admits tasks within its own session, load and memory limits. Several
  workers can see the same remaining quota. Their percentages do not add
  up, and another client can consume quota between readings.
* Use `--dedicated` to serialize tasks on an account reserved for one
  worker. This mode keeps its local limit of one. Rally cannot verify
  that the account is exclusive.
* Keep a [measured pool](peers.md#configure-execution-on-a-worker)
  when concurrency is known or your organization allocates shares to
  workers. Rally never converts an existing deployment automatically.
  A quota reading alone cannot enforce a global concurrency limit.

## Start the collector

Follow [Connect two machines](peers.md#connect-two-machines). Create
the roster once, substituting your Tailscale names and a local pool
name. Use the same login, environment and PATH as the receiver.

```sh
rally init --peer laptop-a --worker node-a --harness codex --pool pool-a --active-login
rally collect --watch
```

For a dedicated account, substitute `--dedicated` for `--active-login`.
Wait for an `ok` response. In a second terminal run `rally doctor`, then
`rally serve`. Keep the collector running while the worker takes orders.
Ctrl+C stops collection. For an external scheduler, `rally collect` takes
one reading and exits. Watch mode retries every 30 seconds. The default
observation lifetime is 90 seconds.

## Let the receiver recover stale readings

Linux workers using `--active-login` can opt into collection in the
receiver's own environment. The fallback is off by default. For a new
worker, start with one reading to confirm the installed CLI and login.

```sh
rally init --peer laptop-a --worker node-a --harness codex --pool pool-a --active-login --recover-login
rally collect
rally doctor
rally serve
```

For an existing active-login worker, set `"recover_login": true` in the
private roster and follow the [receiver restart procedure](peers.md#run-the-worker-receiver).
Use `rally doctor` to check the configuration. A running
`rally collect --watch` keeps its exclusive lock. Once the lock is
free, the receiver checks every five seconds for a missing observation,
a reset window or a refresh due after 30 seconds or half the observation
lifetime, whichever comes first. A failed reading removes the previous
capacity from consideration. New work waits for verified evidence.

Recovery uses the same collector and private file checks as manual
collection. The receiver checks the saved opt-in before each attempt.
It leaves other meters alone, never installs software and never signs in
or switches accounts. It leaves queued orders and running sessions in
place. If recovery stalls, check roster ownership, the receiver's PATH
and clock, and whether another collector holds the lock.

### Run independent measurements

Run provider checks independently when one timer covers several tools.
Use `rally collect --measurement` for a single scheduled reading. It
exits successfully for verified capacity **including zero**. The JSON
for a measured exhaustion keeps `ok: false` and adds `measured: true`.
A failed observation, sign-out or changing account still exits nonzero.
Always run the other checks and combine their exit codes afterwards.
Plain `rally collect` keeps its existing readiness exit status.

If receiver recovery is already collecting, a scheduled measurement waits
up to 23 seconds for the exclusive lock. It checks the directory and
roster again and takes its own reading. A timeout or a changed roster
fails the check. An earlier successful reading cannot satisfy it.
Manual collection and receiver recovery still return immediately on
contention. A running watcher keeps its lock.

On an opted-in receiver, concurrent placement checks can share one local
refresh of a missing or stale active-login reading. Each caller waits up to
one second. The collector checks the private roster and lock again. A
running watcher retains priority. Demand checks back off from five seconds
to one minute after repeated failures. They never extend a host probe's age
or replace a sibling provider's measurement. A task for a different explicit
harness skips the demand check. A changed account invalidates the reading,
including its reset estimate. See [provider waits](requests.md#understand-a-provider-wait).

## Add active login to a worker with other harnesses

Keep the existing `pool_cache`, `provider_cache` and `shares` for the
other harnesses. Use a distinct local pool for `node.pools.codex` and
set these top-level fields in the private roster. This example assumes
the local pool is `pool-a` and the roster is
`/home/operator/.local/state/rally/config.json`.

```json
{
  "login_pool": "pool-a",
  "login_cache": "/home/operator/.local/state/rally/config.json.login"
}
```

Use the absolute roster path with `.login` appended. The collector uses
an owned private roster directory (0700) and its own observation file
(0600). It refuses a dedicated roster or an allocation in
`shares[login_pool]`. For an account with measured allocations, keep
the external meter. A single login supplies all Codex model and quota
evidence in active mode. An old external Codex row cannot override it.
Other harnesses continue to use their own measurements.

Start `rally collect --watch`, verify the new readings with `rally doctor`
and follow the [receiver restart procedure](peers.md#run-the-worker-receiver).
Once enabled, changing the login requires no roster edit or receiver
restart. Run `rally load` after the next successful reading to check the
model, quota and capacity. Existing orders retain their requested models.

## What the reading means

The collector starts a local [Codex app-server](https://learn.chatgpt.com/docs/app-server)
over standard input and output. It requests account status, current quota
windows and the visible model list. It uses the provider's recommended
model family and picks its newest visible numeric release. The collector
sends no prompt, opens no task and requests no change to the login.
It reads the account again after the quota and model checks. If the
reported account changes during collection, Rally discards the mixed
reading and waits for a complete observation of the new login.

Use `rally load --human` to compare the lowest remaining percentage
with the weekly percentage. Rally shows a weekly figure only when the
provider identifies exactly one seven-day window. A short window can
be exhausted while the weekly allowance still has room. Each reset
requires another reading before new work can start.

The response includes the selected model and `local_limit`, which is
`node.slots` in active mode and one in dedicated mode. Provider
concurrency is unknown (`provider_slots` is null). The worker still
checks [resource limits](resources.md) and order requirements at
launch. A model in the picker does not guarantee the provider will
accept a particular request.

Rally records no raw replies, account identifiers or credentials.
The local observation sits next to the roster with a `.login` suffix
in active mode and `.meter` in dedicated mode. A fresh sign-out or a
failed collection replaces the previous positive observation. A missing,
stale, future-dated, expired or exhausted reading prevents new grants.
Active mode uses the shorter of `node.ttl` and `provider_ttl` (90 seconds
by default) and requires a fresh reading after any window resets.

If the account or model cannot be confirmed, check the installed CLI
version, account type, login environment and network. Use an external
meter if the provider requires a different quota bucket or a custom
model provider.

## Check GLM Coding Plan quota

A Linux receiver with Pi and an existing `zai-coding-cn` login can check
`glm-5.4` directly. The worker needs a private Pi auth file and a Pi
version that supports `auth check --json --credentials --no-refresh`.
Confirm the model appears in `pi --list-models glm-5.4` on that worker.
Run `pi auth check --provider zai-coding-cn --model glm-5.4 --no-refresh`
to check readiness without printing a credential.

Opt in on each worker separately. Use a distinct entry such as
`"pi": "pool-b"` in `node.pools`, keep Pi in `node.capabilities` and set
these top-level fields in the private roster.

```json
{
  "glm_pool": "pool-b",
  "glm_cache": "/home/operator/.local/state/rally/config.json.glm",
  "glm_slots": 1
}
```

Append `.glm` to the absolute path of the roster. Use a private directory
(0700) and roster (0600). Leave this pool out of `shares`. Keep other
provider declarations and their meters intact. The example allows one
local reservation, subject to the worker's session, load and memory
checks. The provider reports no concurrency limit here. Two workers can
see the same allowance, so never add their percentages together.

Follow the [receiver restart procedure](peers.md#run-the-worker-receiver).
The receiver checks quota during its normal cycle. No extra timer or
`rally collect` process is needed for Pi. To verify without opening a session,
run `rally doctor` and preview the exact order from an enrolled peer.

```sh
rally preflight --project sample --target node-a --harness pi \
  --provider zai-coding-cn --model glm-5.4 --effort max
```

* The worker checks the selected Pi login before and after a read-only
  request to `https://open.bigmodel.cn/api/monitor/usage/quota/limit`.
  The credential passes through a local pipe and goes only to that origin.
  Rally follows no redirects and saves no credentials or raw responses.
* Both the five-hour and weekly token windows must report capacity.
  A separate tool-call allowance cannot authorize a coding session.
  A zero reading still identifies the model and the blocking reset.
  Use `rally load --human` to see both windows. If the worker also has
  another Pi pool, `rally verify --human` labels the GLM collector
  separately so a missing sibling meter cannot be mistaken for GLM.
* Readings expire at the first reset or after the shortest of 90 seconds,
  `provider_ttl` and `node.ttl`. A changed login file invalidates the
  reading. A reset always requires a new check. The provider can report
  an unused window with zero usage and no reset time. Rally accepts that
  reading only until its normal expiry and leaves the reset time blank.
* Concurrent preflights and submissions share a refresh. A caller waits
  up to four seconds per attempt. A slow request can finish in the
  background. Repeated failures back off from five to sixty seconds.
  A failed check replaces the previous allowance with a bounded reason.
  A legacy login-only meter cannot supply missing quota.
