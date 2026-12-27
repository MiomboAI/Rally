"""Worker-local MCP inventory with synthetic registries only."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tools.dispatcher import inventory_mcp as mcp


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        # Fixture libraries and registries are private even with a shared default mask.
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.source = self.home / "catalog.json"
        self.target = self.home / "settings.json"
        self.table = "mcpServers"
        self.name = "sample"
        self.entry = {"command": "sample-command", "args": ["--stdio"], "env": {"PRIVATE": "local-only"}}
        self.other = {"url": "https://example.invalid/"}
        self.catalog()

    def catalog(self):
        self.source.write_text(json.dumps({self.table: {self.name: self.entry, "other": self.other}}))

    def args(self, owned=None):
        return self.home, self.target.name, self.table, self.source.name, self.name, owned

    def row(self, owned=None):
        return mcp.describe(*self.args(owned))[0]

    def apply(self, action, owned=None, row=None):
        return mcp.apply(*self.args(owned), action, (row or self.row(owned))["token"])

    def test_lifecycle_preserves_unrelated_entries_and_settings(self):
        initial = {self.table: {"manual": self.other}, "theme": ["dark", False, 0.25]}
        self.target.write_text(json.dumps(initial))
        first = self.row()
        self.assertEqual(first["actions"], ["install"])
        owned = self.apply("install")
        self.assertEqual(owned, mcp.digest(self.entry))
        row, private = mcp.describe(*self.args(owned))
        self.assertEqual(private, owned)
        self.assertEqual(row["state"], "installed")
        self.assertEqual(row["actions"], ["uninstall"])
        for hidden in ("local-only", "sample-command", "example.invalid", str(self.home), owned):
            self.assertNotIn(hidden, json.dumps([first, row]))
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.entry["args"] = ["new"]
        self.catalog()
        self.assertEqual(self.row(owned)["actions"], ["update", "uninstall"])
        with self.assertRaises(ValueError):
            self.apply("uninstall", owned, row)
        new = self.apply("update", owned)
        self.assertNotEqual(owned, new)
        self.assertEqual(json.loads(self.target.read_text())[self.table][self.name], self.entry)
        self.assertIsNone(self.apply("uninstall", new))
        self.assertEqual(json.loads(self.target.read_text()), initial)

    def test_unmanaged_equal_and_modified_are_never_overwritten(self):
        owned = self.apply("install")
        self.assertEqual(self.row()["state"], "unmanaged")
        self.assertEqual(self.row()["actions"], [])
        row = self.row(owned)
        manual = json.dumps({self.table: {self.name: self.other}})
        self.target.write_text(manual)
        self.assertEqual(self.row(owned)["state"], "modified")
        for action in ("uninstall", "install", "update"):
            with self.assertRaises(ValueError):
                self.apply(action, owned, row)
            with self.assertRaises(ValueError):
                self.apply(action, owned)
        self.assertEqual(self.target.read_text(), manual)

    def test_independent_batch_tokens(self):
        first = self.row()
        self.name = "other"
        second = self.row()
        self.assertNotEqual(first["token"], second["token"])
        self.apply("install", row=second)
        self.name = "sample"
        self.apply("install", row=first)
        self.assertEqual(json.loads(self.target.read_text()), json.loads(self.source.read_text()))

    def test_recheck_disk_after_staging(self):
        self.target.write_text("{}")
        updated = '{"edited":true}'
        with mock.patch.object(mcp.os, "fsync", side_effect=lambda fd: self.target.write_text(updated)):
            with self.assertRaises(ValueError):
                self.apply("install")
        self.assertEqual(self.target.read_text(), updated)
        self.assertEqual(set(self.home.iterdir()), {self.source, self.target})

    def test_refuse_malformed_catalog_and_registry(self):
        for value in (None, {}, {"command": " "}, {"url": "sample", "disabled": True},
                      {"command": "x", "args": 1}, {"command": "x", "url": "x"}):
            self.entry = value
            self.catalog()
            self.assertEqual(self.row()["state"], "blocked")
        self.entry = {"command": "sample"}
        self.catalog()
        for text in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":0.10000000000000000000001}',
                     '{"x":1e99999999999999999999999999999999}',
                     '{"mcpServers":[]}', "private-settings", " " * (1024 * 1024 + 1)):
            self.target.write_text(text)
            self.assertEqual(self.row()["actions"], [])
            with self.assertRaises(ValueError) as error:
                self.apply("install")
            self.assertNotIn("private-settings", str(error.exception))
            self.assertEqual(self.target.read_text(), text)

    def test_path_and_link_checks(self):
        for path in ("../settings.json", "/settings.json", "./settings.json", "catalog.json"):
            row, _ = mcp.describe(self.home, path, self.table, self.source.name, self.name, None)
            self.assertEqual(row["state"], "blocked")
        (self.home / "linked").symlink_to(self.home, target_is_directory=True)
        row, _ = mcp.describe(self.home, "linked/settings.json", self.table, self.source.name, self.name, None)
        self.assertEqual(row["state"], "blocked")
        self.target.symlink_to(self.source)
        self.assertEqual(self.row()["state"], "blocked")
        self.target.unlink()
        os.link(self.source, self.target)
        self.assertEqual(self.row()["state"], "blocked")
        self.target.unlink()
        actual = self.source.rename(self.home / "original.json")
        self.source.symlink_to(actual)
        self.assertEqual(self.row()["state"], "blocked")

    def test_toml_round_trip_preserves_comments_and_unrelated_bytes(self):
        self.target = self.home / "settings.toml"
        self.source = self.home / "catalog.toml"
        self.table, self.name = "mcp_servers", 'Example "Å"'
        header = "[mcp_servers." + json.dumps(self.name, ensure_ascii=False) + "]\n"
        self.source.write_text(header + 'command = "sample"\nenv = { EXAMPLE = "local-only" }\n')
        initial = '# note\r\n[other]\r\ndate = 2020-01-01\r\nx = "a" # keep'
        self.target.write_bytes(initial.encode())
        owned = self.apply("install")
        self.assertTrue(self.target.read_bytes().startswith(initial.encode()))
        self.source.write_text(header + 'command = "updated"\n')
        new = self.apply("update", owned)
        self.assertEqual(new, mcp.digest({"command": "updated"}))
        saved = self.target.read_bytes()
        self.target.write_bytes(saved.replace(b'"updated"', b'"updated" # keep'))
        self.assertEqual(self.row(new)["actions"], [])
        self.target.write_bytes(saved)
        self.apply("uninstall", new)
        self.assertEqual(self.target.read_bytes(), initial.encode())
