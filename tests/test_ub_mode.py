"""Tests for UB-Mode quality gate implementation."""

import tempfile
import unittest
from pathlib import Path
from agent_harness.quality.ub_mode import (
    UBModeQualityGate,
    _check_single_file_complexity,
    _scan_py_files,
)


class TestUBMode(unittest.TestCase):
    def test_scan_py_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "mod.py").write_text("x = 1\n", encoding="utf-8")
            (p / "ignored.txt").write_text("text\n", encoding="utf-8")
            sub = p / "subdir"
            sub.mkdir()
            (sub / "sub.py").write_text("y = 2\n", encoding="utf-8")

            files = _scan_py_files(p)
            self.assertEqual(len(files), 2)

    def test_complexity_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "long_func.py"
            lines = ["def huge_function():\n"] + [f"    x_{i} = {i}\n" for i in range(120)]
            p.write_text("".join(lines), encoding="utf-8")

            # Also check second function exceeding length before end
            lines2 = (
                ["def first_func():\n"]
                + [f"    a_{i} = {i}\n" for i in range(60)]
                + ["def second_func():\n"]
                + [f"    b_{i} = {i}\n" for i in range(60)]
            )
            p2 = Path(tmp) / "two_funcs.py"
            p2.write_text("".join(lines2), encoding="utf-8")

            gate = UBModeQualityGate(tmp)
            ok, issues = gate.check_file_complexity(max_lines_per_func=50)
            self.assertFalse(ok)
            self.assertGreaterEqual(len(issues), 2)

            # Test non-existent file handling
            from agent_harness.quality.ub_mode import _check_single_file_complexity
            self.assertEqual(_check_single_file_complexity(Path(tmp) / "missing.py", 50), [])

    def test_ast_cyclomatic_complexity_detects_branching(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "branches.py"
            body = ["def branching(x):", "    total = 0"]
            for i in range(10):
                body.append(f"    if x == {i}:")
                body.append("        total += 1")
            body.append("    return total")
            p.write_text("\n".join(body) + "\n", encoding="utf-8")
            issues = _check_single_file_complexity(p, max_lines_per_func=100, max_cc=5)
            self.assertTrue(any("has CC 11" in issue for issue in issues), issues)
            self.assertFalse(any("lines (exceeds" in issue for issue in issues))

            ok, issues2 = UBModeQualityGate(tmp).check_file_complexity(
                max_lines_per_func=100, max_cc=5)
            self.assertFalse(ok)
            self.assertTrue(any("has CC 11" in issue for issue in issues2))

    def test_ast_counts_other_complexity_forms(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mixed.py"
            code = (
                "async def mixed(items):\n"
                "    out = []\n"
                "    for item in items:\n"
                "        if item and item > 0 or len(item) > 1:\n"
                "            out.append(item)\n"
                "    values = [x for x in items if x]\n"
                "    return out if out else values\n"
            )
            p.write_text(code, encoding="utf-8")
            issues = _check_single_file_complexity(p, max_lines_per_func=100, max_cc=5)
            self.assertTrue(any("has CC 8" in issue for issue in issues), issues)
            self.assertEqual(_check_single_file_complexity(p, 100, max_cc=8), [])

    def test_syntax_error_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "broken.py"
            p.write_text("def broken(:\n", encoding="utf-8")
            issues = _check_single_file_complexity(p, 100)
            self.assertTrue(any("syntax error" in issue for issue in issues))

    def test_evaluate_clean_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = UBModeQualityGate(tmp)
            res = gate.evaluate(run_unit_tests=False)
            self.assertTrue(res.passed)
            self.assertTrue(res.zero_secrets)
            self.assertTrue(res.clean_complexity)


if __name__ == "__main__":
    unittest.main()
