"""Audit the full index, including unanticipated file types."""
from pathlib import Path
import unittest

from tests.genericity import deployment_terms, issues, tracked


ROOT = Path(__file__).resolve().parents[1]


class PublicationTests(unittest.TestCase):
    def test_tracked_tree(self):
        terms = deployment_terms()
        for name in tracked(ROOT):
            with self.subTest(name=name):
                self.assertEqual(issues(name, (ROOT / name).read_text(), terms), [])

    def test_private_content(self):
        address = ".".join(["10", "23", "4", "2"])
        for content in (address, "host" + ".ts.net", "api_" + "token: hidden",
                        "-----BEGIN " + "PRIVATE KEY-----", "pool" + ": actual-name",
                        "example" + "@private.invalid-domain.org", "unlisted",
                        '  "owner": ' + '"actual-name",'):
            with self.subTest(content=content):
                self.assertTrue(issues("example.md", content, ("unlisted",)))
        for name in (".dispatcher/state", "dispatcher.json", "file.key", ".env"):
            self.assertTrue(issues(name, ""))

    def test_scheduled_requests(self):
        from tools.job_lint import arguments
        files = [name for name in tracked(ROOT) if name.endswith(".job")]
        self.assertTrue(files)
        for name in files:
            self.assertTrue(arguments((ROOT / name).read_text()))
