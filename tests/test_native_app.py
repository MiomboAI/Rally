from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import native_app, darwin


class NativeBundle(unittest.TestCase):
    def test_identity_and_read_grant_are_bound_to_bundle(self):
        with tempfile.TemporaryDirectory() as d, patch.object(Path, "home", return_value=Path(d).resolve()):
            home = Path.home()
            cli = home / ".local/bin" / native_app.BINARY
            bundle = home / ".local/share" / cli.name / "versions/bundles/1.0.0@123.456" / (cli.name + ".app")
            binary = bundle / "Contents/MacOS" / cli.name
            binary.parent.mkdir(parents=True)
            binary.touch()
            cli.parent.mkdir()
            cli.symlink_to(binary)
            env = {"HOME": str(home / "isolated"), "RALLY_TASK": "inspection"}
            with patch.object(subprocess, "run") as verify:
                self.assertEqual(darwin.executable(cli.name), str(binary))
                self.assertEqual(native_app.search_path({"agent": cli.name}, "/bin"), f"{binary.parent}:/bin")
                args, policy = native_app.configure(str(binary), env, "test")
                self.assertIn(f"APP={bundle}", args)
                self.assertNotIn("file-write", policy)
                self.assertEqual(env["HOME"], str(home / "isolated"))
                self.assertIn(f"CONFIG={home / ('.' + cli.name)}", args)
                self.assertNotIn('subpath (param "CONFIG")', policy)
                env["RALLY_TASK"] = "a" * 32
                args, policy = native_app.configure(str(binary), env, "test")
                self.assertIn(f"TRANSCRIPT={home / ('.' + cli.name) / 'projects' / ('rally-' + 'a'*32)}", args)
                self.assertNotIn('subpath (param "PROJECTS")', policy)
                env["RALLY_TASK"] = "../other"
                with self.assertRaises(ValueError):
                    native_app.configure(str(binary), env, "test")
                self.assertEqual(verify.call_args.args[0][-1], str(binary))
                self.assertEqual(verify.call_args.kwargs["timeout"], 30)
                verify.side_effect = subprocess.TimeoutExpired("signature", 30)
                with self.assertRaises(subprocess.TimeoutExpired):
                    native_app.installed()
                verify.side_effect = subprocess.CalledProcessError(1, "signature")
                with self.assertRaises(subprocess.CalledProcessError):
                    darwin.executable(cli.name)
            with patch.object(native_app, "installed", return_value=binary), self.assertRaises(ValueError):
                native_app.configure(str(home / cli.name), env, "test")
