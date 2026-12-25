"""Tests for MemorySyncer."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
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

    def _init_repo(self, tmp: str) -> MemorySyncer:
        subprocess.run(["git", "init", "-b", "main", tmp], capture_output=True, check=True)
        subprocess.run(["git", "-C", tmp, "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", tmp, "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", tmp, "remote", "add", "origin", tmp + "/remote.git"],
                       check=True)
        return MemorySyncer(tmp)

    def test_pull_failure_aborts_rebase_and_skips_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            syncer = self._init_repo(tmp)
            (Path(tmp) / ".git" / "rebase-merge").mkdir()
            (Path(tmp) / "dirty.md").write_text("dirty\n", encoding="utf-8")
            calls = []
            real_run = syncer._run_git

            def fake_run(*args):
                calls.append(args)
                if args[:1] == ("pull",):
                    return subprocess.CompletedProcess(["git"], 1, "", "CONFLICT: fake")
                if args[:2] == ("rebase", "--abort"):
                    return subprocess.CompletedProcess(["git"], 0, "", "")
                return real_run(*args)

            with patch.object(syncer, "_run_git", side_effect=fake_run):
                res = syncer.sync("chore: should not commit")
            self.assertFalse(res.success)
            self.assertFalse(res.pulled)
            self.assertFalse(res.committed)
            self.assertFalse(res.pushed)
            self.assertIn("Pull failed:", res.message)
            self.assertIn("CONFLICT: fake", res.message)
            self.assertIn(("pull", "--rebase", "--autostash"), calls)
            self.assertIn(("rebase", "--abort"), calls)
            self.assertNotIn(("add", "-A"), calls)
            self.assertFalse(any(call[:1] == ("commit",) for call in calls))
            self.assertEqual(syncer._run_git("log", "--oneline").stdout.strip(), "")
            self.assertIn("dirty.md", syncer._run_git("status", "--porcelain").stdout)

    def test_pull_failure_without_rebase_does_not_abort_or_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            syncer = self._init_repo(tmp)
            (Path(tmp) / "dirty.md").write_text("dirty\n", encoding="utf-8")
            calls = []
            real_run = syncer._run_git

            def fake_run(*args):
                calls.append(args)
                if args[:1] == ("pull",):
                    return subprocess.CompletedProcess(["git"], 1, "", "network down")
                return real_run(*args)

            with patch.object(syncer, "_run_git", side_effect=fake_run):
                res = syncer.sync("chore: should not commit")
            self.assertFalse(res.success)
            self.assertIn("network down", res.message)
            self.assertNotIn(("rebase", "--abort"), calls)
            self.assertNotIn(("add", "-A"), calls)
            self.assertFalse(any(call[:1] == ("commit",) for call in calls))


if __name__ == "__main__":
    unittest.main()
