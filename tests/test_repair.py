"""The repair entry point is confined to the local enrolled Linux owner."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.dispatcher import cli_views, mesh, refresh, repair, review_repair, skill_repair


class Owner(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.home / ".local/state/rally/config.json"
        self.path.parent.mkdir(parents=True)
        self.config = dict(members={"node-a": "sample-id"}, workers=["node-a"], node=dict(role="worker", os="Linux"))
        self.path.write_text(json.dumps(self.config))
        self.system = self.enterContext(patch.object(repair.platform, "system", return_value="Linux"))
        self.user = SimpleNamespace(pw_dir=str(self.home), pw_name="sample", pw_uid=os.getuid(), pw_gid=os.getgid())
        self.enterContext(patch.object(repair.pwd, "getpwuid", return_value=self.user))
        self.net = self.enterContext(patch.object(mesh, "Mesh"))
        self.net.return_value = SimpleNamespace(name="node-a", workers=["node-a"])

    def test_identity_and_default_roster_are_required(self):
        self.assertEqual(repair.owner(self.home, self.path), ("node-a", self.config["node"], "sample-id"))
        for context in (patch.dict(os.environ, XDG_STATE_HOME=str(self.home / ".cache/rally-sandbox/sample/state")),
                        patch.object(os, "geteuid", return_value=os.getuid() + 1),
                        patch.object(self.user, "pw_dir", str(self.home / "other")),
                        patch.object(self.net.return_value, "workers", []),
                        patch.object(repair.platform, "system", return_value="Darwin")):
            with context, self.assertRaises(ValueError):
                repair.owner(self.home, self.path)
        with self.assertRaises(ValueError):
            repair.owner(self.home, self.home / "override")
        for extra in ({"self": "node-a"}, {"node": {"role": "worker", "os": "Darwin"}},
                      {"node": {"role": "probe", "os": "Linux"}}):
            self.path.write_text(json.dumps(self.config | extra))
            with self.assertRaises(ValueError):
                repair.owner(self.home, self.path)

    def test_unsafe_or_redirected_roster_and_state_are_rejected(self):
        for path in (self.path, self.path.parent, self.home / ".local"):
            before = path.stat().st_mode
            path.chmod(0o777)
            with self.assertRaises(ValueError):
                repair.execute(self.home, self.path, kind="skills")
            path.chmod(before)
        self.path.rename(self.home / "elsewhere")
        self.path.symlink_to(self.home / "elsewhere")
        with self.assertRaises(ValueError):
            repair.owner(self.home, self.path)
        self.net.assert_not_called()

    def test_private_primary_group_must_have_no_other_members(self):
        group = SimpleNamespace(gr_name=self.user.pw_name, gr_gid=self.user.pw_gid, gr_mem=[])
        with patch.object(skill_repair.grp, "getgrgid", return_value=group), \
                patch.object(skill_repair.grp, "getgrall", return_value=[group]), \
                patch.object(skill_repair.pwd, "getpwall", return_value=[self.user]) as users:
            self.assertTrue(skill_repair._private_group(group.gr_gid))
            group.gr_mem = ["other"]
            self.assertFalse(skill_repair._private_group(group.gr_gid))
            group.gr_mem = []
            users.return_value = [self.user, SimpleNamespace(pw_uid=os.getuid() + 1, pw_gid=group.gr_gid)]
            self.assertFalse(skill_repair._private_group(group.gr_gid))

    def test_revalidate_identity_before_each_write_and_stop_on_uncertainty(self):
        actions = [dict(change=dict(task=str(i))) for i in range(3)]

        def apply(*args):
            self.config["members"]["node-a"] = "different"
            self.path.write_text(json.dumps(self.config))
            return "done"

        with patch.object(review_repair, "preview", return_value=(actions, [])), \
                patch.object(review_repair, "perform", side_effect=apply) as perform:
            args = dict(home=self.home, path=self.path, kind="reviews")
            plan = repair.execute(**args)["plan"]
            lock = self.path.with_name("repair.lock")
            self.assertFalse(lock.exists())
            with lock.open("x") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                with self.assertRaisesRegex(ValueError, "repair.*in progress"):
                    repair.execute(**args, apply=plan)
                self.assertEqual(repair.execute(**args)["plan"], plan)
                perform.assert_not_called()
            result = repair.execute(**args, apply=plan)
            self.assertIn("error", result)
            self.assertEqual([r.get("result") for r in result["changes"]], ["done", "unconfirmed", None])
            perform.assert_called_once()
            with self.assertRaises(ValueError):
                repair.execute(**args, apply=plan)

    def test_repairs_and_both_quota_collectors_can_run_at_the_same_time(self):
        for handler, kind in ((review_repair, "reviews"), (skill_repair, "skills")):
            with self.subTest(kind=kind), patch.object(handler, "preview", return_value=([dict(change={})], [])), \
                    patch.object(handler, "perform", return_value="confirmed") as perform, \
                    refresh.locked(self.path.parent), refresh.locked(self.path.parent, roster=self.path.name):
                plan = repair.execute(self.home, self.path, kind=kind)["plan"]
                result = repair.execute(self.home, self.path, kind=kind, apply=plan)
                self.assertEqual(result["changes"], [dict(result="confirmed")])
                perform.assert_called_once()
                self.assertEqual(self.path.with_name("repair.lock").stat().st_mode & 0o777, 0o600)

    def test_refuse_unsafe_lock_without_touching_repair_targets(self):
        lock = self.path.with_name("repair.lock")
        with patch.object(review_repair, "preview", return_value=([dict(change={})], [])), \
                patch.object(review_repair, "perform") as perform:
            args = dict(home=self.home, path=self.path, kind="reviews")
            plan = repair.execute(**args)["plan"]
            for create in (lambda: lock.symlink_to(self.path), lambda: os.link(self.path, lock),
                           lambda: os.mkfifo(lock), lambda: lock.touch() or lock.chmod(0o644)):
                create()
                with self.assertRaises((ValueError, OSError)):
                    repair.execute(**args, apply=plan)
                lock.unlink()
            perform.assert_not_called()
            self.assertEqual(json.loads(self.path.read_text()), self.config)

    def test_cli_has_no_remote_force_or_pid_options(self):
        entry = Path(__file__).resolve().parents[1] / "tools/rally"
        for command in (["reviews", "--pid", "42"], ["reviews", "--force"], ["reviews", "--apply"],
                        ["reviews", "--app", "a" * 64], ["reviews", "--task", "../sample"],
                        ["skills", "--fleet"], ["skills", "--target", "node-a"], ["skills", "--harness", "../"]):
            with self.subTest(command=command):
                out = subprocess.run([sys.executable, "-IBS", str(entry), "repair", *command],
                                     cwd=self.home, env={"HOME": str(self.home)}, capture_output=True, timeout=15)
                self.assertEqual(out.returncode, 1)
                self.assertIn("error", json.loads(out.stderr))

    def test_cancelled_review_hint_only_appears_while_draining(self):
        row = dict(id="a" * 32, machine="node-a", scope="read-only", state="cancelled", harness="pi")
        self.assertNotIn("repair reviews", cli_views.render("status", dict(task=row)))
        row["draining"] = True
        self.assertIn("repair reviews --task " + row["id"], cli_views.render("status", dict(task=row)))
        row["scope"] = "worktree"
        self.assertNotIn("repair reviews", cli_views.render("status", dict(task=row)))
