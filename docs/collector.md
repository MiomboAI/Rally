# Collect observations for one dedicated worker

Use this option on a Linux worker with a standard Codex installation
signed in through ChatGPT. Choose it only if this worker has exclusive
use of that account. Rally cannot detect another installation spending
the same quota. For shared accounts, other harnesses, or more than one
simultaneous task, use a [measured pool](peers.md#configure-execution-on-a-worker).

## Start the collector

Follow [Connect two machines](peers.md#connect-two-machines). On the
worker, substitute your Tailscale names and local pool name. Create the
roster once. Run the collector under the same login and PATH as the
receiver.

```sh
rally init --peer laptop-a --worker node-a --harness codex --pool pool-a --dedicated
rally collect --watch
```

Wait for an `ok` response. In a second terminal run `rally doctor`, then
`rally serve`. Keep the collector running while the worker takes orders.
Ctrl+C stops collection. For an external scheduler, `rally collect` takes
one reading and exits. The default observation lifetime is 90 seconds.
Refresh well within that window. A receiver service by itself does not
refresh the evidence.

## What the reading means

The collector starts a local [Codex app-server](https://learn.chatgpt.com/docs/app-server)
over standard input and output. It requests account status, current quota
windows and the visible model list. It uses the provider's recommended
model family and picks its newest visible numeric release. The collector
sends no prompt, opens no task and requests no change to the login.

The response includes the selected model and `local_limit` of one.
Provider concurrency is unknown (`provider_slots` is null). This local
limit serializes tasks even if the machine has more free slots. The
worker still checks requested settings at launch. A model in the picker
does not guarantee the provider will accept a particular request.

Rally writes a private observation next to the roster, normally
`~/.local/state/rally/config.json.meter`. It records no raw replies,
account identifiers or credentials. It refuses to combine this mode with
shared allocations or a second provider cache.

## Troubleshooting

- A sign-out, missing quota reading, expired observation or exhausted
  window stops new grants. Check the collector's output and the
  receiver's login. Watch mode retries after 30 seconds.
- If the account or model cannot be confirmed, check the installed CLI
  version, account type and network. Use an external collector if the
  provider requires a different quota bucket or a custom model provider.
- To change to measured capacity, prepare a separate roster and meter,
  verify them with `rally --config FILE doctor` and follow the
  [receiver restart procedure](peers.md#run-the-worker-receiver).
