# Rally

[Explore Rally on Miombo](https://miombo.com/rally/)

Send a coding task or a swarm from any peer to any worker. See where the
work is running, which machines are busy and what is blocking a task.

An **initiator-only peer** uses the CLI to send orders and inspect fleet
activity. A **worker** can do all of that and also receive and run tasks.
A direct order goes from the initiating peer to the chosen worker. The
worker commits the task IDs, returns them to the caller and continues
independently if the caller disconnects.

## Try Rally in a minute

Use Git and Python 3.11 or later on Linux or macOS. The demo runs on
loopback with simulated tasks and a terminal you can type into. It needs
no Tailscale connection, provider account or package installation.

```sh
git clone https://github.com/MiomboAI/Rally.git
cd Rally
tools/rally dashboard --demo --port 0
```

Open the printed URL. Press Ctrl+C to stop the demo.

## Install the CLI

From the checkout, run the installer as the user who will use Rally.

```sh
python3 -I tools/install.py
export PATH="$HOME/.local/share/rally-tools/bin:$PATH"
rally --version
rally init --help
```

The installer verifies the Git revision, saves a versioned copy under
`~/.local/share/rally-tools` and links a private command in its `bin`
folder. When safe, it also creates `~/.local/bin/rally`. It leaves services,
logins and home instructions alone. Add the PATH line to your shell
configuration if needed. See [installation and upgrades](docs/peers.md#install-and-upgrade)
for previews and rollback.

## Send your first task

[Set up two peers](docs/peers.md#connect-two-machines) on a private tailnet.
Both devices need the Tailscale CLI for this setup. The Linux worker also
needs a supported, signed-in coding harness, current provider evidence
and a project checkout. Start with the [included collector](docs/collector.md)
for a dedicated Codex account or supply a meter for shared accounts.
The sender only needs the CLI, network access and a roster. Use `rally doctor` to check local setup.

From the sender, replace `node-a` and `sample` with the worker name and
project slug. A real order uses the worker’s provider account.

```sh
rally doctor --live
rally load --human
rally submit --project sample --target node-a --scope read-only \
  --task "Read the README and list any missing installation steps."
```

Keep the request ID. On acceptance the worker returns an `id` for the
first task and `ids` for the full group. Paste the first task ID when
prompted below. If delivery is pending, run `rally receipt REQUEST_ID`
from the original machine before doing anything else.

```sh
printf 'Task ID? '
read -r task_id
rally status "$task_id" --human
rally wait "$task_id" --timeout 1800 --human && rally result "$task_id" --output review.md
```

The review goes to a new file. Existing files are preserved. If the 30-minute
wait times out (exit 124), the task keeps running. Repeat the last line
with the same task ID. Check all active tasks with `rally list --human`.
Omit `--human` for JSON. Omit `--target` for automatic placement or add
`--agents 6` for six independent tasks on one worker. Rally defaults to
the best current model for the harness and maximum effort. A busy pool
cannot lower the requested settings. Local development stays independent.

Run `rally preflight --project sample --human` to see where an order
would fit and what would block it. Correct an ambiguous checkout on your
own queued task with `rally amend TASK_ID --repo NAME`. Automatic orders
can move as a group before their first reservation. Named targets stay put.

| Goal | Guide |
| --- | --- |
| Learn the terms | [Glossary](docs/glossary.md) |
| Understand the peer model and guarantees | [Rally specification](SPEC.md) |
| Set up a CLI-only peer or a worker | [Peer deployment](docs/peers.md) |
| Use Rally from an orchestrator or harness | [Instructions](docs/instructions.md) |
| Send orders, recover a receipt and retrieve results | [Commands](docs/requests.md) |
| View activity or open a running task’s terminal | [Dashboard](docs/dashboard.md) |
| Compare tools, skills and MCP servers or review changes | [Fleet inventory](docs/inventory.md) |
| Delegate and track related orders across workers | [Agent workflows](docs/orchestration.md) |
| Set per-task memory and diagnose capacity | [Resources](docs/resources.md) |
| Understand placement, trust and recovery | [Architecture](docs/architecture.md) |
| Configure execution modes and local meters | [Worker guide](tools/dispatcher/README.md#workers) |
| Verify a deployment | [Acceptance checks](docs/conformance.md) |

## Run the tests

Use Python 3.11 or later and Git on Linux. The peer tests run disposable
workers on local sockets with simulated identities and an inert harness.
The full suite also exercises Linux confinement and optional integrations.

```sh
python3 -S -m unittest tests.test_peers
python3 -S -m unittest discover -s tests
```

## Optional local setup

Run `tools/rally instructions --guide` to supply portable guidance to an
orchestrator or use the [Rally skill](tools/skills/rally/SKILL.md).
See [integration options](docs/instructions.md) for read-only diagnostics.

Run `tools/rally dashboard` and open the private HTTPS URL printed by
Tailscale Serve. The [dashboard](docs/dashboard.md) shows fleet activity.
Linux and enrolled macOS workers can let a trusted dashboard host display and
interact with a running task. Use `--local` for metadata on loopback or
`--demo` for simulated activity and terminals without a roster.

An [external agent](docs/orchestration.md) can use the ordinary CLI to
group and track related tasks. Neither feature requires a new fleet role.

## Optional add-ons

An external scheduler can run the same CLI from any peer. A machine
dedicated to scheduled submissions can stay initiator-only. Running a
schedule gives the machine no additional authority in Rally.

The repository also includes [scheduled jobs](automations/dispatcher/README.md),
[report collection](docs/requests.md#operational-reports),
[service recovery](docs/supervision.md) and [managed rollouts](docs/rollout.md)
for deployments that use these tools. See the [optional service guide](tools/dispatcher/README.md#optional-external-automation-desk)
and [migration notes](docs/migration.md).

Keep deployment identities, credentials, observations and task history
private. See the [MIT license](LICENSE).
