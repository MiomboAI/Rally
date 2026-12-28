# Collect Codex login and quota observations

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
observation lifetime is 90 seconds. A receiver service by itself does
not refresh the evidence.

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
