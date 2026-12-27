"""Helper processes, including a real worker CLI in a synthetic home."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.dispatcher import scratch, wire, worker


class HelperScratchTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = dict(HOME=str(self.home), TMPDIR=str(self.home), TMP=str(self.home),
                        TEMP=str(self.home), PWD=str(self.home))

    def test_desktop_keeps_its_private_directory_and_refuses_redirects(self):
        folder, env = scratch.desktop(self.home)
        self.assertEqual(set(env.values()), {str(folder)})
        evidence = folder / "kept"
        evidence.write_text("untouched")
        self.assertEqual(scratch.desktop(self.home)[0], folder)
        self.assertEqual(evidence.read_text(), "untouched")
        other = self.home / "another"
        other.mkdir()
        (other / ".local").symlink_to(self.home / ".local")
        with self.assertRaises(ValueError):
            scratch.desktop(other)

    def test_concurrent_calls_get_private_scratch_and_leave_caller_alone(self):
        code = """
import json, os, stat, sys
path = os.getcwd()
names = ['PWD', 'TMPDIR', 'TMP', 'TEMP']
assert all(os.environ[k] == path for k in names)
assert path != os.environ['HOME']
assert stat.S_IMODE(os.stat(path).st_mode) == 0o700
assert os.umask(0o077) == 0o077
print(json.dumps([path,sys.stdin.read()]))
"""
        caller = Path.cwd()
        with patch.dict(os.environ, self.env), ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(lambda _: wire.invoke(
                [sys.executable, "-I", "-B", "-c", code], data=b"example"), range(6)))
            self.assertEqual(os.environ["TMPDIR"], str(self.home))
        rows = [json.loads(r) for r in replies]
        self.assertEqual(len(set(r[0] for r in rows)), len(rows))
        self.assertTrue(all(r[1] == "example" and not Path(r[0]).exists() for r in rows))
        self.assertEqual(Path.cwd(), caller)
        self.assertFalse(list(self.home.iterdir()))

    def test_preserves_unexpected_helper_output_even_on_failure(self):
        receipt = self.home / "location"
        code = """
import os, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(os.getcwd())
pathlib.Path('leftover').write_text('keep')
sys.exit(1)
"""
        with patch.dict(os.environ, self.env), self.assertRaises(RuntimeError):
            wire.invoke([sys.executable, "-I", "-c", code, str(receipt)])
        scratch = Path(receipt.read_text())
        self.assertNotEqual(scratch, self.home)
        self.assertEqual((scratch / "leftover").read_text(), "keep")
        (scratch / "leftover").unlink()
        scratch.rmdir()
        self.assertFalse((self.home / "leftover").exists())

    def test_worker_subprocesses_do_not_start_in_remote_home(self):
        tools = self.home / "bin"
        tools.mkdir()
        (self.home / "projects").mkdir()
        # These inert executables replace the two read-only system observations.
        for name in ["tmux", "du"]:
            fake = tools / name
            fake.write_text("""#!/bin/sh
set -eu
test "$PWD" != "$HOME" && test "$PWD" = "$TMPDIR" || exit 9
test "$TMP" = "$TEMP" && test "$TEMP" = "$PWD" || exit 9
if [ "${0##*/}" = du ]; then echo 1; fi
""")
            fake.chmod(0o700)
        result = subprocess.run([sys.executable, "-I", "-B", worker.__file__, "hygiene"],
                                env={**os.environ, **self.env, "PATH": str(tools)}, cwd=self.home,
                                capture_output=True, timeout=12, check=True)
        self.assertEqual(json.loads(result.stdout)["errors"], [])
        self.assertEqual(set(self.home.iterdir()), {tools, self.home / "projects"})
