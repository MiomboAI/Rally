"""Exercise the user installer from a disposable checkout and an empty home."""
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools import release


ROOT = Path(__file__).resolve().parents[1]


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = self.home / "projects/rally/Rally"
        self.base = self.home / ".local/share/rally-tools"
        self.command = self.home / ".local/bin/rally"
        self.private = self.base / "bin/rally"
        # Exclude ambient rosters, Git settings, network helpers and providers.
        binaries = self.home / "bin"
        binaries.mkdir()
        (binaries / "python3").symlink_to(sys.executable)
        (binaries / "git").symlink_to(shutil.which("git"))
        self.env = dict(HOME=str(self.home), PATH=str(binaries), GIT_CONFIG_NOSYSTEM="1")
        shutil.copytree(ROOT / "tools", self.checkout / "tools", symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        template = self.checkout / release.SCOPE
        template.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / release.SCOPE, template)
        self.git("init", "-q", "-b", "main")
        self.revision = self.commit()

    def invoke(self, *args, cwd=None, expected=0):
        result = subprocess.run(args, cwd=cwd or self.home, env=self.env, timeout=30,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        return result

    def git(self, *args):
        return self.invoke("git", "-c", "user.name=operator", "-c", "user.email=operator@example.com",
                           *args, cwd=self.checkout).stdout.strip()

    def commit(self):
        self.git("add", "tools", str(release.SCOPE))
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def install(self, *args, expected=0):
        proc = self.invoke(sys.executable, "-I", self.checkout / "tools/install.py", *args, expected=expected)
        result = json.loads(proc.stderr if expected else proc.stdout)
        self.assertEqual(result["ok"], expected == 0)
        return result

    def service_version(self, *, managed=False):
        # Resolve the service command without starting a real receiver.
        unit = (ROOT / "templates/rally.service").read_text()
        self.assertIn("RestartPreventExitStatus=75", unit)
        if managed:
            unit = (ROOT / "templates/rally-managed.conf").read_text()
        commands = [line.removeprefix("ExecStart=") for line in unit.splitlines() if line.startswith("ExecStart=")]
        self.assertEqual(commands[:-1], [""] if managed else [])
        argv = [word.replace("%h", str(self.home)) for word in shlex.split(commands[-1])]
        self.assertEqual(argv[-1], "serve")
        return self.invoke(*argv[:-1], "--version").stdout.strip()

    def test_preview_install_repeat_and_offline_usage(self):
        preview = self.install("--dry-run")
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["revision"], self.revision)
        self.assertEqual(Path(preview["command"]), self.command)
        self.assertFalse((self.home / ".local").exists())
        first = self.install()
        self.assertFalse(first["dry_run"])
        self.assertIsNone(first["previous"])
        self.assertIn(".local/share/rally-tools/bin", first["path_hint"])
        self.assertEqual(first["next"], "rally init --help")
        target = self.base / "releases" / self.revision
        self.assertEqual(self.command.readlink(), self.private)
        self.assertEqual(self.private.readlink(), target / "tools/rally")
        self.assertEqual(Path(first["launcher"]).resolve(), target / release.RUN)
        self.assertEqual(first["launcher"], preview["launcher"])
        self.assertEqual((self.base / release.INSTALL_RECORD).stat().st_mode & 0o077, 0)
        self.env["PATH"] = str(self.command.parent) + os.pathsep + self.env["PATH"]
        self.assertEqual(self.invoke("rally", "--version").stdout.strip(), self.revision)
        self.assertIn("dashboard --demo", self.invoke("rally", "--help").stdout)
        guide = self.invoke("rally", "instructions", "--guide").stdout
        self.assertEqual(guide, (self.checkout / "tools/dispatcher/instructions.md").read_text())
        again = self.install()
        self.assertEqual(again["previous"], self.revision)
        self.assertNotIn("path_hint", again)
        self.assertEqual(list(target.parent.iterdir()), [target])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_installed_doctor_explains_missing_roster(self):
        self.install()
        proc = self.invoke(self.command, "doctor", expected=1)
        self.assertTrue(proc.stdout, proc.stderr)
        diagnostic = json.loads(proc.stdout)
        self.assertFalse(diagnostic["ok"])
        self.assertIn("rally init", json.dumps(diagnostic))
        self.assertFalse((self.home / ".local/state/rally/config.json").exists())

    def test_upgrade_keeps_old_release_and_does_not_switch_an_active_pin(self):
        first = self.install()
        old = self.private.readlink()
        (self.checkout / release.SCOPE).write_text("next fixture")
        revision = self.commit()
        self.assertIn("--upgrade", self.install(expected=1)["error"])
        self.assertEqual(self.command.resolve(), old)
        # A normal Linux rollout can publish using the install receipt alone.
        if platform.system() == "Linux":
            audited = self.invoke(sys.executable, "-I", "tools/release.py", revision, "--apply",
                                  cwd=self.checkout)
            self.assertTrue(json.loads(audited.stdout)["ok"], audited.stdout)
            self.assertEqual(self.command.resolve(), old)
            self.assertEqual(self.service_version(), self.revision)
            self.assertEqual(self.service_version(managed=True), revision)
        second = self.install("--upgrade")
        self.assertEqual(second["previous"], self.revision)
        self.assertEqual(self.invoke(self.command, "--version").stdout.strip(), revision)
        self.assertEqual(self.service_version(), revision)
        self.assertEqual(self.invoke(old, "--version").stdout.strip(), self.revision)
        self.assertNotEqual(first["launcher"], second["launcher"])
        self.assertTrue(os.access(first["launcher"], os.X_OK))
        self.assertEqual((old.parents[1] / release.SCOPE).read_bytes(), (ROOT / release.SCOPE).read_bytes())
        rollback = ("--rollback", second["previous"])
        self.assertEqual(self.install(*rollback, "--dry-run")["revision"], self.revision)
        self.assertEqual(self.service_version(), revision)
        self.assertEqual(self.install(*rollback)["previous"], revision)
        self.assertEqual(self.invoke(self.command, "--version").stdout.strip(), self.revision)
        self.assertEqual(self.service_version(), self.revision)
        self.assertEqual(self.service_version(managed=True), revision)
        self.assertEqual(self.git("rev-parse", "HEAD"), revision)
        self.assertTrue(os.access(second["launcher"], os.X_OK))

    @unittest.skipUnless(platform.system() == "Linux", "managed link replacement is Linux-only")
    def test_upgrade_reconciles_owned_skills_only_and_rollback_follows_the_cli(self):
        from tools.dispatcher import sync_local

        self.install()
        first = self.private.readlink().parent / "skills/rally"
        (self.home / ".local/state/rally").mkdir(parents=True, mode=0o700)
        root = self.home / ".agents/skills"
        root.mkdir(parents=True, mode=0o700)
        link = root / "rally"
        view = dict(skills=dict(directory=".agents/skills", entries={"rally": str(first.relative_to(self.home))}),
                    mcp=dict(registry="example.json", table="servers", names=[]))
        # A group umask can leave the intermediate directory writable even
        # when the leaf has mode 0700. Only the fixture owner can correct it.
        root.parent.chmod(0o775)
        refused = sync_local.repair(self.home, {"sample": view}, {"sample": ["skill/rally"]})
        self.assertEqual(refused["linked"], {})
        self.assertFalse(os.path.lexists(link))
        self.assertEqual(root.parent.stat().st_mode & 0o777, 0o775)
        root.parent.chmod(0o755)
        sync_local.repair(self.home, {"sample": view}, {"sample": ["skill/rally"]})
        self.assertEqual(link.readlink(), first)
        extra = self.home / ".pi/agent/skills/rally"
        extra.parent.mkdir(mode=0o700, parents=True)
        extra.symlink_to(first)

        (self.checkout / release.SCOPE).write_text("next fixture")
        revision = self.commit()
        self.install("--upgrade", "--dry-run")
        self.assertEqual(link.readlink(), first)
        self.assertEqual(self.install("--upgrade")["updated_skills"], 1)
        self.assertEqual(link.readlink(), self.base / "releases" / revision / "tools/skills/rally")
        self.assertEqual(extra.readlink(), first)
        self.assertEqual(self.install("--rollback", self.revision)["updated_skills"], 1)
        self.assertEqual(link.readlink(), first)

    def test_preserve_unrelated_command_even_with_upgrade(self):
        self.command.parent.parent.mkdir(mode=0o700)
        self.command.parent.mkdir(mode=0o755)
        self.command.write_text("existing")
        error = self.install("--upgrade", expected=1)["error"]
        self.assertIn("unrelated", error)
        self.assertIn("backup", error)
        self.assertEqual(self.command.read_text(), "existing")
        other = self.home / "original"
        self.command.rename(other)
        self.command.symlink_to(other)
        self.assertIn("unrelated", self.install("--upgrade", expected=1)["error"])
        self.assertEqual(self.command.readlink(), other)
        self.assertEqual(other.read_text(), "existing")
        self.assertFalse(self.base.exists())

    def test_group_writable_bin_uses_only_the_private_command(self):
        self.command.parent.parent.mkdir(mode=0o700)
        self.command.parent.mkdir()
        self.command.parent.chmod(0o775)
        self.command.write_text("unmanaged")
        self.env["PATH"] = str(self.command.parent) + os.pathsep + self.env["PATH"]
        preview = self.install("--dry-run")
        self.assertFalse(self.base.exists())
        self.assertEqual(preview["command"], str(self.private))
        first = self.install()
        self.assertEqual(first["command"], str(self.private))
        self.assertIn("rally-tools/bin", first["path_hint"])
        self.assertIn("group-writable", first["notice"])
        self.assertEqual(self.service_version(), self.revision)
        (self.checkout / release.SCOPE).write_text("next")
        new = self.commit()
        self.install("--upgrade")
        self.assertEqual(self.service_version(), new)
        self.assertEqual(self.command.read_text(), "unmanaged")
        self.assertEqual(self.command.parent.stat().st_mode & 0o777, 0o775)

    def test_other_writable_bin_and_shared_installation_ancestors_are_rejected(self):
        self.command.parent.parent.mkdir(mode=0o700)
        self.command.parent.mkdir()
        self.command.parent.chmod(0o777)
        for args in (("--dry-run",), ()):
            self.assertIn("chmod go-w", self.install(*args, expected=1)["error"])
        self.command.parent.chmod(0o755)
        self.command.parent.parent.chmod(0o775)
        self.assertIn("chmod go-w", self.install(expected=1)["error"])
        self.assertFalse(self.base.exists())
        self.assertFalse(self.command.exists())

    def test_symlinked_home_explains_the_physical_path(self):
        logical = self.home / "logical"
        logical.symlink_to(self.home)
        self.env["HOME"] = str(logical)
        for args in (("--dry-run",), ()):
            self.assertIn("export HOME=" + shlex.quote(str(self.home)), self.install(*args, expected=1)["error"])
        self.assertFalse(self.base.exists())

    def test_previous_format_command_migrates_without_losing_the_old_release(self):
        self.install()
        old = self.private.readlink()
        self.command.unlink()
        self.command.symlink_to(old)
        self.private.unlink()
        (self.checkout / release.SCOPE).write_text("next")
        new = self.commit()
        self.assertIn("--upgrade", self.install(expected=1)["error"])
        self.assertEqual(self.install("--upgrade")["previous"], self.revision)
        self.assertEqual(self.command.readlink(), self.private)
        self.assertEqual(self.service_version(), new)
        self.assertEqual(self.invoke(old, "--version").stdout.strip(), self.revision)

    def test_rollback_requires_an_existing_verified_release(self):
        (self.checkout / release.SCOPE).write_text("next")
        current = self.commit()
        self.install()
        for value in ("HEAD", "../old", "a" * 40, self.revision):
            self.install("--rollback", value, expected=1)
        self.assertEqual(self.service_version(), current)
        self.assertFalse((self.base / "releases" / self.revision).exists())
        (self.checkout / release.SCOPE).write_text("another fixture")
        new = self.commit()
        self.install("--upgrade")
        (self.base / "releases" / current / release.SCOPE).write_text("changed")
        self.assertIn(str(release.SCOPE), self.install("--rollback", current, expected=1)["error"])
        self.assertEqual(self.service_version(), new)

    def test_interrupted_receipt_publication_cannot_publish_an_empty_receipt(self):
        probe = """import os, sys
sys.path.insert(0, sys.argv[1])
import install
os.umask(0o077)
def interrupt(fd):
    raise OSError("simulated interrupted receipt")
os.fsync = interrupt
try:
    install.install()
except OSError as exc:
    assert str(exc) == "simulated interrupted receipt"
else:
    raise AssertionError("missing interruption")
"""
        self.invoke(sys.executable, "-I", "-B", "-c", probe, str(self.checkout / "tools"))
        self.assertFalse(os.path.lexists(self.base / release.INSTALL_RECORD))
        self.assertFalse(os.path.lexists(self.private))
        self.install()
        self.assertEqual(json.loads((self.base / release.INSTALL_RECORD).read_text()), release.RECORD)

    def test_shared_or_invalid_installation_is_preserved(self):
        self.install()
        target = self.private.readlink()
        target.chmod(0o775)
        self.assertIn("tools/rally", self.install("--dry-run", expected=1)["error"])
        self.assertEqual(target.stat().st_mode & 0o777, 0o775)
        target.chmod(0o700)
        marker = self.base / release.INSTALL_RECORD
        marker.write_text("{}")
        self.assertIn("install receipt", self.install(expected=1)["error"])
        self.assertEqual(marker.read_text(), "{}")

    def test_reinstall_preserves_a_locally_changed_release(self):
        first = self.install()
        previous = self.command.resolve()
        template = Path(first["launcher"]).parent / release.SCOPE
        template.write_text("preserve local change")
        self.assertIn(str(release.SCOPE), self.install("--dry-run", expected=1)["error"])
        self.install("--upgrade", expected=1)
        self.assertEqual(template.read_text(), "preserve local change")
        self.assertEqual(self.command.resolve(), previous)

    def test_dirty_tools_and_scope_template_refuse_installation(self):
        for name in ("tools/request.py", "tools/extra.py", release.SCOPE):
            with self.subTest(name=name):
                path = self.checkout / name
                original = path.read_bytes() if path.exists() else None
                path.write_text("local changes")
                self.assertIn("clean revision", self.install(expected=1)["error"])
                self.assertEqual(path.read_text(), "local changes")
                self.assertFalse((self.home / ".local").exists())
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)


