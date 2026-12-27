"""Check consumer closure and shipped configuration with the same code as the CLI."""
import ast
import json
from pathlib import Path
import re
import unittest

from tests.genericity import tracked
from tools.dispatcher import meter, routes


ROOT = Path(__file__).resolve().parents[1]


class MigrationTests(unittest.TestCase):
    def test_every_retired_module_is_absent_from_runtime_and_operator_inputs(self):
        table = (ROOT / "docs/migration.md").read_text().split("The old HTML")[0]
        names = set()
        for row in table.splitlines():
            if row.startswith("| "):
                names.update(re.findall(r"`([a-z_]+)`", row.split("|")[1]))
        self.assertEqual(len(names), 45)
        for name in tracked(ROOT):
            if not name.startswith(("tools/", "skills/", "skill/", "templates/", "automations/")):
                continue
            text = (ROOT / name).read_text()
            self.assertNotIn(Path(name).stem, names)
            for old in names:
                self.assertNotIn(old + ".py", text, name)
            if name.endswith(".py"):
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotIn(node.module, names)
                    if isinstance(node, ast.Import):
                        self.assertFalse({alias.name for alias in node.names} & names)

    def test_navigation(self):
        for name in tracked(ROOT):
            if name.endswith(".md"):
                path = ROOT / name
                for link in re.findall(r'\]\(([^) ]+)', path.read_text()):
                    if "://" in link:
                        continue
                    dest, _, anchor = link.partition("#")
                    target = path.parent / dest if dest else path
                    self.assertTrue(target.is_file(), (name, link))
                    if anchor and target.suffix == ".md":
                        headings = re.findall(r"^#{1,6} +(.+)$", target.read_text(), re.M)
                        slugs = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                        self.assertIn(anchor, slugs, (name, link))

    def test_generic_order_and_expired_sample(self):
        config = json.loads((ROOT / "templates/dispatcher.example.json").read_text())
        self.assertNotIn("jobs", config)
        pool = config["nodes"]["node-a"]["pool"]
        cache = ROOT / "templates/dispatcher.example-cache.json"
        self.assertEqual(meter.read(cache, pool, 90, now=101)["model"], "example")
        with self.assertRaises(ValueError):
            meter.read(cache, pool, 90)
