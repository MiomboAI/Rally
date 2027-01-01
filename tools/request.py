#!/usr/bin/env python3
"""Rally • send a task to a worker or inspect live fleet load."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import signal
import sys
import uuid

if sys.version_info < (3, 11):
    raise SystemExit("Use Python 3.11+ on Linux or macOS.")

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatcher import amend, cli_views, client, instructions, mailbox, mesh, orders, packets, result_file, setup_cli, supervision, waiting


class Version(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        print(setup_cli.version())
        parser.exit()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Exit 2 is reserved for an order already saved in the outbox.
        self.exit(1, json.dumps(dict(error=message)) + "\n")


def project_here(home):
    confined = mailbox.local_project(home)
    if confined:
        return confined
    cwd = Path.cwd()
    logical = Path(os.environ.get("PWD", ""))
    # Accept a shell's logical path only when it names this exact directory.
    if logical.is_absolute() and ".." not in logical.parts and logical.resolve() == cwd:
        if logical.is_relative_to(home / "projects"):
            cwd = logical
    for root in (home / "projects", home.resolve() / "projects"):
        if cwd.is_relative_to(root):
            parts = cwd.relative_to(root).parts
            if parts and mailbox.SLUG.fullmatch(parts[0]):
                return parts[0]


def seconds(value):
    duration = float(value)
    if not math.isfinite(duration) or duration <= 0:
        raise argparse.ArgumentTypeError("expected a positive number of seconds")
    return duration


def wait_for_task(config, args, peer_wait, human):
    previous = None

    def note(reply):
        nonlocal previous
        line = cli_views.progress(reply)
        if line != previous:
            print(line, file=sys.stderr, flush=True)
            previous = line

    code, result = waiting.wait(config, args["task"], timeout=args["timeout"], interval=args["interval"],
                                peer_wait=peer_wait, progress=note if human else None)
    print(cli_views.render("wait", result) if human else json.dumps(result, indent=2))
    return code


def main(*, sender_only=False):
    parser = Parser(prog="rally", description=__doc__, allow_abbrev=False,
                    formatter_class=argparse.RawDescriptionHelpFormatter,
                    epilog="""Try Rally offline
  rally dashboard --demo

Set up a peer
  rally init --help
  rally doctor

Send and follow a task
  rally load --human
  rally submit --project sample --scope read-only --task "Review the latest commit."
  rally list --human
  rally job REQUEST_ID --human
  rally inbox --human
  rally wait TASK_ID --timeout 600 --human