class ManagedSender(unittest.TestCase):
    setUp = InstallerTests.setUp
    invoke = InstallerTests.invoke
    git = InstallerTests.git
    commit = InstallerTests.commit
    install = InstallerTests.install

    def root(self):
        # A sibling outside the group-writable home, with shell metacharacters.
        parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = parent / "desk's $HOME"
        root.mkdir(mode=0o700)
        self.home.chmod(0o770)
        self.command.parent.mkdir(parents=True)
        self.command.symlink_to(self.checkout / "tools/rally")
        return root

    def roster(self, root, **fields):
        path = root / ".local/state/rally/config.json"
        for directory in (root / ".local", root / ".local/state", path.parent):
            directory.mkdir(mode=0o700, exist_ok=True)
        config = {"members": {"desktop": "d1", "laptop": "d2"}, "workers": ["laptop"], "self": "desktop"}
        path.write_text(json.dumps(dict(config, **fields)))
        path.chmod(0o600)
        return path

    def test_shared_home_is_untouched_and_verification_uses_both_private_pins(self):
        root = self.root()
        args = ("--sender-root", root)
        path = self.roster(root)
        original = path.read_bytes()
        shared = self.home / ".local/state/rally/requests"
        shared.mkdir(parents=True)
        (shared / "original").write_text("leave alone")
        preview = self.install(*args, "--dry-run")
        self.assertFalse((root / ".local/share").exists())
        self.assertFalse((root / "bin").exists())
        result = self.install(*args)
        self.assertEqual(result["command"], preview["command"])
        self.assertEqual(result["role"], "initiator-only")
        self.assertEqual(result["roster"], str(path))
        command = Path(result["command"])
        self.assertEqual(command, root / "bin/rally")
        self.assertEqual(command.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.invoke(command, "--version").stdout.strip(), self.revision)
        report = json.loads(self.invoke(command, "verify", "--target", "desktop").stdout)
        self.assertTrue(report["ready"])
        self.assertEqual(report["machines"]["desktop"], dict(state="sender-verified", cli=self.revision))
        self.assertEqual(self.install(*args)["previous"], self.revision)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o770)
        self.assertEqual(self.command.readlink(), self.checkout / "tools/rally")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual((shared / "original").read_text(), "leave alone")
        self.assertFalse((path.parent / "requests").exists())
        self.assertFalse((path.parent / "peer.sqlite").exists())
        self.assertIn("private sender roster", self.invoke(command, "--config", self.home / "alternate",
                                                        "verify", "--target", "desktop", expected=1).stderr)
        self.invoke(command, "upgrade", "--checkout", self.checkout, "--check")
        record = root / ".local/share/rally-tools" / release.INSTALL_RECORD
        record.write_text("{}")
        self.assertIn("receipt", self.invoke(command, "--version", expected=1).stderr)
        self.assertIn("receipt", self.install(*args, "--upgrade", expected=1)["error"])

    def test_managed_upgrade_rollback_and_clean_start(self):
        root = self.root()
        args = ("--sender-root", root)
        result = self.install(*args)
        command = Path(result["command"])
        original = command.stat().st_ino
        self.assertEqual(result["next"], "rally init --help")
        self.invoke(command, "init", "--help")
        path = self.roster(root)
        (self.checkout / "tools/test-marker").write_text("new")
        newer = self.commit()
        plan = json.loads(self.invoke(command, "upgrade", "--checkout", self.checkout).stdout)
        self.invoke(command, "upgrade", "--checkout", self.checkout, "--apply", plan["plan"])
        self.assertEqual(self.invoke(command, "--version").stdout.strip(), newer)
        self.install(*args, "--rollback", self.revision)
        self.assertEqual(self.invoke(command, "--version").stdout.strip(), self.revision)
        self.assertEqual(command.stat().st_ino, original)
        self.assertFalse((path.parent / "peer.sqlite").exists())
        self.assertFalse((root / ".agents").exists())

    def test_no_shared_redirected_or_confined_root_or_foreign_command(self):
        root = self.root()
        redirected = root.parent / "redirected"
        redirected.symlink_to(root)
        child = self.home / "private"
        child.mkdir(mode=0o700)
        for value in (redirected, child, root.parent / "missing", "relative", self.home):
            self.install("--sender-root", value, expected=1)
        self.assertEqual(list(root.iterdir()), [])
        root.chmod(0o750)
        self.assertIn("0700", self.install("--sender-root", root, expected=1)["error"])
        root.chmod(0o700)
        (root / "bin").mkdir(mode=0o700)
        foreign = root / "bin/rally"
        foreign.write_text("other program")
        self.assertIn("unrelated", self.install("--sender-root", root, "--upgrade", expected=1)["error"])
        self.assertEqual(foreign.read_text(), "other program")
        self.assertFalse((root / ".local").exists())

    def test_init_creates_private_sender_state_even_under_a_shared_umask(self):
        self.addCleanup(os.umask, os.umask(0o002))
        root = self.root()
        command = self.install("--sender-root", root)["command"]
        tool = self.home / "bin/tailscale"
        state = dict(Self=dict(ID="d1", HostName="desktop"), Peer={"d2": dict(ID="d2", HostName="laptop")})
        tool.write_text("#!/bin/sh\necho " + shlex.quote(json.dumps(state)) + "\n")
        tool.chmod(0o700)
        rejected = self.invoke(command, "init", "--worker", "desktop", "--peer", "laptop", expected=1)
        self.assertIn("private sender", rejected.stderr)
        self.assertFalse((root / ".local/state").exists())
        accepted = self.invoke(command, "init", "--peer", "desktop", "--worker", "laptop")
        self.assertEqual(json.loads(accepted.stdout)["role"], "initiator-only")
        path = root / ".local/state/rally/config.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for directory in (root / ".local", root / ".local/state", path.parent):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.invoke(command, "--version").stdout.strip(), self.revision)
        path.parent.chmod(0o770)
        self.assertIn("Shared write access", self.invoke(command, "--version", expected=1).stderr)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o770)

    def test_roster_permissions_role_and_alias_revalidated_at_startup(self):
        root = self.root()
        args = ("--sender-root", root)
        self.roster(root, node={})
        self.assertIn("initiator-only", self.install(*args, expected=1)["error"])
        path = self.roster(root)
        command = self.install(*args)["command"]
        path.chmod(0o660)
        self.assertIn("private", self.invoke(command, "version", expected=1).stderr)
        self.roster(root, workers=["desktop"])
        self.assertIn("initiator-only", self.invoke(command, "--version", expected=1).stderr)
        self.roster(root)
        self.env["XDG_STATE_HOME"] = str(self.home / ".cache/rally-sandbox/sample/state")
        self.assertIn("confined", self.invoke(command, "version", expected=1).stderr)
        self.env.pop("XDG_STATE_HOME")
        root.chmod(0o770)
        self.assertIn("0700", self.invoke(command, "version", expected=1).stderr)
        root.chmod(0o700)
        alias = root / ".local/bin/rally"
        target = alias.resolve()
        alias.unlink()
        alias.symlink_to(target)
        self.assertIn("pin changed", self.invoke(command, "version", expected=1).stderr)
