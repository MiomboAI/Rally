<h1 align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="https://miombo.com/brand/emblems/rally-dark.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="https://miombo.com/brand/emblems/rally.svg">
    <source media="(prefers-color-scheme: dark)" srcset="https://miombo.com/brand/emblems/rally-dark-draw.svg">
    <img src="https://miombo.com/brand/emblems/rally-draw.svg" alt="" width="76" align="middle">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="tools/dispatcher/web/rally-wordmark-dark.svg">
    <img src="tools/dispatcher/web/rally-wordmark.svg" alt="Rally" width="126" align="middle">
  </picture>
</h1>

<p align="center">
  <strong>Run coding agents across your machines.</strong><br>
  Give Rally a task. It finds a machine on your private Tailscale network to run it,<br>
  from your desktop to a server in&nbsp;your&nbsp;home&nbsp;lab.
</p>

<p align="center">
  <a href="https://github.com/MiomboAI/Rally/actions/workflows/conformance-tools.yml"><img src="https://img.shields.io/github/actions/workflow/status/MiomboAI/Rally/conformance-tools.yml?branch=main&amp;label=tests%20%2B%20evals&amp;style=flat-square&amp;labelColor=193536" height="19" alt="Tests and evaluations on main"></a>
  <a href="docs/evaluations.md"><img src="https://img.shields.io/badge/scenarios-14-0D1B37?style=flat-square&amp;labelColor=193536" height="19" alt="Offline evaluations, 14 scenarios"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0D1B37?style=flat-square&amp;labelColor=193536" height="19" alt="MIT license"></a>
</p>

<p align="center">
  <a href="https://miombo.com/rally/demo/">Try&nbsp;Rally</a> &nbsp;·&nbsp;
  <a href="https://miombo.com/rally/setup/">Setup</a> &nbsp;·&nbsp;
  <a href="https://miombo.com/rally/#dashboard">Tour</a> &nbsp;·&nbsp;
  <a href="docs/requests.md">CLI</a> &nbsp;·&nbsp;
  <a href="https://miombo.com/rally/">Website</a>
</p>

## You choose the work. Rally picks the machine.

Can a payment retry charge a customer twice? Ask for a review while
your laptop runs tests.

```sh
rally submit --project shop \
  --scope read-only \
  --task "Review retry logic"
```

Rally checks which machines have the project, tools and model you need,
then compares load, memory and provider quota to find the best fit.

Your laptop sends the task directly to the selected Linux or
[macOS](docs/native-macos.md) worker. The agent uses that machine’s
checkout and login. Any enrolled machine can send work without a
central scheduler or an open dashboard.

