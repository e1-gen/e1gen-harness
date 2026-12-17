"""Tests for configuration merge and render scripts."""

import json
import tempfile
import unittest
from pathlib import Path
from scripts.merge_config import apply_merge, main as merge_main, merge_claude, merge_opencode
from scripts.render import main as render_main


class TestScripts(unittest.TestCase):
    def test_merge_opencode(self):
        config = {"instructions": ["/init/path.md"]}
        merged = merge_opencode(config, "/home/user", "/home/user/memory")
        self.assertIn("/home/user/CLAUDE.md", merged["instructions"])
        self.assertIn("/home/user/memory/MEMORY.md", merged["instructions"])

    def test_merge_claude_settings(self):
        config = {}
        merged = merge_claude(config, "/home/user/memory")
        self.assertEqual(merged["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "200k")
        hooks = merged["hooks"]["UserPromptSubmit"]
        self.assertEqual(len(hooks), 1)
        self.assertIn("context-guard.py", hooks[0]["hooks"][0]["command"])

    def test_apply_merge(self):
        res1 = apply_merge("opencode", {}, "/home/user", "/home/user/mem")
        self.assertIn("instructions", res1)
        res2 = apply_merge("claude-settings", {}, "/home/user", "/home/user/mem")
        self.assertIn("hooks", res2)

    def test_merge_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cfg.json"
            cfg_path.write_text("{}", encoding="utf-8")
            import sys
            old_argv = sys.argv
            try:
                sys.argv = ["merge_config.py", "opencode", str(cfg_path), "--home", "/home/u", "--memory-dir", "/home/u/m"]
                ret = merge_main()
                self.assertEqual(ret, 0)
            finally:
                sys.argv = old_argv

    def test_render_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.txt"
            dst = Path(tmp) / "dst.txt"
            src.write_text("Home: @HOME@, Mem: @MEMORY_DIR@", encoding="utf-8")
            import sys
            old_argv = sys.argv
            try:
                sys.argv = ["render.py", str(src), str(dst), "/test/home", "/test/mem"]
                render_main()
                rendered = dst.read_text(encoding="utf-8")
                self.assertIn("/test/home", rendered)
                self.assertIn("/test/mem", rendered)
            finally:
                sys.argv = old_argv


if __name__ == "__main__":
    unittest.main()
