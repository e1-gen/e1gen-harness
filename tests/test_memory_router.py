"""Tests for memory router and link parsing."""

import tempfile
import unittest
from pathlib import Path
from agent_harness.memory.router import MemoryRouter


class TestMemoryRouter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem_dir = Path(self.tmp.name)
        (self.mem_dir / "feedback_rule.md").write_text("# Feedback Rule\n\nRule details.", encoding="utf-8")
        (self.mem_dir / "project_alpha.md").write_text("# Project Alpha\n\nStatus details.", encoding="utf-8")
        (self.mem_dir / "MEMORY.md").write_text(
            "# Router\n\n"
            "- [feedback_rule](feedback_rule.md)\n"
            "- [project_alpha](project_alpha.md)\n"
            "- [broken_rule](missing_file.md)\n",
            encoding="utf-8",
        )
        self.router = MemoryRouter(self.mem_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_links(self):
        links = self.router.parse_links()
        self.assertEqual(len(links), 3)
        self.assertTrue(links[0].exists)
        self.assertTrue(links[1].exists)
        self.assertFalse(links[2].exists)

    def test_broken_links(self):
        broken = self.router.find_broken_links()
        self.assertEqual(broken, ["missing_file.md"])

    def test_search_memory(self):
        hits = self.router.search_memory("details")
        self.assertGreaterEqual(len(hits), 2)
        paths = [h[0] for h in hits]
        self.assertIn("feedback_rule.md", paths)
        self.assertIn("project_alpha.md", paths)


if __name__ == "__main__":
    unittest.main()
