"""Model tiers, 1M-context limits, and rotation policy.

Implements a multi-tier autonomous hierarchy (Frontier Orchestrators, Workhorse
Executors, Independent QA Reviewers, and High-Speed Scouts) with dynamic
escalation and fallback on rate limits or context-rotation thresholds.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ModelTier(str, Enum):
    FRONTIER = "frontier"      # Demiurge / flagship masters: architecture & deep reasoning
    WORKHORSE = "workhorse"    # Ephemeral executors: code implementation, tests & fixes
    REVIEWER = "reviewer"      # Independent QA gate: never shares author session
    SCOUT = "scout"            # Log reconnaissance, targeted file read & citation verification


@dataclass
class ModelSpec:
    name: str
    tier: ModelTier
    context_window: int
    safe_budget: int
    cost_multiplier: float
    provider: str


DEFAULT_MODELS: dict[str, ModelSpec] = {
    "gemini-4-hydrogen": ModelSpec(
        name="gemini-4-hydrogen",
        tier=ModelTier.FRONTIER,
        context_window=1_000_000,
        safe_budget=800_000,
        cost_multiplier=1.0,
        provider="google",
    ),
    "gemini-4-neon": ModelSpec(
        name="gemini-4-neon",
        tier=ModelTier.FRONTIER,
        context_window=1_000_000,
        safe_budget=800_000,
        cost_multiplier=1.1,
        provider="google",
    ),
    "deepseek-v4.1-flash": ModelSpec(
        name="deepseek-v4.1-flash",
        tier=ModelTier.WORKHORSE,
        context_window=1_000_000,
        safe_budget=450_000,
        cost_multiplier=0.08,
        provider="deepseek",
    ),
    "muse-ember-1.1": ModelSpec(
        name="muse-ember-1.1",
        tier=ModelTier.WORKHORSE,
        context_window=1_048_576,
        safe_budget=450_000,
        cost_multiplier=0.15,
        provider="muse",
    ),
    "mimo-v2.6-flash": ModelSpec(
        name="mimo-v2.6-flash",
        tier=ModelTier.REVIEWER,
        context_window=1_048_576,
        safe_budget=450_000,
        cost_multiplier=0.05,
        provider="xiaomi",
    ),
    "scout-flash": ModelSpec(
        name="scout-flash",
        tier=ModelTier.SCOUT,
        context_window=1_048_576,
        safe_budget=800_000,
        cost_multiplier=0.03,
        provider="google",
    ),
}


class ModelRotationPolicy:
    def __init__(self, catalog: dict[str, ModelSpec] | None = None):
        self.catalog = catalog or DEFAULT_MODELS

    def recommend_model(
        self,
        task_type: str,
        current_tokens: int = 0,
        priority: str = "balanced",
    ) -> ModelSpec:
        """Recommend optimal model given task classification, context size, and priority."""
        task_lower = task_type.lower()

        # Independent QA / code review gate (separate model from author)
        if any(w in task_lower for w in ("review", "qa", "audit", "verify")):
            return self._find_first(ModelTier.REVIEWER)

        # Fast scout for reconnaissance, logs, search
        if any(w in task_lower for w in ("scout", "log", "search", "grep", "read_large")):
            return self._find_first(ModelTier.SCOUT)

        # Workhorse for execution, testing, refactoring, linting
        if any(w in task_lower for w in ("test", "format", "lint", "dryer", "crapper", "implement", "fix")):
            return self._find_first(ModelTier.WORKHORSE)

        # Check if approaching 1M frontier rotation threshold (800k)
        frontier = self._find_first(ModelTier.FRONTIER)
        if current_tokens >= frontier.safe_budget:
            return self._find_first(ModelTier.SCOUT)

        return frontier

    def fallback_on_error(self, failed_model: str, error_type: str = "rate_limit") -> ModelSpec:
        """Select replacement model if primary model fails or hits 429 rate limit."""
        spec = self.catalog.get(failed_model)
        tier = spec.tier if spec else ModelTier.FRONTIER

        # Try another model in the same tier first
        for candidate in self.catalog.values():
            if candidate.name != failed_model and candidate.tier == tier:
                return candidate

        # Fallback to workhorse if frontier fails
        if tier == ModelTier.FRONTIER:
            return self._find_first(ModelTier.WORKHORSE)

        return self._find_first(ModelTier.SCOUT)

    def _find_first(self, tier: ModelTier) -> ModelSpec:
        for model in self.catalog.values():
            if model.tier == tier:
                return model
        return next(iter(self.catalog.values()))
