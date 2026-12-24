"""Tests for canonical doc templates, the 4 KB budget check and public standards docs."""

import contextlib
import importlib.util
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
spec = importlib.util.spec_from_file_location("doc_budget", ROOT / "scripts/doc_budget.py")
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)

MARKER_PARTS = (
    "E1" + "GEN-",
    "PRA" + "VO-",
    "US" + "A-",
    "hh-" + "storage",
    "VP" + "S1",
    "we" + "tzoek",
    "recht" + "zoek",
    "pravo" + r"\.help",
    "e1gen" + r"\.tech",
    "I" + "gor",
)
FORBIDDEN = re.compile(
    "|".join([re.escape(p) for p in MARKER_PARTS[:4]]
             + [r"\b" + "ra" + "g" + r"\b"]
             + [re.escape(p) for p in MARKER_PARTS[4:]])
)


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = db.main(argv)
    return rc, out.getvalue(), err.getvalue()


class DocBudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_history_hint_maps_templates_and_skill(self):
        self.assertEqual(db.history_hint("templates/PRODUCT.md"), "templates/PRODUCT_history.md")
        self.assertEqual(db.history_hint("templates/verify/SKILL.md"),
                         "templates/verify/SKILL_history.md")

    def test_exact_limits_pass(self):
        path = self.write("templates/PRODUCT.md", "x" * (db.MAX_BYTES - db.MAX_LINES)
                          + "\n" * db.MAX_LINES)
        raw = path.read_bytes()
        self.assertEqual(len(raw), db.MAX_BYTES)
        self.assertEqual(len(raw.splitlines()), db.MAX_LINES)
        self.assertEqual(db.check_file(path, "templates/PRODUCT.md"), [])

    def test_oversize_bytes_fails_with_history_hint(self):
        path = self.write("templates/SECURITY.md", "x" * (db.MAX_BYTES + 1))
        errors = db.check_file(path, "templates/SECURITY.md")
        self.assertEqual(len(errors), 1)
        self.assertIn("templates/SECURITY_history.md", errors[0])

    def test_too_many_lines_fails_with_history_hint(self):
        path = self.write("templates/DESIGN.md", "x\n" * (db.MAX_LINES + 1))
        errors = db.check_file(path, "templates/DESIGN.md")
        self.assertEqual(len(errors), 1)
        self.assertIn("templates/DESIGN_history.md", errors[0])

    def test_both_limits_can_fail_together(self):
        path = self.write("templates/PRODUCT.md", "x" * (db.MAX_BYTES + 1)
                          + "\n" * (db.MAX_LINES + 1))
        errors = db.check_file(path, "templates/PRODUCT.md")
        self.assertEqual(len(errors), 2)

    def test_missing_file_is_an_error(self):
        errors = db.check_file(self.root / "templates/NOPE.md", "templates/NOPE.md")
        self.assertEqual(errors, ["templates/NOPE.md: file not found"])

    def test_check_targets_accepts_absolute_and_relative(self):
        self.write("templates/PRODUCT.md", "ok\n")
        absolute = self.write("abs/README.md", "ok\n")
        self.assertEqual(db.check_targets(self.root, ("templates/PRODUCT.md", str(absolute))), [])
        self.write("templates/SECURITY.md", "x" * (db.MAX_BYTES + 1))
        errors = db.check_targets(self.root, ("templates/SECURITY.md",))
        self.assertEqual(len(errors), 1)

    def test_main_ok_and_fail_cli(self):
        for rel in db.CANONICAL_TARGETS:
            self.write(rel, "ok\n")
        rc, out, err = run_main(["--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("doc_budget: OK (4", out)
        self.assertEqual(err, "")
        self.write("templates/PRODUCT.md", "x" * (db.MAX_BYTES + 1))
        rc, out, err = run_main(["--root", str(self.root), "templates/PRODUCT.md"])
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("templates/PRODUCT_history.md", err)

    def test_default_root_is_cwd_and_defaults_to_canonical_targets(self):
        for rel in db.CANONICAL_TARGETS:
            self.write(rel, "ok\n")
        old = os.getcwd()
        try:
            os.chdir(self.root)
            rc, out, _ = run_main([])
        finally:
            os.chdir(old)
        self.assertEqual(rc, 0)
        self.assertIn("doc_budget: OK (4", out)

    def test_repo_templates_pass_budget(self):
        self.assertEqual(db.check_targets(ROOT), [])
        for rel in db.CANONICAL_TARGETS:
            path = ROOT / rel
            self.assertLessEqual(path.stat().st_size, db.MAX_BYTES, rel)
            self.assertLessEqual(len(path.read_text(encoding="utf-8").splitlines()),
                                 db.MAX_LINES, rel)


class TemplateAndDocsStandardTest(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_templates_are_state_canon_with_placeholders(self):
        product = self.read("templates/PRODUCT.md")
        design = self.read("templates/DESIGN.md")
        security = self.read("templates/SECURITY.md")
        verify = self.read("templates/verify/SKILL.md")
        for text in (product, design, security):
            self.assertIn("not a diary", text)
            self.assertIn("_history.md", text)
        self.assertIn("<product name>", product)
        self.assertIn("approved_budget_usd", product)
        self.assertIn("390px", design)
        self.assertIn("1440px", design)
        self.assertIn("approved_budget_usd", security)
        self.assertIn("false pause", security)
        self.assertIn("name: verify", verify)
        self.assertIn("agent-harness quality", verify)
        self.assertIn("0 survived", verify)
        self.assertIn("agent-harness guard .", verify)

    def test_readme_and_context_budget_document_standards(self):
        for rel in ("README.md", "README.ru.md", "docs/CONTEXT_BUDGET.md"):
            text = self.read(rel)
            for needle in ("PRODUCT.md", "DESIGN.md", "SECURITY.md", "verify",
                           "approved_budget_usd", "4096", "history"):
                self.assertIn(needle, text, f"{rel} missing {needle}")
        english_docs = self.read("README.md") + self.read("docs/CONTEXT_BUDGET.md")
        self.assertIn("Front-Loaded Intake", english_docs)
        self.assertIn("false pause", english_docs.lower())
        self.assertIn("lazy", english_docs.lower())
        ru = self.read("README.ru.md")
        self.assertIn("Front-Loaded Intake", ru)
        self.assertIn("ложн", ru.lower())
        self.assertIn("ленив", ru.lower())

    def test_public_files_have_no_internal_markers(self):
        files = [
            "templates/PRODUCT.md",
            "templates/DESIGN.md",
            "templates/SECURITY.md",
            "templates/verify/SKILL.md",
            "README.md",
            "README.ru.md",
            "docs/CONTEXT_BUDGET.md",
            "docs/ARCHITECTURE.md",
            "docs/ARCHITECTURE.ru.md",
            "scripts/doc_budget.py",
            "bb/master_instructions.md",
            "config/claude/CLAUDE.md",
            "memory-template/CLAUDE.md",
        ]
        for rel in files:
            match = FORBIDDEN.search(self.read(rel))
            self.assertIsNone(match, f"{rel}: forbidden marker {match.group(0) if match else ''}")


if __name__ == "__main__":
    unittest.main()
