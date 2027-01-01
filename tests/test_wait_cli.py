"""Exercise the operator CLI with an isolated roster and scripted status replies."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools import request


TASK = "a" * 32


def reply(message, state=None, **fields):
    envelope = dict(request=message["request"], destination=message["target"])
    if state is None:
        return dict(envelope, error="unknown task")
    return dict(envelope, task=dict(id=TASK, state=state, target=message["target"], **fields))


class OperatorCLI(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        self.addCleanup(os.umask, os.umask(0o077))
        self.config = home / "config.json"
        self.roster("node-a")
        self.call = self.enterContext(patch.object(request.mesh.Mesh, "call"))
        self.send = self.enterContext(patch.object(request.client, "send"))

    def roster(self, *workers):
        members = {"laptop-a": "source", "node-a": "first", "node-b": "second"}
        self.config.write_text(json.dumps(dict(members=members, workers=workers)))

    def cli(self, *args):
        stdout, stderr = StringIO(), StringIO()
        with patch.object(sys, "argv", ["rally", "--config", str(self.config), *args]), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = request.main()
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_bare_command_shows_discovery_and_offline_examples(self):
        stdout = StringIO()
        with patch.object(sys, "argv", ["rally"]), redirect_stdout(stdout):
            self.assertEqual(request.main(), 0)
        for text in ("rally dashboard --demo", "rally init --help", "rally wait TASK_ID"):
            self.assertIn(text, stdout.getvalue())
        self.call.assert_not_called()
        self.send.assert_not_called()

    def test_private_answer_stays_off_the_command_line(self):
        args = ("answer", TASK, "--order", "b" * 32, "--generation", "1", "--target", "node-a",
                "--question", "c" * 32, "--digest", "d" * 64, "--answer-stdin")
        self.send.return_value = dict(answered="c" * 32)
        text = "Use the compact view.\nKeep the café label."
        with patch.object(sys, "stdin", TextIOWrapper(BytesIO(text.encode()))):
            code, out, err = self.cli(*args)
        self.assertEqual(code, 0, err)
        self.assertNotIn("compact", out + err)
        self.assertEqual(self.send.call_args.args[-1]["answer"], text)
        self.assertNotIn("answer_stdin", self.send.call_args.args[-1])
        for invalid in (b"", b"  ", b"\xff", b"x" * 2049):
            with patch.object(sys, "stdin", TextIOWrapper(BytesIO(invalid))):
                self.assertEqual(self.cli(*args)[0], 1)
        self.send.assert_called_once()

    def test_wait_recovers_then_polls_only_the_worker_that_confirmed_the_task(self):
        self.roster("node-a", "node-b")
        states = iter(["unreachable", "queued", "running", "unreachable", "succeeded"])

        def call(name, message):
            if name == "node-b":
                return reply(message)
            state = next(states)
            if state == "unreachable":
                raise OSError("worker asleep")
            return reply(message, state)

        self.call.side_effect = call
        code, output, errors = self.cli("wait", TASK, "--interval", ".001", "--timeout", "2")
        self.assertEqual((code, errors), (0, ""))
        result = json.loads(output)
        self.assertEqual(result["task"]["state"], "succeeded")
        self.assertEqual(result["destination"], "node-a")
        names = []
        for (name, message), _ in self.call.call_args_list:
            names.append(name)
            self.assertEqual(message["body"], dict(action="status", task=TASK))
        self.assertEqual(names.count("node-a"), 5)
        self.assertEqual(names.count("node-b"), 2)
        self.send.assert_not_called()
        self.assertEqual(list(self.config.parent.iterdir()), [self.config])

    def test_automatic_queue_polls_owner_then_discovers_successor_across_handoff(self):
        self.roster("node-a", "node-b")
        calls = {"node-a": 0, "node-b": 0}

        def call(name, msg):
            calls[name] += 1
            if name == "node-a":
                if calls[name] <= 3:
                    return reply(msg, "queued", automatic=True, blocker="no free slots")
                return dict(request=msg["request"], destination=name, redirect="node-b")
            if calls[name] <= 2:
                # Initial discovery, then the gap between release and adoption.
                return reply(msg)
            return reply(msg, "running" if calls[name] == 3 else "succeeded", automatic=True)

        self.call.side_effect = call
        code, output, errors = self.cli("wait", TASK, "--human", "--interval", ".005", "--timeout", "2")
        self.assertEqual(code, 0)
        self.assertIn("succeeded", output)
        self.assertIn("node-b", output)
        self.assertEqual(calls, {"node-a": 5, "node-b": 4})
        self.assertEqual(errors.count("node-a · queued · no free slots"), 1)
        self.assertIn("Waiting for status from node-a (task has moved to another worker)", errors)
        self.assertIn("node-b · running", errors)
        self.assertTrue(all(args[1]["body"] == dict(action="status", task=TASK)
                            for args, _ in self.call.call_args_list))
        self.send.assert_not_called()

    def test_automatic_queue_can_move_even_when_last_owner_is_offline(self):
        self.roster("node-a", "node-b")
        calls = {"node-a": 0, "node-b": 0}

        def call(name, msg):
            calls[name] += 1
            if name == "node-a":
                if calls[name] == 1:
                    return reply(msg, "queued", automatic=True)
                raise OSError("worker asleep")
            return reply(msg) if calls[name] == 1 else reply(msg, "succeeded")

        self.call.side_effect = call
        code, output, errors = self.cli("wait", TASK, "--interval", ".005", "--timeout", "2")
        self.assertEqual((code, errors), (0, ""))
        self.assertEqual(json.loads(output)["destination"], "node-b")
        self.assertEqual(calls, {"node-a": 2, "node-b": 2})
        self.send.assert_not_called()

    def test_stopped_tasks_preserve_status_and_exit_nonzero(self):
        for state in ("failed", "held", "cancelled"):
            with self.subTest(state=state):
                self.call.side_effect = lambda name, msg: reply(msg, state, draining=True)
                code, output, _ = self.cli("wait", TASK)
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(output)["task"]["state"], state)
        self.send.assert_not_called()

    def test_definitive_miss_and_empty_roster_stop_immediately(self):
        self.roster("node-a", "node-b")
        self.call.side_effect = lambda name, msg: reply(msg)
        code, output, _ = self.cli("wait", TASK, "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertIn("no matching", json.loads(output)["error"])
        self.assertEqual(self.call.call_count, 2)
        self.roster()
        code, output, _ = self.cli("wait", TASK)
        self.assertEqual(code, 1)
        self.assertIn("no workers", json.loads(output)["error"])

    def test_wait_timeout_keeps_last_known_status_separate(self):
        def call(name, msg):
            if self.call.call_count == 1:
                return reply(msg, "queued", blocker="no free slots")
            raise OSError("worker asleep")

        self.call.side_effect = call
        # Give each scripted response a full poll. With a real 100 ms budget,
        # an extra poll just before expiry could time out on a busy machine
        # and replace the intended "worker asleep" observation.
        with patch.object(request.waiting, "time") as clock:
            clock.monotonic.return_value = 0

            def advance(seconds):
                clock.monotonic.return_value += seconds

            clock.sleep.side_effect = advance
            code, output, _ = self.cli("wait", TASK, "--timeout", "10", "--interval", "5")
        self.assertEqual(code, 124)
        self.assertEqual(self.call.call_count, 2)
        result = json.loads(output)
        self.assertNotIn("task", result)
        self.assertEqual(result["last_known"]["blocker"], "no free slots")
        self.assertEqual(result["unavailable"], {"node-a": "worker asleep"})
        self.assertIn(TASK, result["fallback"])
        self.send.assert_not_called()

    def test_timeout_includes_stalled_peer_read(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def call(name, message):
            release.wait(timeout=3)
            return reply(message, "succeeded")

        self.call.side_effect = call
        start = time.monotonic()
        code, output, _ = self.cli("wait", TASK, "--timeout", ".05")
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(code, 124)
        self.assertIn("node-a", json.loads(output)["unavailable"])

    def test_wait_does_not_trust_a_foreign_or_unconfirmed_reply(self):
        def call(name, message):
            row = reply(message, "succeeded")
            row["task"]["id"] = "b" * 32
            return row

        self.call.side_effect = call
        code, output, _ = self.cli("wait", TASK, "--timeout", ".05")
        self.assertEqual(code, 124)
        self.assertIn("different task", json.loads(output)["unavailable"]["node-a"])

    def test_interrupt_does_not_cancel_or_redeliver(self):
        self.call.side_effect = lambda name, msg: reply(msg, "running")
        with patch.object(request.waiting.time, "sleep", side_effect=KeyboardInterrupt):
            code, output, _ = self.cli("wait", TASK)
        self.assertEqual(code, 130)
        self.assertEqual(json.loads(output)["last_known"]["state"], "running")
        self.assertEqual(self.call.call_count, 1)
        self.send.assert_not_called()

    def test_receiver_refusal_and_unknown_state_are_reported(self):
        self.call.return_value = dict(error="wrong destination")
        code, output, _ = self.cli("wait", TASK, "--timeout", ".1")
        self.assertEqual(code, 124)
        self.assertEqual(json.loads(output)["unavailable"]["node-a"], "wrong destination")
        self.call.side_effect = lambda name, msg: reply(msg, "unrecognized")
        code, output, _ = self.cli("wait", TASK)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)["task"]["state"], "unrecognized")

    def test_running_receiver_has_a_specific_error_and_no_fake_request(self):
        folder = self.config.parent.resolve()
        with request.supervision.exclusive(folder), patch.object(request.mesh, "ROOT", folder):
            code, _, errors = self.cli("serve")
        self.assertEqual(code, 75)
        self.assertIn("second receiver", json.loads(errors)["error"])
        self.assertNotIn("request", json.loads(errors))
        code, _, errors = self.cli("init")
        self.assertEqual(code, 1)
        self.assertNotIn("request", json.loads(errors))

    def test_invalid_arguments_fail_locally(self):
        invalid = [("wait", TASK, "--timeout", value) for value in ("0", "-1", "nan", "inf")]
        invalid += [("wait", TASK, "--interval", "0"), ("wait", "oops"), ("status", "oops"),
                    ("result", "oops"), ("receipt", "oops"), ("submit", "--key", "oops", "--task", "check")]
        for args in invalid:
            with self.subTest(args=args):
                code, output, errors = self.cli(*args)
                self.assertEqual((code, output), (1, ""))
                self.assertIn("error", json.loads(errors))
        self.call.assert_not_called()
        self.send.assert_not_called()

    def test_human_output_is_local_and_keeps_partial_reads_visible(self):
        self.send.return_value = dict(machines={
            "laptop-a": dict(state="initiator-only"),
            "node-a": dict(state="busy", occupied=1, slots=4, active=1, queued=2, available_mib=9120, spare_mib=8096),
            "node-b": dict(state="offline", unreachable=True, last_known=dict(available_mib=999))},
            unavailable={"node-b": "offline\x1b[2J"})
        code, output, _ = self.cli("load", "--human")
        self.assertEqual(code, 0)
        for token in ("initiator-only", "busy", "1/4", "8096", "Unavailable", "node-b"):
            self.assertIn(token, output)
        self.assertNotIn("999", output)
        self.assertNotIn("\x1b", output)
        self.assertEqual(self.send.call_args.args[-1], dict(action="load"))

        self.send.return_value = dict(tasks=[], unavailable={"node-b": "offline"}, before="cursor")
        _, output, _ = self.cli("list", "--human", "--all", "--workflow", "sample")
        self.assertIn("--before cursor", output)
        self.assertIn("node-b", output)
        self.assertEqual(self.send.call_args.args[-1], dict(action="list", all=True, workflow="sample"))
        self.send.return_value = dict(tasks=[dict(id=TASK, state="queued", target="node-a",
                                                  rejected={"node-a": ["no free slots"]})])
        _, output, _ = self.cli("list", "--human")
        self.assertIn(TASK, output)
        self.assertIn("no free slots", output)

    def test_json_is_default_and_human_status_shows_observed_settings(self):
        self.send.return_value = dict(task=dict(id=TASK, state="running", model="sample", fast=True,
                                                verification=dict(confined=True, settings=dict(model="sample", fast=True))),
                                      resume=dict(resume_id="private-value"))
        code, output, _ = self.cli("status", TASK)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output), self.send.return_value)
        _, output, _ = self.cli("status", TASK, "--human")
        for token in (TASK, "Requested", "Verified", "fast on", "Confined"):
            self.assertIn(token, output)
        self.assertNotIn("private-value", output)
        self.assertEqual(self.send.call_args.args[-1], dict(action="status", task=TASK))

    def test_human_progress_reports_changes_once(self):
        states = iter(["queued", "queued", "running", "succeeded"])
        self.call.side_effect = lambda name, msg: reply(msg, next(states))
        code, output, errors = self.cli("wait", TASK, "--human", "--interval", ".001", "--timeout", "1")
        self.assertEqual(code, 0)
        self.assertIn("succeeded", output)
        self.assertEqual(errors.count("queued"), 1)
        self.assertIn("running", errors)

    def review(self, data):
        self.send.return_value = dict(task=TASK, result=dict(content=base64.b64encode(data).decode(),
                                                            sha256=request.packets.digest(data)))
        return self.send.return_value["result"]

    def test_save_verified_binary_review_and_preserve_default_json(self):
        data = bytes(range(256)) * 64
        path = self.config.parent / "review with spaces.md"
        value = self.review(data)
        code, output, _ = self.cli("result", TASK)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output), self.send.return_value)
        code, output, errors = self.cli("result", TASK, "--output", str(path))
        self.assertEqual((code, errors), (0, ""))
        self.assertEqual(self.send.call_args.args[-1], dict(action="result", task=TASK))
        self.assertEqual(json.loads(output), dict(task=TASK, output=str(path), bytes=len(data), sha256=value["sha256"]))
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_result_never_clobbers_a_file_or_follows_a_destination_link(self):
        self.review(b"private review")
        target = self.config.parent / "existing"
        target.write_bytes(b"original")
        link = self.config.parent / "symlink"
        link.symlink_to(target)
        for path in (target, link):
            code, output, errors = self.cli("result", TASK, "--output", str(path))
            self.assertEqual((code, output), (1, ""))
            self.assertIn("already exists", json.loads(errors)["error"])
        self.assertEqual(target.read_bytes(), b"original")
        self.assertTrue(link.is_symlink())
        self.assertCountEqual(self.config.parent.iterdir(), [target, link, self.config])

    def test_result_uses_exclusive_rename_without_hard_links(self):
        self.review(b"private review")
        path = self.config.parent / "review"
        with patch.object(os, "link", side_effect=PermissionError()):
            self.assertEqual(self.cli("result", TASK, "--output", str(path))[0], 0)
            self.review(b"replacement")
            code, _, err = self.cli("result", TASK, "--output", str(path))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertEqual(path.read_bytes(), b"private review")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertCountEqual(self.config.parent.iterdir(), [path, self.config])
        self.assertIn("directory does not exist", self.cli("result", TASK, "--output", str(path.parent/"absent"/"file"))[2])

    def test_result_rejects_invalid_content_without_publishing_any_file(self):
        path = self.config.parent / "review.md"
        for data, changes in [(b"value", dict(sha256="0" * 64)), (b"value", dict(content="invalid!")),
                              (b"value", dict(length=12)), (b"value", dict(content=None)),
                              (b"x" * (request.packets.RETURN_LIMIT + 1), {})]:
            with self.subTest(changes=changes):
                self.review(data).update(changes)
                code, output, errors = self.cli("result", TASK, "--output", str(path))
                self.assertEqual((code, output), (1, ""))
                self.assertIn("error", json.loads(errors))
                self.assertFalse(path.exists())

    def test_result_never_saves_a_different_or_unavailable_task(self):
        path = self.config.parent / "review.md"
        self.review(b"unrelated private review")
        self.send.return_value["task"] = "b" * 32
        code, output, _ = self.cli("result", TASK, "--output", str(path))
        self.assertEqual((code, output), (1, ""))
        self.send.return_value = dict(error="no verified result for this origin", unavailable={"node-a": "offline"})
        code, output, _ = self.cli("result", TASK, "--output", str(path))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output), self.send.return_value)
        self.assertFalse(path.exists())