Prefer the browser? Start `rally dashboard --allow-submit` on an enrolled
machine you own. From its private HTTPS page, choose [New task](docs/dashboard.md#send-a-task-from-the-dashboard).
Preview placement before sending your brief. Only the host’s Tailscale
owner can submit, and the option is off by default.

## Review the changes together.

Give one agent the storefront and another the checkout API. Rally checks
whether both jobs fit at once. If your desktop has one free slot and
your laptop can take the other job, each can start in its own checkout.
A read-only reviewer can check both patches before a final agent combines
them and runs the tests.

Use [private coding workflows](docs/coding.md) to answer questions, inspect
the diff and screenshots, or send a change back to the original session.
Your initiating computer keeps the result even when a worker goes offline.

## Manage skills and MCP servers across your tailnet.

Open [Inventory](docs/inventory.md) to compare machines side by side.
See which coding tools have your code review skill and where the
documentation MCP server is missing. On workers that allow changes,
review the machines and tools you’ve selected before you install,
update or remove anything. **Changes** shows each worker’s result.

## See your active coding sessions in one place.

The [dashboard](docs/dashboard.md) refreshes automatically as workers
report in. See which agents are running, where they landed and which
tasks need you. Filter for **Waiting for input** to find a question or
**Result ready** to collect work while the terminal stays open. Open
**Workflows** to trace one job across machines.

<a href="https://miombo.com/rally/#dashboard">
  <picture>
    <source media="(max-width: 560px) and (prefers-color-scheme: dark)" srcset="https://miombo.com/rally/dashboard/pocket-dark.png?v=2">
    <source media="(max-width: 560px)" srcset="https://miombo.com/rally/dashboard/pocket-light.png?v=2">
    <source media="(prefers-color-scheme: dark)" srcset="https://miombo.com/rally/dashboard/fleet-dark.png?v=2">
    <img src="https://miombo.com/rally/dashboard/fleet-light.png?v=2" alt="Rally demo dashboard showing five workers online, twelve tasks running and two needing attention. Open the dashboard tour.">
  </picture>
</a>

**Why is a review waiting when `home-pc-1` has three free slots?**
In the demo above, the machine has room but its provider quota has run out.
Filter **Tasks** by **Queued** to see what’s blocking a task and its next
retry time, if available. Open **Machines** to check memory, load and quota
resets.

## Take over from your browser.

When an agent needs direction, choose **Open terminal** on an authorized
running task. Read the output and type directly into the session, even
from your phone. Close the terminal and the agent keeps working.

**Your dashboard stays on your tailnet.** Run `rally dashboard` on any
enrolled machine. Tailscale Serve gives you a private HTTPS address.
Your access rules decide who can visit. Rally never creates a public link.
Shared views leave out private briefs, input files and results.

[Inventory](docs/inventory.md#enable-a-dashboard-host) and
[terminal access](docs/dashboard.md#choose-trusted-dashboard-hosts) are
off by default. Each worker grants them separately. On the private HTTPS
dashboard, both require the Tailscale login that owns the host.
Use `rally dashboard --local` for a read-only view on this computer.

## Try Rally in a minute

[Try it in your browser](https://miombo.com/rally/demo/). Send a sample
task across five simulated workers, check a queue and steer a review
from the terminal. Everything stays in the tab.

To run the full dashboard demo locally, use Git and Python 3.11 or later on
Linux or macOS. Everything runs locally with simulated data. You don’t
need Tailscale, a provider account or a package installation.

```sh
git clone https://github.com/MiomboAI/Rally.git
cd Rally
tools/rally dashboard --demo --port 0
```

Open the printed URL. Follow the blocked task in `release-review`, type
into a running task’s simulated terminal or try installing a skill.
Press Ctrl+C to stop the demo.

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
for previews and rollback. On a shared desktop, install in a
[private sender directory](docs/peers.md#install-a-sender-on-a-managed-desktop)
without changing the permissions of your home folder.

## Send your first task

Use the [guided setup](https://miombo.com/rally/setup/) to generate commands
for your machines, or follow the [peer guide](docs/peers.md#connect-two-machines).
Both machines need the Tailscale CLI. For this review, use a Linux worker with a project
checkout, a signed-in coding tool and a running Rally receiver. A laptop
that only sends tasks needs the Rally CLI and a list of enrolled machines.

For Codex, the [included collector](docs/collector.md) can follow the current
login and its quota windows with `--active-login`. Use `--dedicated` for
one task at a time on a dedicated account or supply an external meter for
measured concurrency limits.

On the laptop, replace `shop` with your project name.
[Check which workers qualify](docs/requests.md#check-an-order-before-submitting)
without sending a task.

```sh
rally doctor --live
rally load --human
rally preflight --project shop --scope read-only --human
```

When a worker is ready, submit your question. Rally picks the machine
and uses that worker’s provider account.

```sh
rally submit --project shop --scope read-only \
  --task "Can a payment retry charge a customer twice?"
```

Keep the request ID printed before delivery. That’s your
[job ID](docs/requests.md#follow-one-job-from-the-sender), even if
Rally moves the work. On the sending computer, use it to check every
task in the order and save the finished review.

```sh
printf 'Job ID? '
read -r job_id
rally job "$job_id" --human
rally job "$job_id" --follow --timeout 1800 --output review.md
```

The review goes to a new file. Existing files are preserved. If the 30-minute
wait times out (exit 124), the task keeps running. Repeat the last line
with the same job ID. If delivery needs recovery, run
`rally receipt "$job_id"` from the original machine. Check all active
tasks with `rally list --human`. Omit `--human` for JSON.

### Adapt the example

- Add `--target desktop-1` to keep the review on a specific worker.
  Otherwise Rally can [move a queued group](docs/requests.md#receipts-and-retries)
  to a free worker before the first reservation.
- Add `--agents 3` for three independent reviews on one worker. Each review
  gets its own workspace, task ID and result. Add `--member 2` to the
  save command to retrieve the second review.
- Set [`--model` and `--effort`](tools/dispatcher/README.md#execution-settings)
  for exact requirements. By default Rally picks the tool’s best known
  model and maximum effort.
- If your queued task needs a repository name, correct it from the sender
  with [`rally amend TASK_ID --repo NAME`](docs/requests.md#correct-a-queued-task).

### Pick up an order from another desk

A desk is the person, agent or app using Rally to send and follow work.
You can have several. Each talks directly to the worker, even if the
other desks are offline.

When two desks might send the **same** order, run `rally preflight --share`
once with the project and settings. Give both desks the returned work ID.
With `rally submit --work-id "$work_id"` and the same order, they get one
set of tasks. Check it anywhere with `rally work "$work_id" --human`.

The sending peer manages the order until it offers a
[handoff](docs/orchestration.md#hand-off-management) and the next peer
accepts. The worker and running sessions stay in place.

On the original sender, run `rally inbox --human` to see questions,
published results and finished tasks across workers. Each row gives you
the next command. The [inbox](docs/requests.md#check-your-inbox) keeps
the content private even after a handoff. Once you’ve reviewed a finished
task, run `rally inbox --ack "$task_id"`. Find it again with
`rally inbox --archived --human`.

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
| Run parallel edits, answer questions and inspect changes | [Private coding workflows](docs/coding.md) |
| Plan parallel work and compare placement options | [Batch planning](docs/resources.md#plan-parallel-work) |
| Check releases, provider meters and registration ownership | [Fleet checks](docs/fleet-checks.md) |
| Recover a slot after cancelling a Pi review or adopt an existing Rally skill | [Local owner repairs](docs/fleet-checks.md#local-owner-repairs) |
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

An [external agent](docs/orchestration.md) can use the ordinary CLI to
group and track related tasks without a new fleet role.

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
