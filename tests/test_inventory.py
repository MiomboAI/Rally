"""Exercise actual directory layouts and Git metadata in disposable homes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tools.dispatcher import hygiene, inventory, layout, observations, routes, worker


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.base / "fixture"
        self.projects = self.home / "projects"
        self.projects.mkdir(parents=True)
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.policy = dict(native=["Sample SDK"], mounts={})

    def scan(self):
        return inventory.projects(self.projects, self.policy, observations.output)

    def repo(self, path):
        path.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        project_dir = path if path.parent == self.projects else path.parent
        for cmd in (["init", "-q"], ["-c", "user.name=sample", "-c", "user.email=sample@example.com",
                                    "commit", "-qm", "initial", "--allow-empty"],
                    ["worktree", "add", "-qd", str(project_dir / "worktrees" / path.name)]):
            subprocess.run(["git", "-C", path, *cmd], check=True, env=env, capture_output=True)

    def test_exact_names_no_prose_or_implicit_symlink_exceptions(self):
        (self.home / "AGENTS.md").write_text("This text mentions work, workspace and ops.")
        (self.home / "Sample SDK").mkdir()
        (self.home / "work").mkdir()
        (self.home / "workspace").touch()
        (self.home / "ops").symlink_to(self.base / "absent")
        (self.home / ".hidden/skills").mkdir(parents=True)
        (self.home / ".regular/skills").mkdir(parents=True)
        (self.home / ".regular/config").touch()
        report = inventory.home(self.home, self.policy)
        self.assertEqual(report["visible"], 6)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["skill_roots"], [".hidden"])
        self.assertEqual([(e["name"], e["kind"]) for e in report["strays"]],
                         [("ops", "link"), ("work", "directory"), ("workspace", "file")])
        self.policy["native"].append(".hidden")
        self.assertEqual(inventory.home(self.home, self.policy)["skill_roots"], [])
        self.assertTrue((self.home / "ops").is_symlink())

    def test_declared_links_verify_exactly_without_grant(self):
        (self.projects / "sample").mkdir()
        (self.projects / "sample" / "README.md").touch()
        (self.projects / "sample" / "NOTES.md").symlink_to("README.md")
        (self.projects / "sample" / "preserved").symlink_to("/vol/projects/sample/preserved")
        self.policy["links"] = {"sample/NOTES.md": "README.md",
                                "sample/preserved": "/vol/projects/sample/preserved"}
        self.assertEqual(self.scan()["errors"], [])
        self.policy["links"]["sample/preserved"] = "/vol/projects/sample/other"
        self.assertEqual(self.scan()["errors"], ["declared link differs at sample/preserved"])
        self.policy["links"] = {"sample/absent": "/vol/projects/sample/absent"}
        self.assertIn("declared link unavailable sample/absent", self.scan()["errors"])
        with self.assertRaises(ValueError):
            layout.validate({"mounts": {"sample": "/vol/projects/sample"},
                             "links": {"sample/preserved": "/vol/projects/sample/preserved"}})

    def test_invalid_declarations_never_replace_working_policy(self):
        for bad in (None, {"allow": []}, {"native": ["*"]}, {"native": [".."]},
                    {"native": [123]}, {"native": ["a/b"]}, {"native": ["a", "a"]},
                    {"mounts": {"sample": "/storage/projects/other"}},
                    {"mounts": {"sample": "/storage/../projects/sample"}},
                    {"mounts": {"sample/.git": "/storage/projects/sample/.git"}},
                    {"mounts": {"sample": "/storage/projects/sample",
                                "sample/repo": "/storage/projects/sample/repo"}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                routes.Routes({"nodes": {"node-a": {"filesystem": bad}}})

    def test_physical_and_mounted_clones_and_project_root_clone(self):
        self.repo(self.projects / "sample-a" / "repo-a")
        self.repo(self.projects / "sample-b")
        for key in ("sample-c", "sample-d/repo-d"):
            target = self.base / "volume/projects" / key
            self.repo(target / "repo-c" if key == "sample-c" else target)
            link = self.projects / key
            link.parent.mkdir(exist_ok=True)
            link.symlink_to(target, target_is_directory=True)
            self.policy["mounts"][key] = str(target)
        with patch.dict(os.environ, GIT_DIR=str(self.base / "wrong")):
            report = self.scan()
        self.assertEqual(report["misplaced"], ["sample-b"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(len(report["repositories"]), 4)
        self.assertEqual(len({w["path"] for w in report["worktrees"]}), 4)

    def test_unapproved_retargeted_and_missing_volumes_are_visible(self):
        first = self.base / "volume/projects/sample"
        second = self.base / "other/projects/sample"
        first.mkdir(parents=True)
        second.mkdir(parents=True)
        path = self.projects / "sample"
        path.symlink_to(first)
        self.assertTrue(self.scan()["errors"])
        self.policy["mounts"]["sample"] = str(first)
        self.assertFalse(self.scan()["errors"])
        path.unlink()
        path.symlink_to(second)
        self.assertTrue(self.scan()["errors"])
        path.unlink()
        self.assertTrue(self.scan()["errors"])
        inside = self.home / "data/projects/sample"
        inside.mkdir(parents=True)
        path.symlink_to(inside)
        with self.assertRaises(ValueError):
            layout.Layout(self.home, {"sample": str(inside)}).workshop("sample")

    def test_broken_repository_or_git_marker_preserves_siblings(self):
        (self.projects / "sample/a/.git").mkdir(parents=True)
        (self.projects / "sample/b").mkdir()
        (self.projects / "sample/b/.git").symlink_to(self.projects / "sample/a/.git")
        self.repo(self.projects / "sample/c")
        report = self.scan()
        self.assertEqual(len(report["errors"]), 2)
        self.assertEqual(report["repositories"], [dict(path="sample/c", linked=1)])
        self.assertEqual(len(report["worktrees"]), 1)

    def test_incomplete_output_and_unreadable_directories_are_not_empty_success(self):
        (self.projects / "sample/repo/.git").mkdir(parents=True)
        for data in ("", "truncated", "worktree /wrong\0\0"):
            self.assertTrue(inventory.projects(self.projects, {}, lambda *args: data)["errors"])
        with patch.object(Path, "iterdir", side_effect=PermissionError):
            self.assertTrue(inventory.home(self.home, {})["errors"])
            self.assertTrue(self.scan()["errors"])

    def test_probe_keeps_git_out_of_the_scheduling_loop(self):
        with patch.object(observations, "probe", side_effect=lambda *_: {}):
            brief = worker.execute("probe", {"filesystem": self.policy})
            full = worker.execute("probe", {"filesystem": self.policy, "inventory": True})
        self.assertIn("home", brief)
        self.assertNotIn("projects", brief)
        self.assertEqual(full["projects"]["errors"], [])
        self.assertTrue(hygiene.project_status(full["projects"], dict(ttl=90, filesystem=self.policy),
                                               time.time())[0])

    def test_history_survives_an_outage_and_closes_only_on_complete_scan(self):
        nodes = {"node-a": {"ttl": 60}}
        path = self.home / "unexpected"
        path.touch()
        sample = dict(worker="node-a", home=inventory.home(self.home, {}))
        samples = {"node-a": sample}
        now = time.time()
        initial = hygiene.track(nodes, samples, {}, now)
        self.assertEqual(initial["node-a"]["since"], {"unexpected": now})
        state = self.base / "latest.json"
        state.write_text(json.dumps(dict(home_findings=initial)))
        offline = hygiene.track(nodes, {}, hygiene.previous(state), now + 1)
        self.assertFalse(offline["node-a"]["current"])
        path.unlink()
        sample["home"] = inventory.home(self.home, {})
        with patch.dict(sample["home"], errors=["incomplete"]):
            partial = hygiene.track(nodes, samples, offline, now + 2)
            self.assertEqual(partial["node-a"]["since"], initial["node-a"]["since"])
        self.assertEqual(hygiene.track(nodes, samples, partial, now + 3)["node-a"]["since"], {})

    def test_daily_and_on_demand_preserve_worker_failures(self):
        with patch.object(observations, "incarnations", return_value=[]), \
                patch.object(observations, "output", return_value="123"):
            report = observations.hygiene(self.projects)
        adapter = Mock(nodes={n: {"ttl": 90} for n in ("node-a", "node-b", "node-c")}, config={})

        def answer(name, op, **kwargs):
            self.assertEqual(op, "hygiene")
            if name == "node-c":
                raise OSError("unreachable")
            return dict(report, worker="node-a")

        adapter.request.side_effect = answer
        results = hygiene.collect(adapter)
        self.assertTrue(results["node-a"]["passed"])
        self.assertFalse(results["node-b"]["passed"])
        self.assertFalse(results["node-c"]["passed"])
        lines = hygiene.table(results).splitlines()
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[1].split()[:2], ["node-a", "pass"])
        self.assertEqual(lines[2].split()[:3], ["node-b", "unknown", "-"])
        self.assertEqual(lines[3].split()[:3], ["node-c", "unknown", "-"])
