"""No real tmux server, peer, process, or signal is used."""
import json
import os
import signal
import stat
import subprocess
from unittest.mock import patch

from tests.test_terminal import TerminalFixture
from tools.dispatcher import permit, refresh, repair, review_repair, scope, terminal


class ReviewRepair(TerminalFixture):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        super().setUp()
        self.worker = "node-b"
        self.node = dict(os="Linux", role="worker", launcher="sample")
        self.path = self.state / "config.json"
        self.owner = self.enterContext(patch.object(repair, "owner", return_value=(self.worker, self.node, "device")))
        self.proc = terminal.PROC
        for pid in ("42", "43", "44"):
            parent = self.proc / pid
            (parent / "task" / pid).mkdir(parents=True, exist_ok=True)
            (parent / "task" / pid / "children").touch()
            (parent / "stat").write_text(pid + " (example) name) S" + " 0" * 18 + " 123 0")
        self.pi = self.proc / "44"
        (self.pi / "comm").write_text("pi\n")
        (self.pi / "status").write_text("SigCgt:\t0000000000004000\n")
        (self.group / "cgroup.procs").write_text("44\n43\n")
        self.settings = dict(harness="pi", model="example", provider="sample", effort="max")
        self.verification = dict(settings=self.settings, version="sample", scope="read-only", input_digest="sample")
        self.job = dict(self.store.get(self.task)["job"], **self.settings, input_digest="sample")
        self.entered = permit.directory(self.run) / "entered.json"
        self.entered.write_text(json.dumps(dict(run=self.run, confined=True, verification=self.verification)))
        self.store.db.execute("UPDATE task SET job=?", (json.dumps(self.job),))
        sample = dict(os="Linux", harness_versions=dict(pi="sample"))
        self.store.db.execute("UPDATE attempt SET machine=?, started=1, sample=?", (self.worker, json.dumps(sample)))
        self.store.verified(self.attempt, dict(self.verification, confined=True, execution="supervised process",
                                               limits=scope.limits(256), resumable=False))
        self.store.cancel(self.task)
        self.identity += "_0"
        self.fd = self.enterContext(patch.object(os, "pidfd_open", side_effect=self.pidfd, create=True))
        self.send = self.enterContext(patch.object(signal, "pidfd_send_signal", create=True))
        self.enterContext(patch.object(os, "kill", side_effect=AssertionError("no PID fallback")))
        self.enterContext(patch.object(os, "killpg", side_effect=AssertionError("no group signal")))

    def invoke(self, argv, **kwargs):
        self.assertEqual(argv, ["tmux", "-N", "display-message", "-p", "-t", "=" + self.session + ":",
                                terminal.IDENTITY + "_#{session_attached}"])
        return subprocess.CompletedProcess(argv, 0, self.identity.encode())

    def pidfd(self, pid, flags):
        self.assertEqual((pid, flags), (44, 0))
        self.handle = os.open(os.devnull, os.O_RDONLY)
        return self.handle

    def check(self, **options):
        return repair.execute(self.home, self.path, kind="reviews", **options)

    def test_preview_is_repeatable_private_and_does_not_modify_ledger(self):
        before = self.store.db.total_changes
        first = self.check()
        self.assertEqual(first, self.check())
        self.assertEqual(len(first["plan"]), 64)
        self.assertEqual([c["task"] for c in first["changes"]], [self.task])
        self.assertIn("--apply " + first["plan"], repair.render(first))
        for word in ("input_digest", "watcher", "pid", self.run, "request_origin", str(self.home)):
            self.assertNotIn(word, json.dumps(first))
        self.assertFalse((self.state / "review-exits").exists())
        self.assertEqual(before, self.store.db.total_changes)
        self.fd.assert_not_called()
        self.send.assert_not_called()
        with self.assertRaises(terminal.Unavailable):
            self.exchange(text="no access")

    def test_only_one_request_and_only_receiver_can_retire(self):
        self.store.db.execute("INSERT INTO output VALUES(?,?,'saved')", (self.task, self.run))
        plan = self.check()["plan"]
        self.path.write_text("{}")
        with refresh.locked(self.state), refresh.locked(self.state, roster=self.path.name):
            reply = self.check(apply=plan)
        self.assertIn("awaiting worker", repair.render(reply))
        self.send.assert_called_once_with(self.handle, signal.SIGTERM)
        with self.assertRaises(OSError):
            os.fstat(self.handle)
        request = self.state / "review-exits" / (self.run + ".json")
        self.assertEqual(stat.S_IMODE(request.stat().st_mode), 0o600)
        self.assertEqual(json.loads(request.read_text())["task"], self.task)
        self.assertEqual(self.store.get(self.task)["state"], "cancelled")
        self.assertEqual(self.store.active()[0]["run"], self.run)
        self.assertEqual(self.store.rows("SELECT value FROM output"), [dict(value="saved")])
        self.assertIsNone(self.check()["plan"])
        with self.assertRaises(ValueError):
            self.check(apply=plan)
        self.send.assert_called_once()
        self.store.retired(self.attempt)
        self.assertEqual(self.store.active(), [])

    def test_exact_selectors_stale_plans_and_unchanged_attempt_required(self):
        plan = self.check()["plan"]
        self.assertIsNone(self.check(selected=[self.task, "c" * 32])["plan"])
        for selected in (["wrong"], [self.task, self.task]):
            with self.assertRaises(ValueError):
                self.check(selected=selected)
        with self.assertRaises(ValueError):
            self.check(selected=[self.task], apply=plan)
        for value in ("", "yes", "f" * 64):
            with self.assertRaises(ValueError):
                self.check(apply=value)
        (self.pi / "stat").write_text("44 (pi) S" + " 0" * 18 + " 999")
        with self.assertRaises(ValueError):
            self.check(apply=plan)
        self.fd.assert_not_called()

    def test_review_eligibility_and_recorded_admission_are_both_mandatory(self):
        original = self.store.get(self.task)["why"]
        for field, value in [("harness", "example"), ("persistent", True), ("persistent", 0),
                             ("resume_id", "example"), ("scope", "worktree"), ("effort", "low"),
                             ("provider", "other"), ("model", "other"), ("input_digest", "other")]:
            job = self.job | {field: value}
            self.store.db.execute("UPDATE task SET job=?", (json.dumps(job),))
            with self.subTest(field=field, value=value):
                self.assertIsNone(self.check()["plan"])
        self.store.db.execute("UPDATE task SET job=?", (json.dumps(self.job),))
        for change in ({"confined": False}, {"resumable": True}, {"execution": "native launcher"},
                       {"scope": "worktree"}, {"version": "different"}):
            why = dict(verification=original["verification"] | change)
            self.store.db.execute("UPDATE task SET why=?", (json.dumps(why),))
            self.assertIsNone(self.check()["plan"])
        self.store.db.execute("UPDATE task SET why=?", (json.dumps(original),))
        self.assertTrue(self.check()["plan"])
        self.entered.write_text(json.dumps(dict(run=self.run, confined=True)))
        self.assertIsNone(self.check()["plan"])
        self.send.assert_not_called()

    def test_exclude_other_hosts_active_finished_saved_or_changed_records(self):
        for query, undo in [
                ("UPDATE task SET state='running'", "UPDATE task SET state='cancelled'"),
                ("UPDATE task SET state='succeeded'", "UPDATE task SET state='cancelled'"),
                ("UPDATE attempt SET machine='node-a'", "UPDATE attempt SET machine='node-b'"),
                ("UPDATE task SET generation=3", "UPDATE task SET generation=2"),
                ("UPDATE attempt SET finished=3", "UPDATE attempt SET finished=NULL"),
                ("INSERT INTO saved_session SELECT run,'saved' FROM attempt", "DELETE FROM saved_session"),
                ("INSERT INTO draining SELECT run FROM attempt", "DELETE FROM draining"),
                ("DELETE FROM forwarded", "INSERT INTO forwarded SELECT run,1 FROM attempt")]:
            self.store.db.execute(query)
            with self.subTest(query=query):
                self.assertIsNone(self.check(selected=[self.task])["plan"])
            self.store.db.execute(undo)
        self.assertTrue(self.check()["plan"])
        self.fd.assert_not_called()

    def test_attached_extra_workload_no_handler_or_unknown_process_refused(self):
        original = self.identity
        for identity in (original[:-1] + "1", original + "0", original.replace("_1_1_", "_2_1_")):
            self.identity = identity
            self.assertIsNone(self.check()["plan"])
        self.identity = original
        for path, value in ((self.pi / "comm", "other"), (self.pi / "status", "SigCgt: 0"),
                            (self.pi / "task/44/children", "45"), (self.group / "cgroup.procs", "43 44 45"),
                            (self.group / "cgroup.events", "populated 0"), (self.cmdline, "other"),
                            (self.status, "{}")):
            before = path.read_bytes()
            path.write_text(value)
            self.assertIsNone(self.check()["plan"])
            path.write_bytes(before)
        (self.group / "subgroup").mkdir()
        self.assertIsNone(self.check()["plan"])
        self.fd.assert_not_called()

    def test_change_after_descriptor_or_after_claim_fails_closed(self):
        plan = self.check()["plan"]
        original = self.identity

        def reattach(pid, flags):
            self.identity = original[:-1] + "1"
            return self.pidfd(pid, flags)

        self.fd.side_effect = reattach
        self.assertIn("error", self.check(apply=plan))
        self.assertFalse((self.state / "review-exits").exists())
        self.identity = original
        self.fd.side_effect = self.pidfd
        claim = review_repair._claim

        def changed(*args):
            claim(*args)
            self.identity = original[:-1] + "1"

        with patch.object(review_repair, "_claim", side_effect=changed):
            self.assertIn("error", self.check(apply=plan))
        self.identity = original
        self.assertIsNone(self.check()["plan"])
        self.send.assert_not_called()

    def test_uncertain_signal_is_never_repeated(self):
        self.send.side_effect = ProcessLookupError()
        plan = self.check()["plan"]
        self.assertIn("error", self.check(apply=plan))
        self.assertIsNone(self.check()["plan"])
        with self.assertRaises(ValueError):
            self.check(apply=plan)
        self.send.assert_called_once()

    def test_redirected_journal_or_public_ledger_refused(self):
        (self.state / "review-exits").symlink_to(self.home)
        self.assertIsNone(self.check()["plan"])
        (self.state / "peer.sqlite").chmod(0o644)
        with self.assertRaises(ValueError):
            self.check()
        self.send.assert_not_called()
