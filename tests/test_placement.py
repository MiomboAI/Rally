"""Placement policy, sandbox and launcher. Synthetic homes only; no workloads.

Real Landlock enforcement runs only in child processes, so the test runner is
never confined; those tests skip when the kernel lacks Landlock ABI 3. Every
test patches ``rally_sandbox.confine`` in this process to fail loudly, so a
regression cannot restrict the runner itself.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import rally_policy as policy  # noqa: E402
import rally_sandbox as sandbox  # noqa: E402
LANDLOCK = sandbox.landlock_abi() >= sandbox.MIN_ABI
REAL_CONFINE = sandbox.confine


class Home(unittest.TestCase):
    """A synthetic machine home with two projects and private scratch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name, "home")
        for path in ("projects/alpha", "projects/beta", "capabilities", ".config/git", ".pi", ".cache", ".npm",
                     ".gradle/caches", ".local/state", ".local/bin", ".local/lib", ".npm-global/bin", ".ssh", ".fleet"):
            (self.home / path).mkdir(parents=True)
        # Keep the synthetic machine's temp root in the runner's writable scratch.
        temp_parent = Path(self.tmp.name).resolve()
        if not any(temp_parent.is_relative_to(Path(root).resolve()) for root in policy.TEMP_ROOTS):
            self.enterContext(patch.object(policy, "TEMP_ROOTS", (*policy.TEMP_ROOTS, str(temp_parent))))
        self.scratch = Path(tempfile.mkdtemp(prefix="rally-test-", dir=temp_parent))
        self.addCleanup(shutil.rmtree, self.scratch, True)
        guard = patch.object(sandbox, "confine", side_effect=AssertionError("confine() ran in the test process"))
        guard.start()
        self.addCleanup(guard.stop)

    def placement(self, project="alpha", environ=None, harnesses=()):
        return policy.write_set(self.home, project, self.scratch, harnesses, environ=environ or {}, uid=999999)

    def granted(self, placement):
        return {g.path for g in placement.grants}


