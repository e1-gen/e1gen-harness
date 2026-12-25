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

    def test_verify_citation_exact_span_for_keyword_starts(self):
        path = Path(self.tmp.name) / "code.py"
        lines = [
            "def outer():",
            "    prefix = 'return'  # mentions return",
            "    value = 1",
            "    # filler one",
            "    # filler two",
            "    if value:",
            "        return value + 1",
            "def unrelated():",
            "    return 0",
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        cases = [
            ("def outer():", 1, 1),
            ("value = 1 # filler one # filler two if value: return value + 1", 3, 7),
            ("if value: return value + 1", 6, 7),
            ("return value + 1", 7, 7),
            ("def unrelated(): return 0", 8, 9),
        ]
        for quote, expected_start, expected_end in cases:
            with self.subTest(quote=quote[:20]):
                verified, start, end = verify_citation(path, quote)
                self.assertTrue(verified)
                self.assertEqual((start, end), (expected_start, expected_end))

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
