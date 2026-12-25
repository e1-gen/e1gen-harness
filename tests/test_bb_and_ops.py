"""Tests for bb presets and memory ops scripts."""

import argparse
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bb"))
sys.path.insert(0, str(ROOT / "memory-template" / "ops"))

import sync_presets
import importlib.util

spec_ctx = importlib.util.spec_from_file_location("context_guard_ops", ROOT / "memory-template" / "ops" / "context-guard.py")
ctx_ops = importlib.util.module_from_spec(spec_ctx)
spec_ctx.loader.exec_module(ctx_ops)

spec_chk = importlib.util.spec_from_file_location("budget_chk_ops", ROOT / "memory-template" / "ops" / "context-budget-check.py")
chk_ops = importlib.util.module_from_spec(spec_chk)
spec_chk.loader.exec_module(chk_ops)


class TestBBPresetsAndOps(unittest.TestCase):
    # --- sync_presets tests ---
    def test_sync_presets_helpers(self):
        rule_val = sync_presets.effort("default", {"default": "high", "efforts": ["high"]})
        self.assertEqual(rule_val, "high")
        rule_highest = sync_presets.effort("highest", {"default": "low", "efforts": ["low", "max"]})
        self.assertEqual(rule_highest, "max")
        custom_rule = sync_presets.effort("custom", {"default": "low", "efforts": []})
        self.assertEqual(custom_rule, "custom")

        perm = sync_presets.permission_for({"permission": {"default": "read", "prov1": "write"}}, "prov1")
        self.assertEqual(perm, "write")
        perm_def = sync_presets.permission_for({"permission": {"default": "read"}}, "other")
        self.assertEqual(perm_def, "read")
        perm_fallback = sync_presets.permission_for({}, "other")
        self.assertEqual(perm_fallback, "full")

    def test_sync_presets_catalog_and_bb(self):
        with patch.object(sync_presets, "_exec_bb") as mock_exec:
            mock_exec.return_value = MagicMock(stdout=json.dumps({"presets": []}), stderr="")
            res = sync_presets.bb("tasks", "preset", "list")
            self.assertEqual(res, {"presets": []})

            mock_exec.return_value = MagicMock(stdout="not json", stderr="err")
            res_bad = sync_presets.bb("test")
            self.assertFalse(res_bad["ok"])

            res_nocheck = sync_presets.bb("test", check=False)
            self.assertFalse(res_nocheck["ok"])

        raw_data = [
            {
                "id": "model-1",
                "displayName": "Model 1",
                "supportedReasoningEfforts": ["low", {"reasoningEffort": "high"}],
                "defaultReasoningEffort": "low",
            }
        ]
        with patch.object(sync_presets, "bb", return_value=raw_data):
            cat = sync_presets.catalog("prov")
            self.assertIn("model-1", cat)
            self.assertEqual(cat["model-1"]["efforts"], ["low", "high"])

    def test_sync_presets_auto_and_pinned(self):
        config = {
            "permission": {"default": "read"},
            "pinned": [
                {"name": "P1", "provider": "prov1", "model": "m1", "reasoning": "default"},
                {"name": "P2", "provider": "prov1", "model": "m_missing"},
            ],
            "auto": [
                {"label": "Auto", "provider": "prov1", "match": "m1.*", "reasoning": "highest"}
            ],
        }
        mock_cat = {
            "m1": {"name": "org/m1 Free", "efforts": ["low", "max"], "default": "low"}
        }
        with patch.object(sync_presets, "catalog", return_value=mock_cat):
            wanted, skipped = sync_presets.wanted_presets(config)
            self.assertEqual(len(wanted), 2)
            self.assertEqual(wanted[0][0], "P1")
            self.assertIn("Auto · m1 · max", wanted[1][0])
            self.assertEqual(len(skipped), 1)

    def test_sync_presets_execution(self):
        args = argparse.Namespace(dry_run=True, adopt=False)
        have = {"P1": {"providerId": "p", "modelId": "m", "reasoningLevel": "low", "permissionMode": "read", "instructions": "inst"}}
        same = sync_presets._is_preset_same(have["P1"], "p", "m", "low", "read", "inst")
        self.assertTrue(same)
        diff = sync_presets._is_preset_same(have["P1"], "p", "m", "high", "read", "inst")
        self.assertFalse(diff)
        self.assertFalse(sync_presets._is_preset_same(None, "p", "m", "high", "read", "inst"))

        skipped = []
        m, c = sync_presets._sync_single("P1", "p", "m", "low", "read", "inst", have, {"P1"}, args, skipped)
        self.assertEqual((m, c), (0, 0))

        m, c = sync_presets._sync_single("P1", "p", "m", "high", "read", "inst", have, set(), args, skipped)
        self.assertEqual((m, c), (0, 0))
        self.assertEqual(len(skipped), 1)

        m, c = sync_presets._sync_single("P1", "p", "m", "high", "read", "inst", have, {"P1"}, args, skipped)
        self.assertEqual((m, c), (0, 1))

        m, c = sync_presets._sync_single("P_New", "p", "m", "high", "read", "inst", have, set(), args, skipped)
        self.assertEqual((m, c), (1, 0))

        args_live = argparse.Namespace(dry_run=False, adopt=False)
        with patch.object(sync_presets, "bb", return_value={"ok": False}):
            m, c = sync_presets._sync_single("P_New", "p", "m", "high", "read", "inst", have, set(), args_live, skipped)
            self.assertEqual((m, c), (1, 0))
            self.assertTrue(any("create failed" in s for s in skipped))

    def test_sync_presets_recreates_changed_managed_in_live_run(self):
        args = argparse.Namespace(dry_run=False, adopt=False)
        have = {"P1": {"providerId": "p", "modelId": "m", "reasoningLevel": "low",
                       "permissionMode": "read", "instructions": "old"}}
        calls = []

        def fake_bb(*call_args):
            calls.append(call_args)
            return {"ok": True}

        skipped = []
        with patch.object(sync_presets, "bb", side_effect=fake_bb):
            m, c = sync_presets._sync_single(
                "P1", "p", "m", "high", "read", "new", have, {"P1"}, args, skipped)
        self.assertEqual((m, c), (0, 1))
        self.assertEqual([call[:3] for call in calls],
                         [("tasks", "preset", "delete"), ("tasks", "preset", "create")])
        self.assertIn("high", calls[1])
        self.assertIn("new", calls[1])
        self.assertEqual(skipped, [])

        calls.clear()
        with patch.object(sync_presets, "bb", side_effect=fake_bb):
            m2, c2 = sync_presets._sync_single(
                "P1", "p", "m", "high", "read", "new", have, set(), args, skipped)
        self.assertEqual((m2, c2), (0, 0))
        self.assertEqual(calls, [])
        self.assertTrue(any("hand-made" in s for s in skipped))

        calls.clear()
        with patch.object(sync_presets, "bb", return_value={"ok": False}):
            m3, c3 = sync_presets._sync_single(
                "P1", "p", "m", "high", "read", "new", have, {"P1"}, args, skipped)
        self.assertEqual((m3, c3), (0, 0))
        self.assertTrue(any("delete failed" in s for s in skipped))

    def test_sync_presets_run_sync_and_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "presets.json"
            cfg_file.write_text(json.dumps({"pinned": []}), encoding="utf-8")
            instr_file = Path(tmp) / "preset_instructions.md"
            instr_file.write_text("Instructions", encoding="utf-8")

            with patch.object(sync_presets, "HERE", Path(tmp)):
                with patch.object(sync_presets, "bb", return_value={"presets": []}):
                    args = argparse.Namespace(dry_run=True, adopt=False)
                    res = sync_presets.run_sync(args, cfg_file)
                    self.assertEqual(res, 0)

                    res_missing = sync_presets.run_sync(args, Path(tmp) / "nonexistent.json")
                    self.assertEqual(res_missing, 0)

        with patch("sys.argv", ["sync_presets.py", "--dry-run"]):
            with patch.object(sync_presets, "run_sync", return_value=0) as mock_sync:
                sync_presets.main()
                self.assertTrue(mock_sync.called)

    # --- context-guard tests ---
    def test_context_guard_helpers(self):
        slug = ctx_ops.home_slug("/home/user")
        self.assertEqual(slug, "-home-user")
        mem = ctx_ops.memory_dir()
        self.assertTrue(bool(mem))
        notes = ctx_ops.notes_path("/tmp")
        self.assertTrue(notes.endswith("HANDOFF.md"))

        self.assertTrue(ctx_ops._is_master_title("Master Thread"))
        self.assertTrue(ctx_ops._is_master_title("Главный мастер"))
        self.assertFalse(ctx_ops._is_master_title("Master Archive"))
        self.assertFalse(ctx_ops._is_master_title("Обычный архив"))
        self.assertFalse(ctx_ops._is_master_title(""))

        # hard targets
        t_master = ctx_ops._resolve_hard_target("/path/master.md", True, "/tmp")
        self.assertEqual(t_master, "/path/master.md")
        t_non_master = ctx_ops._resolve_hard_target("/path/master.md", False, "/tmp")
        self.assertEqual(t_non_master, "/tmp/HANDOFF.md")

    def test_context_guard_master_notes(self):
        self.assertIsNone(ctx_ops.master_notes(""))
        with patch.object(ctx_ops, "_get_thread_data", return_value={"title": "Master", "projectId": "p1"}):
            path = ctx_ops.master_notes("demo-thread")
            self.assertIn("p1.md", path)

        with patch.object(ctx_ops, "_get_thread_data", return_value={"title": "Worker"}):
            self.assertIsNone(ctx_ops.master_notes("demo-thread"))

    def test_context_guard_transcript_parsing(self):
        with tempfile.NamedTemporaryFile("w+", delete=False) as tf:
            tf.write('{"type": "user", "message": {"content": "hi"}}\n')
            tf.write('{"compact_boundary": true}\n')
            usage_line = json.dumps({
                "message": {
                    "usage": {
                        "input_tokens": 50000,
                        "cache_creation_input_tokens": 10000,
                        "cache_read_input_tokens": 5000,
                    }
                }
            })
            tf.write(usage_line + "\n")
            tf.flush()
            tokens, cycles = ctx_ops.read_context(tf.name)
            self.assertEqual(tokens, 65000)
            self.assertEqual(cycles, 1)

    def test_context_guard_state_and_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            st_path = os.path.join(tmp, "state.json")
            ctx_ops.save_state(st_path, {"saved": 1, "reread": 1})
            loaded = ctx_ops.load_state(st_path)
            self.assertEqual(loaded, {"saved": 1, "reread": 1})

            fallback = ctx_ops.load_state(os.path.join(tmp, "nonexistent.json"))
            self.assertEqual(fallback, {"saved": -1, "reread": 0})

        state = {"saved": -1, "reread": 0}
        msgs = ctx_ops._build_soft_messages(True, True, 130000, False, "HANDOFF.md", 1, state)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(state["reread"], 1)
        self.assertEqual(state["saved"], 1)

        hard_msg = ctx_ops._build_hard_message(190000, "HANDOFF.md")
        self.assertIn("CONTEXT GUARD", hard_msg)

        # test _generate_messages with hard flag
        hard_msgs = ctx_ops._generate_messages(True, 190000, "/tmp", "/tmp/HANDOFF.md", False, False, False, 0, state)
        self.assertEqual(len(hard_msgs), 1)

    def test_context_guard_run_guard_and_main(self):
        with tempfile.TemporaryDirectory() as tmp_state_dir:
            with tempfile.NamedTemporaryFile("w+", delete=False) as tf:
                usage_line = json.dumps({"message": {"usage": {"input_tokens": 260000}}})
                tf.write(usage_line + "\n")
                tf.flush()

                data = {
                    "transcript_path": tf.name,
                    "session_id": f"test_session_{time.time()}",
                    "cwd": "/tmp",
                }
                with patch.object(ctx_ops, "STATE_DIR", tmp_state_dir):
                    with patch.object(ctx_ops, "output") as mock_out:
                        ctx_ops.run_guard(data)
                        self.assertTrue(mock_out.called)

        # Nonexistent transcript
        ctx_ops.run_guard({"transcript_path": "/nonexistent/transcript.jsonl"})

        # main execution
        with patch("sys.stdin", io.StringIO(json.dumps(data))):
            with patch.object(ctx_ops, "run_guard") as mock_run:
                ctx_ops.main()
                self.assertTrue(mock_run.called)

        # bad stdin
        with patch("sys.stdin", io.StringIO("bad json")):
            ctx_ops.main()

    # --- context-budget-check tests ---
    def test_budget_check_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "file.md"
            f.write_text("Hello\n", encoding="utf-8")
            sz = chk_ops.size(str(f))
            self.assertGreater(sz, 0)
            self.assertEqual(chk_ops.size("/nonexistent/file"), 0)

            h = chk_ops.human(2048)
            self.assertEqual(h, "2.0 KB")

            code, msg = chk_ops.check("test", str(f), "leaf")
            self.assertEqual(code, 0)
            self.assertIsNone(msg)

    def test_budget_check_limits_and_scanning(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "memory"
            mem.mkdir()
            (mem / "MEMORY.md").write_text("index", encoding="utf-8")
            (mem / "user_test.md").write_text("leaf", encoding="utf-8")
            (mem / "other.txt").write_text("ignore", encoding="utf-8")

            leaves = chk_ops._scan_leaf_entries(str(mem))
            self.assertEqual(leaves, ["user_test.md"])
            self.assertEqual(chk_ops._scan_leaf_entries("/nonexistent"), [])

            s1, p1 = chk_ops._check_core(str(mem / "CLAUDE.md"), str(mem / "MEMORY.md"))
            self.assertEqual(s1, 0)

            s2, p2, sizes = chk_ops._check_leaves(str(mem))
            self.assertEqual(s2, 0)
            self.assertEqual(len(sizes), 1)

            s3, p3 = chk_ops._check_total(50 * 1024)
            self.assertEqual(s3, 2)
            self.assertIsNotNone(p3)

            s4, p4 = chk_ops._check_total(35 * 1024)
            self.assertEqual(s4, 1)

            s5, p5 = chk_ops._check_total(10 * 1024)
            self.assertEqual(s5, 0)

    def test_budget_check_run_and_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            (home / "CLAUDE.md").write_text("master", encoding="utf-8")
            mem = Path(tmp) / "memory"
            mem.mkdir()
            (mem / "MEMORY.md").write_text("index", encoding="utf-8")

            code = chk_ops.run_check(str(home), str(mem))
            self.assertEqual(code, 0)

        with patch.object(chk_ops, "run_check", return_value=0):
            res = chk_ops.main()
            self.assertEqual(res, 0)


if __name__ == "__main__":
    unittest.main()
