"""Local validation, logical project paths, and cross-platform input names."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import request
from tools.dispatcher import packets


class LocalInputs(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_packet_accepts_regular_unicode_and_dotfiles(self):
        for name in (".gitignore", "review notes.md", "résumé (2).txt"):
            (self.home/name).write_text("sample")
        data = packets.unpack(packets.capture(self.home))
        self.assertEqual(set(data), {p.name for p in self.home.iterdir()})
        for name in ("", ".", "..", "a/../b", "/x", "a//b", "a\nb", "a\\b"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "invalid input"):
                packets.unpack(json.dumps({name:""}).encode())

    def test_logical_cwd_must_match_the_physical_directory(self):
        volume = self.home/"volume"
        (volume/"sub").mkdir(parents=True)
        logical = self.home/"projects"/"sample"
        logical.parent.mkdir()
        logical.symlink_to(volume, target_is_directory=True)
        with patch.object(request.mailbox, "local_project", return_value=""), \
                patch.object(Path,"cwd",return_value=volume/"sub"):
            with patch.dict(os.environ,PWD=str(logical/"sub")):
                self.assertEqual(request.project_here(self.home),"sample")
            with patch.dict(os.environ,PWD=str(logical)):
                self.assertIsNone(request.project_here(self.home))

    def test_invalid_flags_and_orders_are_never_pending(self):
        for args in (["--wait","-2","load"],["submit","--agents","0","--task","test"],
                     ["submit","--task","test","--harness","unknown"],
                     ["submit","--task","test","--harness","pi","--fast"],
                     ["submit","--task","test","--effort","invalid"],
                     ["submit","--unknown"]):
            result = subprocess.run([sys.executable,"-I",request.__file__,*args],
                                    capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode,1)
            self.assertIn("error",json.loads(result.stderr))
