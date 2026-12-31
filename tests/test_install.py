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
