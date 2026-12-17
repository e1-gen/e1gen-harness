"""Tests for MemorySyncer."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from agent_harness.memory.sync import MemorySyncer


class TestMemorySyncer(unittest.TestCase):
    def test_sync_non_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            syncer = MemorySyncer(tmp)
            self.assertFalse(syncer.is_git_repo())
            res = syncer.sync()
            self.assertFalse(res.success)
            self.assertIn("Not a git repository", res.message)

    def test_sync_local_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-b", "main", tmp], capture_output=True, check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.name", "Test User"], check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.email", "test@example.com"], check=True)

            syncer = MemorySyncer(tmp)
            self.assertTrue(syncer.is_git_repo())

            # Create an untracked file to trigger commit
            (Path(tmp) / "note.md").write_text("# Note\n", encoding="utf-8")
            res = syncer.sync("feat: add note")
            self.assertTrue(res.success)
            self.assertTrue(res.committed)


if __name__ == "__main__":
    unittest.main()
