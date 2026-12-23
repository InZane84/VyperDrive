"""Failure cases at the helper's commit boundary."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from vyperdrive import save_io

class AtomicHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "save"
        self.path.write_bytes(b"old")

    def test_replace_error(self):
        with patch.object(save_io.os, "replace", side_effect=OSError("rename failed")):
            with self.assertRaises(OSError):
                save_io.atomic_write_bytes(self.path, b"new")
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_fsync_error(self):
        with patch.object(save_io.os, "fsync", side_effect=OSError("sync failed")):
            with self.assertRaises(OSError):
                save_io.atomic_write_bytes(self.path, b"new")
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_abrupt_exit_before_commit(self):
        command = """
import os, sys
from pathlib import Path
from vyperdrive import save_io
save_io.os.replace = lambda *args: os._exit(42)
save_io.atomic_write_bytes(Path(sys.argv[1]), b"new")
"""
        proc = subprocess.run([sys.executable, "-c", command, str(self.path)])
        self.assertEqual(proc.returncode, 42)
        self.assertEqual(self.path.read_bytes(), b"old")
        leftovers = list(self.path.parent.glob(".save.*.tmp"))
        self.assertEqual(len(leftovers), 1)
        self.assertEqual(leftovers[0].read_bytes(), b"new")
        # Crash remnants are not recognized as save files by VyperDrive.

    def test_link_and_mode(self):
        link = self.path.with_name("linked")
        link.symlink_to(self.path)
        self.path.chmod(0o640)
        save_io.atomic_write_bytes(link, b"new")
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.path.read_bytes(), b"new")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)

if __name__ == "__main__":
    unittest.main(verbosity=2)
