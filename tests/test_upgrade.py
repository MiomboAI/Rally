"""Exercise the installed CLI, real atomic links and a simulated local receiver."""
import fcntl
import json
import os
from pathlib import Path
import platform
import unittest

from tests import test_install


@unittest.skipUnless(platform.system() == "Linux", "standalone Linux release switch")
class VerifiedUpgrade(unittest.TestCase):
    invoke = test_install.InstallerTests.invoke
    git = test_install.InstallerTests.git
    commit = test_install.InstallerTests.commit
    install = test_install.InstallerTests.install

    def setUp(self):
        test_install.InstallerTests.setUp(self)
        self.addCleanup(os.umask, os.umask(0o077))
        first = self.install()
        self.roster = self.home / ".local/state/rally/config.json"
        self.roster.parent.mkdir(parents=True)
        self.node = dict(role="worker", os="Linux", launcher=first["launcher"], slots=3, reserve_mib=256)
        self.config = dict(members={"node-a": "fixture"}, workers=["node-a"], node=self.node)
        self.roster.write_text(json.dumps(self.config))

    def change(self, *, broken=False):
        if broken:
            entry = self.checkout / "tools/rally"
            entry.write_text(entry.read_text().replace("from request import main",
                "if Path(sys.argv[0]).is_symlink(): raise SystemExit(1)\nfrom request import main"))
        (self.checkout / "tools/change.txt").write_text("release fixture")
        return self.commit()

    def upgrade(self, *args, expected=0):
        proc = self.invoke(self.command, "upgrade", "--checkout", self.checkout, *args, expected=expected)
        return json.loads(proc.stdout or proc.stderr)

    def test_preview_activation_and_reverse_switch(self):
        self.assertFalse(self.upgrade("--check")["change"])
        target = self.change()
        result = self.upgrade()
        self.assertEqual(result["revision"], target)
        self.assertTrue(result["preview"])
        self.assertFalse((self.base / "releases" / target).exists())
        self.assertFalse((self.roster.parent / "dispatcher.lock").exists())
        self.assertTrue(self.upgrade("--apply", result["plan"])["activated"])
        self.assertEqual(self.invoke(self.command, "--version").stdout.strip(), target)
        updated = json.loads(self.roster.read_bytes())
        self.assertEqual(Path(updated["node"]["launcher"]).parent.name, target)
        self.assertEqual(updated["node"]["slots"], 3)
        self.assertFalse((self.roster.parent / "peer.sqlite").exists())
        choice = "--rollback", self.revision
        plan = self.upgrade(*choice)["plan"]
        self.assertTrue(self.upgrade(*choice, "--apply", plan)["activated"])
        self.assertEqual(json.loads(self.roster.read_bytes()), self.config)
        self.assertEqual(self.invoke(self.command, "--version").stdout.strip(), self.revision)
        self.assertTrue((self.base / "releases" / target).exists())

    def test_stale_token_busy_receiver_and_unowned_file_preserve_pins(self):
        target = self.change()
        plan = self.upgrade()["plan"]
        original = self.roster.read_bytes()
        self.roster.write_text(json.dumps(dict(self.config, interval=20)))
        self.assertIn("plan changed", self.upgrade("--apply", plan, expected=1)["error"])
        self.roster.write_bytes(original)
        with (self.roster.parent / "dispatcher.lock").open("xb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(self.upgrade(expected=1)["plan"])
            self.assertIn("blocked", self.upgrade("--apply", plan, expected=1)["error"])
        self.roster.chmod(0o640)
        self.assertIn("private", self.upgrade("--apply", plan, expected=1)["error"])
        self.assertEqual(self.invoke(self.command, "--version").stdout.strip(), self.revision)
        self.assertFalse((self.base / "releases" / target).exists())
        self.assertEqual(self.roster.read_bytes(), original)

    def test_failed_activated_cli_rolls_back_both_pins_and_preserves_bytes(self):
        target = self.change(broken=True)
        original = self.roster.read_bytes()
        plan = self.upgrade()["plan"]
        result = self.upgrade("--apply", plan, expected=1)
        self.assertTrue(result["rolled_back"])
        self.assertFalse(result["ready"])
        self.assertEqual(self.roster.read_bytes(), original)
        self.assertEqual(self.invoke(self.command, "--version").stdout.strip(), self.revision)
        self.assertTrue((self.base / "releases" / target).exists())

    def test_sender_never_acquires_a_worker_configuration(self):
        self.config.pop("node")
        self.roster.write_text(json.dumps(self.config))
        original = self.roster.read_bytes()
        self.change()
        plan = self.upgrade()
        self.assertEqual(plan["role"], "initiator-only")
        self.assertTrue(self.upgrade("--apply", plan["plan"])["activated"])
        self.assertEqual(self.roster.read_bytes(), original)
        self.assertFalse((self.roster.parent / "peer.sqlite").exists())
