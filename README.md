<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="tools/dispatcher/web/rally-dark.svg">
    <img src="tools/dispatcher/web/rally.svg" alt="" width="80" align="middle">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="tools/dispatcher/web/rally-wordmark-dark.svg">
    <img src="tools/dispatcher/web/rally-wordmark.svg" alt="Rally" width="126" align="middle">
  </picture>
</h1>

<p align="center">
  <strong>Run coding agents on the machines you already own.</strong><br>
  Once your desktop accepts a task, you can close your laptop and pick up the result later.
</p>

<p align="center">
  <a href="https://github.com/MiomboAI/Rally/actions/workflows/conformance-tools.yml"><img src="https://img.shields.io/github/actions/workflow/status/MiomboAI/Rally/conformance-tools.yml?branch=main&amp;label=tests%20%2B%20evals&amp;style=flat-square&amp;labelColor=193536" height="19" alt="Tests and evaluations on main"></a>
  <a href="docs/evaluations.md"><img src="https://img.shields.io/badge/scenarios-9-0D1B37?style=flat-square&amp;labelColor=193536" height="19" alt="Offline evaluations, 9 scenarios"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0D1B37?style=flat-square&amp;labelColor=193536" height="19" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#try-rally-in-a-minute">Demo</a> &nbsp;·&nbsp;
  <a href="docs/peers.md#connect-two-machines">Setup</a> &nbsp;·&nbsp;
  <a href="docs/requests.md">CLI&nbsp;guide</a> &nbsp;·&nbsp;
  <a href="https://miombo.com/rally/">Website</a>
</p>

## How it works

Rally connects your computers over a private Tailscale network. Any enrolled
machine can send a task directly to a Linux or [macOS](docs/native-macos.md)
**worker**. The worker runs the agent using its own checkout and provider
login. No central scheduler or dashboard is required.

1. **Find a machine with room.** Name a worker with `--target` or let Rally
   compare project availability, CPU load, memory and provider quota.
   [Preview placement](docs/requests.md#check-an-order-before-submitting)
   with `rally preflight` before sending the brief.
2. **Keep your model and effort.** The worker checks your requested
   [tool and settings](tools/dispatcher/README.md#execution-settings)
   before launch. If the model’s quota runs out, your task waits and
   `rally status` explains why.
3. **Follow the work from any peer.** Once the worker accepts a task, use
   its ID to track progress in the CLI or [private dashboard](docs/dashboard.md).
   Collect a finished review on the machine that requested it.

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

[Connect two machines](docs/peers.md#connect-two-machines) with the Tailscale
CLI on both. For this read-only review, use a Linux worker with a project
checkout, a signed-in coding tool and a running Rally receiver. A laptop
that only sends tasks needs the Rally CLI and a list of enrolled machines.

For Codex, the [included collector](docs/collector.md) can follow the current
login and its quota windows with `--active-login`. Use `--dedicated` for
one task at a time on a dedicated account or supply an external meter for
measured concurrency limits.

On the laptop, replace `node-a` and `sample` with your worker and project.
Check whether the worker can accept the review before sending it.

```sh
rally doctor --live
rally load --human
rally preflight --project sample --target node-a --scope read-only --human
```

When the worker is ready, submit the task. This uses the worker’s provider account.

```sh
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
Omit `--human` for JSON.

### Adapt the example

- Omit `--target` for automatic placement. Before the first reservation,
  Rally can [move a queued group](docs/requests.md#receipts-and-retries)
  to a free worker. Named targets stay put.
- Add `--agents 6` for six independent reviews on one worker. Each review
  gets its own workspace, task ID and result.
- Set `--model` and `--effort` for exact requirements. By default Rally picks
  the tool’s best known model and maximum effort.
- If your queued task needs a repository name, correct it from the sender
  with [`rally amend TASK_ID --repo NAME`](docs/requests.md#correct-a-queued-task).

## Guides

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

## Run the offline evaluations

The [evaluation suite](docs/evaluations.md) checks how Rally handles
conditions such as stale quota data, a lost reply during restart and
a late result after cancellation. It uses disposable local fixtures and
needs no provider account. The tests and evaluations run together on
pull requests and pushes to `main`.

```sh
python3 -I -S tools/evaluate.py
```

The JSON report includes each scenario’s evidence and the total passed.
The command exits successfully only when every scenario passes.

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