class PolicyTests(Home):
    def test_write_set_is_workshop_scratch_declared_tool_state_and_runtime_only(self):
        (self.home / "shared-store/Projects/alpha").mkdir(parents=True)
        (self.home / "shared-store/Projects/beta").mkdir(parents=True)
        (self.home / "stray-dir").mkdir()
        (self.home / ".undeclared-tool").mkdir()
        os.symlink(self.home / "projects/beta", self.home / ".alias-to-beta")
        granted = self.granted(self.placement())
        self.assertIn(str((self.home / "projects/alpha").resolve()), granted)
        self.assertIn(str(self.scratch.resolve()), granted)
        self.assertNotIn(str(self.home / "shared-store/Projects/alpha"), granted)
        self.assertIn(str(self.home / ".cache/rally-sandbox/alpha"), granted)
        self.assertNotIn(str(self.home / ".cache/rally-sandbox"), granted)
        self.assertNotIn(str(self.home / ".cache/rally-sandbox/beta"), granted)   # one tool home per project
        # Unconfined caches, credentials, PATH and install trees, configuration and fleet control state stay read-only.
        for refused in ("", "projects", "projects/beta", "shared-store", "shared-store/Projects/beta", "stray-dir",
                        "capabilities", ".alias-to-beta", ".undeclared-tool", ".ssh", ".fleet", ".local", ".local/bin",
                        ".local/lib", ".local/state", ".npm-global", ".config", ".config/git", ".pi", ".cache",
                        ".npm", ".gradle", ".gradle/caches"):
            self.assertNotIn(str(self.home / refused) if refused else str(self.home), granted, refused)
        self.assertIn("/dev/null", granted)

    def test_caches_and_build_state_move_to_the_confined_tool_home(self):
        (self.home / ".cache/ms-playwright").mkdir()
        placement = self.placement(environ={"XDG_CACHE_HOME": str(self.home / ".cache"), "MAVEN_OPTS": "-Xmx2g"})
        tool_home = self.home / ".cache/rally-sandbox/alpha"
        self.assertEqual(placement.tool_home, str(tool_home))
        env = placement.env
        for name, sub in (("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state"), ("npm_config_cache", "npm"),
                          ("GRADLE_USER_HOME", "gradle")):
            self.assertEqual(env[name], str(tool_home / sub), name)
            self.assertIn(env[name], placement.ensure)
        self.assertEqual(env["MAVEN_OPTS"], f"-Xmx2g -Dmaven.repo.local={tool_home / 'maven'}")
        self.assertEqual(env["PLAYWRIGHT_BROWSERS_PATH"], str(self.home / ".cache/ms-playwright"))
        tool_home.parent.mkdir()
        os.symlink(self.tmp.name, tool_home)
        with self.assertRaisesRegex(ValueError, "real directory"):
            self.placement()

    def test_harness_state_goes_only_to_launches_that_name_the_harness(self):
        self.assertNotIn(str(self.home / ".pi"), self.granted(self.placement()))
        self.assertIn(str(self.home / ".pi"), self.granted(self.placement(harnesses=("pi",))))
        self.assertNotIn(str(self.home / ".pi"), self.granted(self.placement(harnesses=("codex",))))
        with self.assertRaisesRegex(ValueError, "no declared state"):
            self.placement(harnesses=("unknown-cli",))

    def test_claude_scratch_state_granted_only_to_claude_launches(self):
        (self.home / ".cache/tmp-agent").mkdir(parents=True)
        self.assertIn(str(self.home / ".cache/tmp-agent"),
                      self.granted(self.placement(harnesses=("claude-code",))))
        self.assertNotIn(str(self.home / ".cache/tmp-agent"),
                         self.granted(self.placement(harnesses=("codex",))))
        self.assertNotIn(str(self.home / ".cache"), self.granted(self.placement(harnesses=("claude-code",))))

    def test_scratch_must_be_a_private_dedicated_directory(self):
        rules = self.home
        shop = self.home / "projects/alpha"
        for shared in ("/tmp", "/", "/etc", str(self.home), str(self.home.parent)):
            with self.assertRaisesRegex(ValueError, "dedicated"):
                policy.scratch(shared, rules, shop)
        (self.home / "stray-tmp").mkdir()
        with self.assertRaisesRegex(ValueError, "dedicated"):
            policy.scratch(self.home / "stray-tmp", rules, shop)
        (self.home / ".cache/fh").mkdir()
        with self.assertRaisesRegex(ValueError, "dedicated"):
            policy.scratch(self.home / ".cache/fh", rules, shop)
        os.symlink(self.scratch, Path(self.tmp.name, "link"))
        with self.assertRaisesRegex(ValueError, "non-symlink"):
            policy.scratch(Path(self.tmp.name, "link"), rules, shop)
        shared_tmp = Path(tempfile.mkdtemp(dir=self.scratch))
        self.addCleanup(shutil.rmtree, shared_tmp, True)
        shared_tmp.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "private"):
            policy.scratch(shared_tmp, rules, shop)
        (shop / ".tmp").mkdir()
        for good in (shop / ".tmp", self.scratch):
            self.assertEqual(policy.scratch(good, rules, shop), Path(good))

    def test_scratch_base_falls_back_when_tmpdir_is_not_dedicated(self):
        rules = self.home
        (self.home / "stray-tmp").mkdir()
        shop = self.home / "projects/alpha"
        self.assertEqual(policy.scratch_base(rules, shop, {"TMPDIR": str(self.home / "stray-tmp")}), Path("/tmp"))
        self.assertEqual(policy.scratch_base(rules, shop, {"TMPDIR": str(self.scratch)}), self.scratch)

    def test_caller_state_locations_never_escape_the_tool_home(self):
        env = self.placement(environ={"XDG_STATE_HOME": str(self.home), "XDG_CACHE_HOME": "/etc"}).env
        self.assertEqual((env["XDG_STATE_HOME"], env["XDG_CACHE_HOME"]),
                         (str(self.home / ".cache/rally-sandbox/alpha/state"), str(self.home / ".cache/rally-sandbox/alpha/cache")))
        self.assertTrue(all(Path(d).is_relative_to(self.home / ".cache/rally-sandbox/alpha") for d in self.placement().ensure))


