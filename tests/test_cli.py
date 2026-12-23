"""Comprehensive tests for CLI subcommands."""

import json
import tempfile
import unittest
from pathlib import Path
from agent_harness.cli import main


class TestCLI(unittest.TestCase):
    def test_cli_help(self):
        self.assertEqual(main([]), 0)
        with self.assertRaises(SystemExit) as ctx:
            main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_cli_init_and_doctor(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem_path = str(Path(tmp) / "mem")
            self.assertEqual(main(["init", "--path", mem_path]), 0)
            self.assertEqual(main(["doctor", "--memory-dir", mem_path]), 0)

    def test_cli_budget(self):
        # Default 1M frontier profile (250k checkpoint, 800k rotation)
        self.assertEqual(main(["budget", "150000"]), 0)
        self.assertEqual(main(["budget", "300000"]), 1)
        self.assertEqual(main(["budget", "850000"]), 2)
        # Compact 200k profile
        self.assertEqual(main(["budget", "130000", "--profile", "200k_compact"]), 1)
        self.assertEqual(main(["budget", "190000", "--profile", "200k_compact"]), 2)
        # Workhorse 1M profile (200k soft compaction, 450k rotation)
        self.assertEqual(main(["budget", "220000", "--profile", "1m_workhorse"]), 1)
        self.assertEqual(main(["budget", "460000", "--profile", "1m_workhorse"]), 2)

    def test_cli_guard_clean_and_dirty(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean_file = Path(tmp) / "clean.py"
            clean_file.write_text("x = 42\n", encoding="utf-8")
            self.assertEqual(main(["guard", str(clean_file)]), 0)
            self.assertEqual(main(["guard", str(tmp)]), 0)

            # Test secret detection in file and directory
            dirty_file = Path(tmp) / "dirty.py"
            dirty_file.write_text("TOKEN = 'sk-proj-' + 'A1b2C3d4E5f6G7h8I9j0K1l2'\n", encoding="utf-8")
            # When dynamically evaluated or containing secret
            sec_token = "sk-proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
            dirty_file.write_text(f"KEY = '{sec_token}'\n", encoding="utf-8")
            self.assertEqual(main(["guard", str(dirty_file)]), 2)
            self.assertEqual(main(["guard", str(tmp)]), 2)

    def test_cli_rotate(self):
        self.assertEqual(main(["rotate", "scout"]), 0)
        self.assertEqual(main(["rotate", "architecture"]), 0)

    def test_cli_scout_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "log.txt"
            f.write_text("Line 1\nLine 2: Target query match\nLine 3\n", encoding="utf-8")

            # Missing file
            self.assertEqual(main(["scout", str(Path(tmp) / "none.txt")]), 1)
            # Query match
            self.assertEqual(main(["scout", str(f), "--query", "Target"]), 0)
            # Verify quote match
            self.assertEqual(main(["scout", str(f), "--verify-quote", "Target query match", "--line", "2"]), 0)
            # Verify quote missing
            self.assertEqual(main(["scout", str(f), "--verify-quote", "Nonexistent quote"]), 1)
            # No args
            self.assertEqual(main(["scout", str(f)]), 1)

    def test_cli_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Non-git directory fails gracefully
            self.assertEqual(main(["sync", "--memory-dir", str(tmp)]), 1)

    def test_cli_quality(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(main(["quality", "--root", str(tmp), "--no-tests"]), 0)


if __name__ == "__main__":
    unittest.main()
