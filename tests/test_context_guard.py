"""Tests for context guard, 1M/200k window profiles, and budget guard."""

import unittest
from agent_harness.guards.budget_guard import BudgetGuard
from agent_harness.guards.context_guard import ContextGuard


class TestContextGuard(unittest.TestCase):
    def setUp(self):
        self.guard = ContextGuard(save_threshold=1000, hard_threshold=1500, window_limit=2000)

    def test_default_is_1m_window(self):
        default_guard = ContextGuard()
        self.assertEqual(default_guard.window_limit, 1_000_000)
        self.assertEqual(default_guard.save_threshold, 250_000)
        self.assertEqual(default_guard.hard_threshold, 800_000)

    def test_named_window_profiles(self):
        frontier = ContextGuard.from_profile("1m_frontier")
        self.assertEqual(frontier.window_limit, 1_000_000)
        self.assertFalse(frontier.check_tokens(200_000).is_save_needed)
        self.assertTrue(frontier.check_tokens(300_000).is_save_needed)
        self.assertTrue(frontier.check_tokens(820_000).is_hard_limit)

        workhorse = ContextGuard.from_profile("1m_workhorse")
        self.assertEqual(workhorse.window_limit, 1_000_000)
        self.assertTrue(workhorse.check_tokens(220_000).is_save_needed)
        self.assertTrue(workhorse.check_tokens(460_000).is_hard_limit)

        compact = ContextGuard.from_profile("200k_compact")
        self.assertEqual(compact.window_limit, 200_000)
        self.assertTrue(compact.check_tokens(130_000).is_save_needed)
        self.assertTrue(compact.check_tokens(190_000).is_hard_limit)

        with self.assertRaises(ValueError):
            ContextGuard.from_profile("nonexistent")

    def test_nominal_budget(self):
        status = self.guard.check_tokens(500)
        self.assertEqual(status.used_tokens, 500)
        self.assertEqual(status.percentage, 25.0)
        self.assertFalse(status.is_save_needed)
        self.assertFalse(status.is_hard_limit)

    def test_save_threshold_reached(self):
        status = self.guard.check_tokens(1100)
        self.assertTrue(status.is_save_needed)
        self.assertFalse(status.is_hard_limit)

    def test_hard_limit_exceeded(self):
        status = self.guard.check_tokens(1600)
        self.assertTrue(status.is_save_needed)
        self.assertTrue(status.is_hard_limit)

    def test_hook_output(self):
        hook = self.guard.generate_hook_output("session-1", 1200)
        self.assertIn("CONTEXT BUDGET NOTICE", hook["hookSpecificOutput"]["additionalContext"])

        hard_hook = self.guard.generate_hook_output("session-2", 1700)
        self.assertIn("CRITICAL CONTEXT WARNING", hard_hook["hookSpecificOutput"]["additionalContext"])

    def test_session_tokens_persistence(self):
        self.guard.record_session_tokens("sess-123", 45000)
        self.assertEqual(self.guard.get_session_tokens("sess-123"), 45000)
        self.assertEqual(self.guard.get_session_tokens("sess-nonexistent"), 0)
        self.assertGreater(self.guard.estimate_tokens("a" * 400), 1)


class TestBudgetGuard(unittest.TestCase):
    def test_budget_recording(self):
        bg = BudgetGuard(budget_limit_usd=10.0, max_tokens_per_task=100_000)
        spend = bg.record_usage("task-1", input_tokens=50_000, output_tokens=10_000, model_name="gemini-4-hydrogen")
        self.assertGreater(spend.total_cost_usd, 0.0)
        self.assertFalse(bg.is_task_over_budget("task-1"))
        self.assertFalse(bg.is_total_budget_exceeded())

    def test_over_budget_detection(self):
        bg = BudgetGuard(budget_limit_usd=0.05, max_tokens_per_task=50_000)
        bg.record_usage("task-2", input_tokens=40_000, output_tokens=20_000)
        self.assertTrue(bg.is_task_over_budget("task-2"))
        self.assertTrue(bg.is_total_budget_exceeded())


if __name__ == "__main__":
    unittest.main()
