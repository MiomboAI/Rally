from pathlib import Path
import tempfile
import unittest

from tools.dispatcher import checkpoint as cp


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "source"
        self.source.mkdir()
        cp.git(self.source, "init", "-q")
        self.task = "d" * 32
        self.paths = ["out/progress"]
        (self.source / "out").mkdir()
        (self.source / "out/progress").write_text("half")
        (self.source / "excluded").write_text("private")
        cp.git(self.source, "add", "excluded")

    def capture(self):
        return cp.snapshot(self.source, self.source, self.task, self.paths)

    def test_two_hop_transfer_and_unmodified_index(self):
        index = cp.git(self.source, "ls-files", "--stage")
        oid = self.capture()
        self.assertEqual(cp.snapshot(self.source, self.source, self.task, self.paths, oid), oid)
        self.assertEqual(index, cp.git(self.source, "ls-files", "--stage"))
        bundle = cp.export(self.source, self.task, oid)
        desk = self.root / "desk"
        cp.receive(desk, self.task, oid, self.paths, bundle)
        self.assertEqual(cp.git(desk, "ls-tree", "--name-only", "-r", oid), b"out/progress\n")
        target = self.root / "restored"
        args = (self.root / "vault", target, self.task, oid, self.paths, cp.export(desk, self.task, oid))
        cp.restore(*args)
        self.assertEqual((target / "out/progress").read_text(), "half")
        self.assertFalse((target / "excluded").exists())
        with self.assertRaises(FileExistsError):
            cp.restore(*args)

    def test_successor_can_checkpoint_without_a_source_ref(self):
        oid = self.capture()
        successor = self.root / "successor"
        successor.mkdir()
        cp.git(successor, "init", "-q")
        (self.source / "out/progress").write_text("complete")
        next_oid = cp.snapshot(successor, self.source, self.task, self.paths, oid)
        self.assertNotEqual(next_oid, oid)

    def test_wrong_identity_or_file_set(self):
        oid = self.capture()
        bundle = cp.export(self.source, self.task, oid)
        for expected, paths in [("a" * 40, self.paths), (oid, ["excluded"])]:
            with self.assertRaises(ValueError):
                cp.receive(self.root / "desk", self.task, expected, paths, bundle)

    def test_refuse_traversal_links_and_unbounded_selection(self):
        for paths in ([], ["."], ["../a"], ["a/../b"], [".git/config"], ["/absolute"]):
            with self.assertRaises(ValueError):
                cp.validate(paths)
        (self.source / "link").symlink_to("out")
        with self.assertRaises(OSError):
            cp.snapshot(self.source, self.source, self.task, ["link/progress"])
