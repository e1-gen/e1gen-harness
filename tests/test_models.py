"""Tests for 1M-context model tiers and rotation policy."""

import unittest
from agent_harness.policies.models import ModelRotationPolicy, ModelTier


class TestModelRotationPolicy(unittest.TestCase):
    def setUp(self):
        self.policy = ModelRotationPolicy()

    def test_scout_recommendation_for_search(self):
        spec = self.policy.recommend_model("grep through 50MB logs for errors")
        self.assertEqual(spec.tier, ModelTier.SCOUT)
        self.assertGreaterEqual(spec.context_window, 1_000_000)

    def test_reviewer_recommendation_for_qa(self):
        spec = self.policy.recommend_model("independent QA code review")
        self.assertEqual(spec.tier, ModelTier.REVIEWER)
        self.assertGreaterEqual(spec.context_window, 1_000_000)

    def test_workhorse_recommendation_for_tests(self):
        spec = self.policy.recommend_model("run unit test suite and linting")
        self.assertEqual(spec.tier, ModelTier.WORKHORSE)
        self.assertGreaterEqual(spec.context_window, 1_000_000)

    def test_frontier_recommendation_for_architecture(self):
        spec = self.policy.recommend_model("design distributed consensus protocol")
        self.assertEqual(spec.tier, ModelTier.FRONTIER)
        self.assertEqual(spec.context_window, 1_000_000)

    def test_rotation_on_high_context(self):
        # 1M frontier stays active at 400k, rotates once crossing 800k safe budget
        mid = self.policy.recommend_model("complex task", current_tokens=400_000)
        self.assertEqual(mid.tier, ModelTier.FRONTIER)
        high = self.policy.recommend_model("complex task", current_tokens=850_000)
        self.assertEqual(high.tier, ModelTier.SCOUT)

    def test_fallback_on_rate_limit(self):
        fallback = self.policy.fallback_on_error("gemini-4-hydrogen", error_type="rate_limit")
        self.assertNotEqual(fallback.name, "gemini-4-hydrogen")
        self.assertEqual(fallback.tier, ModelTier.FRONTIER)


if __name__ == "__main__":
    unittest.main()