Omit --human for JSON output.""")
    parser.add_argument("--version", action=Version, nargs=0, default=argparse.SUPPRESS,
                        help="print the installed revision and exit")
    parser.add_argument("--config", type=Path, default=mesh.ROOT / "config.json",
                        help="peer roster (default ~/.local/state/rally/config.json)")
    parser.add_argument("--wait", default=20, type=int, help="per-peer timeout in seconds (default 20)")
    sub = parser.add_subparsers(dest="action", required=True)
    from dispatcher import fleet_check, handover, inbox as sender_inbox, jobs, repair, upgrade
    fleet_check.arguments(sub)
    handover.arguments(sub)
    sender_inbox.arguments(sub)
    jobs.arguments(sub, seconds)
    repair.arguments(sub)
    upgrade.arguments(sub)
    batch = sub.add_parser("plan", allow_abbrev=False,
                           help="compare advisory batch placements without saving or submitting orders")
    batch.add_argument("--file", type=Path, required=True, help="versioned JSON workload, or - for stdin")
    batch.add_argument("--human", action="store_true", help="show the suggested placements")
    setup_cli.arguments(sub)
    instructions.arguments(sub)
    sub.add_parser("serve", help="serve as a worker or retry the local outbox on an initiator-only peer")
    load = sub.add_parser("load", help="show fleet roles and query worker capacity concurrently")
    web = sub.add_parser("dashboard", allow_abbrev=False,
                         help="show fleet activity and optional task controls over Tailscale Serve",
                         description="Live terminals require the dashboard owner's Tailscale login over HTTPS "
                                     "and a Linux or macOS worker that trusts this host via terminal_hosts.")
    web.add_argument("--port", type=int, default=8765, help="loopback port, or 0 for an available port")
    web.add_argument("--interval", type=int, default=10, help="refresh interval in seconds (default 10)")
    web.add_argument("--allow-submit", action="store_true",
                     help="allow this host's Tailscale owner to preview and send tasks over private HTTPS")
    visibility = web.add_mutually_exclusive_group()
    visibility.add_argument("--local", action="store_true", help="show live metadata only over loopback HTTP")
    visibility.add_argument("--https-port", type=int, help="dedicated Tailscale Serve port (default first free of 443, 8443, 9443)")
    visibility.add_argument("--demo", action="store_true", help="simulate fleet activity and terminals locally without contacting peers")
    submit = sub.add_parser("submit", allow_abbrev=False, help="send a task or parallel group to a worker")
    orders.arguments(submit)
    from dispatcher import workflow
    workflow.arguments(sub.add_parser("workflow", allow_abbrev=False,
                                      help="coordinate private coding tasks and dependent read-only reviews"))
    inbox = sub.add_parser("wait-revision", allow_abbrev=False,
                           help="wait inside a private coding checkout for optional owner feedback")
    inbox.add_argument("run")
    inbox.add_argument("--after", default="initial")
    inbox.add_argument("--timeout", type=int, default=300)
    preview = sub.add_parser("preflight", allow_abbrev=False,
                             help="check an order without sending its brief, saving it or starting work")
    orders.arguments(preview, task_required=False)
    preview.add_argument("--input", type=Path, help="inspect a private input directory locally")
    preview.add_argument("--share", action="store_true", help="issue a shared work ID pinned to the selected worker")
    preview.add_argument("--human", action="store_true", help="show reasons for each worker")
    amend.arguments(sub.add_parser("amend", allow_abbrev=False,
                                   help="correct your queued task without creating a new order"))
    submit.add_argument("--input", type=Path, help="private input directory, at most 16 MiB")
    submit.add_argument("--key", help="stable request ID for retries (32 lowercase hex digits)")
    submit.add_argument("--work-id", help="reuse one work ID from preflight --share across desks")
    work = sub.add_parser("work", allow_abbrev=False, help="find a shared order and all its tasks from any desk")
    work.add_argument("work_id", metavar="WORK_ID")
    work.add_argument("--human", action="store_true", help="show the owner and every task")
    listing = sub.add_parser("list", help="all active fleet tasks, paginated")
    listing.add_argument("--owner", help="only tasks managed by this peer")
    listing.add_argument("--workflow", help="only tasks with this exact workflow ID")
    listing.add_argument("--orchestrator", help="only tasks from this orchestrator label")
    listing.add_argument("--all", action="store_true", help="include completed tasks")
    listing.add_argument("--before", help="continue --all with its returned opaque cursor")
    status = sub.add_parser("status", help="show one task, its settings and any blocker")
    follow = sub.add_parser("wait", allow_abbrev=False, help="wait for one committed task to finish",
                            description="Poll status through temporary outages. Stopping this command leaves the task running.",
                            epilog="Exit 0 on success, 1 on failure, cancellation, hold or error, 124 on timeout, 130 on interrupt.")
    for command in (status, follow):
        command.add_argument("task", metavar="TASK_ID", help="one committed task ID from submit, receipt or list")
    for command in (load, listing, status, follow):
        command.add_argument("--human", action="store_true", help="show readable text (default JSON)")
    follow.add_argument("--timeout", type=seconds, metavar="SECONDS", default=300,
                        help="total time to wait, including peer lookups (default 300)")
    follow.add_argument("--interval", type=seconds, metavar="SECONDS", default=2,
                        help="pause between status checks (default 2)")
    cancel = sub.add_parser("cancel", allow_abbrev=False,
                            help="cancel a task or withdraw a request without stopping live sessions")
    which = cancel.add_mutually_exclusive_group(required=True)
    which.add_argument("task", nargs="?", help="one committed task ID")
    which.add_argument("--request", dest="order", metavar="KEY", help="withdraw the entire original order")
    retrieve = sub.add_parser("result", allow_abbrev=False, help="retrieve a verified review from the originating peer",
                              description="Run on the machine and in the project context that submitted the task.")
    retrieve.add_argument("task", metavar="TASK_ID")
    changes = sub.add_parser("changes", allow_abbrev=False,
                             help="read one private coding result or outstanding agent question")
    answer = sub.add_parser("answer", allow_abbrev=False,
                            help="answer one question from a verified running coding attempt")
    for command in (changes, answer):
        command.add_argument("task", metavar="TASK_ID")
        command.add_argument("--order", required=True, help="originating request ID")
        command.add_argument("--target", required=True, help="confirmed worker")
        command.add_argument("--generation", type=int, required=True, help="confirmed attempt number")
        command.add_argument("--revision", help="specific coding revision returned by the inbox")
    answer.add_argument("--question", required=True, help="current question ID")
    answer.add_argument("--digest", required=True, help="current question digest")
    incoming = answer.add_mutually_exclusive_group(required=True)
    incoming.add_argument("--answer-stdin", action="store_true",
                          help="read up to 2048 UTF-8 bytes privately from standard input")
    incoming.add_argument("--answer", help="plain text reply visible in command history and process arguments")
    retrieve.add_argument("--output", type=Path, metavar="NEW_FILE",
                          help="check the digest and write a new private file (default JSON with base64 content)")
    receipt = sub.add_parser("receipt", allow_abbrev=False, help="recover a local order or retry its pending delivery")
    receipt.add_argument("key", metavar="REQUEST_ID")
    receipt.add_argument("--history", action="store_true", help="include all confirmed worker moves on acceptance")
    if len(sys.argv) == 1:
        parser.print_help()
        return 0
    args = vars(parser.parse_args())
    config_path = args.pop("config")
    if sender_only and config_path != mesh.ROOT / "config.json":
        parser.error("Use the private sender roster in this installation.")
    human = args.pop("human", False)
    wait = args.pop("wait")
    if not 0 <= wait <= 120:
        parser.error("--wait must be between 0 and 120")
    key = args.pop("key", None)
    if key is None:
        key = uuid.uuid4().hex
    elif not mailbox.KEY.fullmatch(key):
        parser.error("expected a request ID of 32 lowercase hex digits")
    if args["action"] in ("wait", "status", "result") and not mailbox.KEY.fullmatch(args["task"]):
        parser.error("expected a task ID of 32 lowercase hex digits from submit, receipt or list")
    packet = args.pop("input", None)
    destination = args.pop("output", None)
    if args.pop("answer_stdin", False):
        try:
            raw = sys.stdin.buffer.read(2049)
            if not raw.strip() or len(raw) > 2048:
                raise ValueError
            args["answer"] = raw.decode("utf-8")
        except (ValueError, OSError):
            parser.error("expected a nonempty UTF-8 reply up to 2048 bytes")
    body = None if args["action"] == "receipt" else {k: v for k, v in args.items() if v is not None}
    if args["action"] in ("submit", "preflight"):
        project = project_here(Path.home())
        if project:
            body.setdefault("project", project)
        try:
            orders.validate(orders.body(dict({"task": "preview"}, **body)))
        except ValueError as exc:
            parser.error(str(exc))
    os.umask(0o077)
    if args["action"] in ("submit", "amend", "handoff"):
        print("Request ID " + key, file=sys.stderr, flush=True)
    try:
        if args["action"] == "wait-revision":
            from dispatcher import feedback
            print(json.dumps(feedback.wait(args["run"], args["after"], args["timeout"])))
            return 0
        if args["action"] in ("init", "doctor", "version"):
            if sender_only and args["action"] == "init":
                args["sender_only"] = True
            return setup_cli.run(config_path, **args)
        if args["action"] == "instructions":
            args.pop("action")
            return instructions.run(**args)
        if args["action"] == "repair":
            args.pop("action")
            return repair.run(config_path, human=human, **args)
        if args["action"] == "upgrade":
            args.pop("action")
            return upgrade.run(config_path, human=human, sender_only=sender_only, **args)
        demo = args.get("demo", False)
        if not demo and not config_path.is_file():
            raise ValueError(f"Rally roster missing at {config_path}. Run rally init --help to set up a peer, "
                             "rally doctor for diagnostics, or rally dashboard --demo to try it offline.")
        if sender_only and not demo:
            from dispatcher import sender_root
            config = sender_root.roster(Path.home())
            if config is None:
                raise ValueError("The private sender roster is missing.")
        else:
            config = None if demo else mesh.registry(config_path)
        if args["action"] == "collect":
            from dispatcher import collector
            return collector.run(config, config_path, watch=args["watch"], measurement=args["measurement"])
        if args["action"] == "wait":
            return wait_for_task(config, args, wait, human)
        if args["action"] == "job":
            options = {k: v for k, v in args.items() if k != "action"}
            return jobs.run(config, Path.home(), key, human=human, output=destination, peer_wait=wait, **options)
        if args["action"] == "dashboard":
            from dispatcher import dashboard
            # Unwind the foreground Serve context even when a supervisor
            # terminates just this process instead of its whole group.
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            dashboard.run(config, port=args["port"], interval=args["interval"], wait=wait,
                          local=args["local"], https_port=args["https_port"], allow_submit=args["allow_submit"])
            return 0
        if args["action"] == "serve":
            from dispatcher import peer
            peer.serve(config, mesh.ROOT, config_path=config_path)
            return 0
        if packet is not None:
            if args["action"] == "preflight":
                body["input_digest"] = packets.digest(packets.capture(packet))
            else:
                body["input_digest"] = packets.stage(Path.home(), key, packet)
        network = mesh.Mesh(config, wait)
        if args["action"] == "inbox":
            result = sender_inbox.inspect(network, Path.home(), project=args["project"], target=args["target"],
                                          before=args["before"], active=args["active"],
                                          ack=args["ack"], archived=args["archived"])
            print(sender_inbox.render(result) if human else json.dumps(result, indent=2))
            return int(not result["ready"])
        if args["action"] == "plan":
            from dispatcher import batch_plan
            return batch_plan.run(network, Path.home(), args["file"], human)
        if args["action"] in ("verify", "reconcile", "pressure"):
            return fleet_check.run(network, Path.home(), human=human, **args)
        if args["action"] == "workflow":
            result = workflow.cli(network, Path.home(), args)
        elif args["action"] == "receipt":
            result = client.receipt(network, Path.home(), key, history=args["history"])
        else:
            result = client.send(network, Path.home(), key, body)
        if args["action"] == "submit":
            result = dict(result, job_id=key)
        if destination is not None:
            result = result_file.save(destination, args["task"], result)
        output = cli_views.render(args["action"], result) if human else json.dumps(result, indent=2)
    except (AttributeError, *mesh.ERRORS) as exc:
        error = dict(error=str(exc))
        if args.get("action") in ("submit", "cancel", "receipt"):
            error["request"] = key
        if args.get("action") in ("submit", "job"):
            error["job_id"] = key
        print(cli_views.render("error", error) if human else json.dumps(error), file=sys.stderr)
        return 75 if isinstance(exc, supervision.AlreadyRunning) else 1
    print(output)
    return 2 if result.get("pending") else int("error" in result or result.get("ready") is False)


if __name__ == "__main__":
    sys.exit(main())
