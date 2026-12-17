"""Tests for model tiers and rotation policy."""

import unittest
from agent_harness.policies.models import ModelRotationPolicy, ModelTier


class TestModelRotationPolicy(unittest.TestCase):
    def setUp(self):
        self.policy = ModelRotationPolicy()

    def test_scout_recommendation_for_search(self):
        spec = self.policy.recommend_model("grep through 50MB logs for errors")
        self.assertEqual(spec.tier, ModelTier.SCOUT)

    def test_workhorse_recommendation_for_tests(self):
        spec = self.policy.recommend_model("run unit test suite and linting")
        self.assertEqual(spec.tier, ModelTier.WORKHORSE)

    def test_frontier_recommendation_for_architecture(self):
        spec = self.policy.recommend_model("design distributed consensus protocol")
        self.assertEqual(spec.tier, ModelTier.FRONTIER)

    def test_rotation_on_high_context(self):
        # When context exceeds 120k on frontier, should switch to scout/compact
        spec = self.policy.recommend_model("complex task", current_tokens=150_000)
        self.assertEqual(spec.tier, ModelTier.SCOUT)

    def test_fallback_on_rate_limit(self):
        fallback = self.policy.fallback_on_error("claude-3-5-sonnet", error_type="rate_limit")
        self.assertNotEqual(fallback.name, "claude-3-5-sonnet")


if __name__ == "__main__":
    unittest.main()
