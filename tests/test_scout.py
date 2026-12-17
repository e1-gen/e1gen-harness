"""Tests for scout reconnaissance and citation verification."""

import tempfile
import unittest
from pathlib import Path
from agent_harness.scout.engine import extract_targeted_snippets, verify_citation
from agent_harness.scout.hint import format_scout_hint, should_suggest_scout


class TestScout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.test_file = Path(self.tmp.name) / "sample_log.txt"
        lines = [f"Line {i}: system operational status code 200" for i in range(1, 100)]
        lines.append("Line 100: CRITICAL ERROR database connection timeout on port 5432")
        lines.extend([f"Line {i}: normal background heartbeat" for i in range(101, 150)])
        self.test_file.write_text("\n".join(lines), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_verify_citation_found(self):
        quote = "CRITICAL ERROR database connection timeout on port 5432"
        verified, start, end = verify_citation(self.test_file, quote, line_hint=100)
        self.assertTrue(verified)
        self.assertLessEqual(start, 105)

    def test_verify_citation_not_found(self):
        quote = "NONEXISTENT TEXT THAT CANNOT BE FOUND"
        verified, start, end = verify_citation(self.test_file, quote)
        self.assertFalse(verified)

    def test_extract_snippets(self):
        matches = extract_targeted_snippets(self.test_file, "CRITICAL ERROR", context_lines=2)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].line_start, 98)
        self.assertEqual(matches[0].line_end, 102)
        self.assertIn("CRITICAL ERROR", matches[0].quote)

    def test_scout_hints(self):
        # A file under 40KB shouldn't trigger scout
        self.assertFalse(should_suggest_scout(self.test_file))
        msg = format_scout_hint("large.log", 100_000)
        self.assertIn("SCOUT ADVISORY", msg)


if __name__ == "__main__":
    unittest.main()