class SandboxUnitTests(Home):
    def test_enter_fails_closed_when_the_home_root_still_accepts_files(self):
        placement = self.placement()
        with patch.object(sandbox, "landlock_abi", return_value=8), patch.object(sandbox, "confine", return_value=8):
            with self.assertRaisesRegex(sandbox.SandboxError, "still accepts"):
                sandbox.enter(placement, {}, self.home)
        self.assertEqual([p.name for p in self.home.iterdir() if p.name.startswith(".rally-sandbox-probe")], [])

    def test_enter_confines_before_it_provisions_anything(self):
        order = []
        with patch.object(sandbox, "landlock_abi", return_value=8), \
                patch.object(sandbox, "make_tool_home", side_effect=lambda placement: order.append("tool home")), \
                patch.object(sandbox, "confine", side_effect=lambda paths: order.append("confine") or 8), \
                patch.object(sandbox, "prepare", side_effect=lambda placement: order.append("prepare")), \
                patch.object(sandbox, "assert_home_refuses", side_effect=lambda home: order.append("probe")):
            env = sandbox.enter(self.placement(), {"KEEP": "1"}, self.home)
        self.assertEqual(order, ["tool home", "confine", "prepare", "probe"])
        self.assertEqual((env["KEEP"], env["RALLY_PROJECT"], env["RALLY_SANDBOX"]), ("1", "alpha", "landlock-abi8"))

    def test_tool_home_is_created_private_and_must_stay_a_real_directory(self):
        placement = self.placement()
        sandbox.make_tool_home(placement)
        self.assertEqual(stat.S_IMODE(os.stat(placement.tool_home).st_mode), 0o700)
        sandbox.make_tool_home(placement)   # reused across launches of the project
        os.rmdir(placement.tool_home)
        os.symlink(self.tmp.name, placement.tool_home)
        with self.assertRaisesRegex(sandbox.SandboxError, "real directory"):
            sandbox.make_tool_home(placement)

    def test_preflight_refuses_without_landlock_or_with_rewritable_enforcement_code(self):
        with patch.object(sandbox, "landlock_abi", return_value=0):
            with self.assertRaisesRegex(sandbox.SandboxError, "unavailable"):
                sandbox.preflight(self.home)
        (self.home / ".cache/rally-sandbox/alpha").mkdir(parents=True)
        placement = self.placement()
        with patch.object(sandbox, "landlock_abi", return_value=8):
            self.assertEqual(sandbox.preflight(self.home, placement), 8)
            for inside in (self.home / "projects/beta/Rally/tools", self.home / ".cache/rally-sandbox/alpha/tools",
                           self.scratch / "tools"):
                with patch.object(sandbox, "TOOLS", str(inside)):
                    with self.assertRaisesRegex(sandbox.SandboxError, "rewrite"):
                        sandbox.preflight(self.home, placement)

    def test_confine_refuses_without_landlock(self):
        with patch.object(sandbox, "landlock_abi", return_value=0):
            with self.assertRaisesRegex(sandbox.SandboxError, "unavailable"):
                REAL_CONFINE([str(self.home)])

    def test_cli_never_executes_when_placement_or_confinement_fails(self):
        with patch.object(sandbox.os, "execvpe") as execute, contextlib.redirect_stderr(io.StringIO()):
            missing = sandbox.main(["--project", "gamma", "--tmpdir", str(self.scratch), "--home", str(self.home), "--", "true"])
            with patch.object(sandbox, "landlock_abi", return_value=0):
                old = sandbox.main(["--project", "alpha", "--tmpdir", str(self.scratch), "--home", str(self.home), "--", "true"])
        self.assertEqual((missing, old), (sandbox.EXIT_REFUSED, sandbox.EXIT_REFUSED))
        execute.assert_not_called()

    def test_explain_prints_the_write_set_without_running(self):
        out = io.StringIO()
        with patch.object(sandbox.os, "execvpe") as execute, contextlib.redirect_stdout(out):
            self.assertEqual(sandbox.main(["--project", "alpha", "--tmpdir", str(self.scratch), "--harness", "codex",
                                           "--home", str(self.home), "--explain"]), 0)
        execute.assert_not_called()
        doc = json.loads(out.getvalue())
        self.assertEqual((doc["project"], doc["harnesses"]), ("alpha", ["codex"]))
        self.assertIn("landlock_abi", doc)

@unittest.skipUnless(LANDLOCK, "kernel lacks Landlock ABI >= 3")
class SandboxKernelTests(Home):
    """Each case confines a child interpreter; the test runner is never restricted."""

    def confined(self, grants, script):
        code = textwrap.dedent(f"""
            import json, os, sys
            sys.path.insert(0, {str(TOOLS)!r})
            import rally_sandbox
            rally_sandbox.confine({[str(g) for g in grants]!r})
            results = {{}}
            def attempt(label, fn):
                try:
                    fn(); results[label] = "ok"
                except OSError as exc:
                    results[label] = exc.__class__.__name__ + ":" + str(exc.errno)
        """) + textwrap.dedent(script) + "\nprint(json.dumps(results))\n"
        proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_home_root_refuses_and_workshop_accepts_even_for_the_owner(self):
        shop, home, cache = self.home / "projects/alpha", self.home, self.home / ".cache"
        results = self.confined([shop, self.scratch, cache], f"""
            attempt("home mkdir", lambda: os.mkdir({str(home / 'evil-clone')!r}))
            attempt("home create", lambda: open({str(home / 'REPORT.md')!r}, "w").close())
            attempt("other project", lambda: open({str(home / 'projects/beta/x')!r}, "w").close())
            attempt("workshop create", lambda: open({str(shop / 'ok.md')!r}, "w").close())
            attempt("cross-root rename", lambda: (open({str(cache / 't')!r}, "w").close(),
                                                 os.rename({str(cache / 't')!r}, {str(shop / 't')!r})))
            attempt("rename out", lambda: os.rename({str(shop / 'ok.md')!r}, {str(home / 'ok.md')!r}))
        """)
        self.assertEqual(results["home mkdir"], "PermissionError:13")
        self.assertEqual(results["home create"], "PermissionError:13")
        self.assertEqual(results["other project"], "PermissionError:13")
        self.assertEqual(results["workshop create"], "ok")
        self.assertEqual(results["cross-root rename"], "ok")
        self.assertEqual(results["rename out"], "PermissionError:13")
        self.assertFalse((home / "evil-clone").exists() or (home / "REPORT.md").exists())

    def test_file_grant_allows_rewriting_only_that_file(self):
        notes = self.home / "notes.md"
        notes.write_text("x")
        results = self.confined([notes], f"""
            attempt("rewrite", lambda: open({str(notes)!r}, "w").write("y"))
            attempt("sibling", lambda: open({str(self.home / 'sibling.md')!r}, "w").close())
        """)
        self.assertEqual((results["rewrite"], results["sibling"]), ("ok", "PermissionError:13"))

    def test_restriction_is_inherited_and_irrevocable(self):
        results = self.confined([self.scratch], f"""
            import subprocess
            rc = subprocess.run(["sh", "-c", "touch {self.home}/child-escape"], capture_output=True).returncode
            results["child"] = "denied" if rc else "ok"
            def again():
                rally_sandbox.confine([{str(self.home)!r}])
                open({str(self.home / 'widened')!r}, "w").close()
            attempt("widen", again)
        """)
        self.assertEqual(results["child"], "denied")
        self.assertEqual(results["widen"], "PermissionError:13")

    def test_no_device_node_can_be_made_inside_a_grant(self):
        results = self.confined([self.scratch], f"""
            import stat
            attempt("char", lambda: os.mknod({str(self.scratch / 'null-alias')!r}, stat.S_IFCHR | 0o600, os.makedev(1, 3)))
            attempt("block", lambda: os.mknod({str(self.scratch / 'disk-alias')!r}, stat.S_IFBLK | 0o600, os.makedev(7, 7)))
            attempt("fifo", lambda: os.mkfifo({str(self.scratch / 'pipe')!r}))
        """)
        self.assertTrue(results["char"].startswith("PermissionError"), results)
        self.assertTrue(results["block"].startswith("PermissionError"), results)
        self.assertEqual(results["fifo"], "ok")

    def test_confinement_drops_the_capabilities_that_bypass_path_rules(self):
        results = self.confined([self.scratch], """
            fields = dict(line.split(":\\t", 1) for line in open("/proc/self/status").read().splitlines() if ":\\t" in line)
            for name in ("CapEff", "CapPrm", "CapInh", "CapBnd"):
                results[name] = int(fields[name], 16)
            results["no_new_privs"] = fields["NoNewPrivs"].strip()
        """)
        mask = sum(1 << bit for bit in sandbox.DROPPED_CAPABILITIES.values())
        for name in ("CapEff", "CapPrm", "CapInh"):
            self.assertEqual(results[name] & mask, 0, name)
        if os.geteuid() == 0:
            self.assertEqual(results["CapBnd"] & mask, 0)
        self.assertEqual(results["no_new_privs"], "1")
