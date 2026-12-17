"""Model tiers, context limits, and rotation policy.

Implements model hierarchy and dynamic escalation/fallback policies to optimize
task speed, reasoning fidelity, context budget, and API expenditure.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ModelTier(str, Enum):
    FRONTIER = "frontier"      # Complex architecture, high-ambiguity reasoning
    WORKHORSE = "workhorse"    # Code implementation, bug fixing, test execution
    SCOUT = "scout"            # Log parsing, targeted file read, citation verification


@dataclass
class ModelSpec:
    name: str
    tier: ModelTier
    context_window: int
    safe_budget: int
    cost_multiplier: float
    provider: str


DEFAULT_MODELS: dict[str, ModelSpec] = {
    "claude-3-5-sonnet": ModelSpec(
        name="claude-3-5-sonnet",
        tier=ModelTier.FRONTIER,
        context_window=200_000,
        safe_budget=120_000,
        cost_multiplier=1.0,
        provider="anthropic",
    ),
    "gpt-4o": ModelSpec(
        name="gpt-4o",
        tier=ModelTier.FRONTIER,
        context_window=128_000,
        safe_budget=90_000,
        cost_multiplier=0.9,
        provider="openai",
    ),
    "deepseek-chat": ModelSpec(
        name="deepseek-chat",
        tier=ModelTier.WORKHORSE,
        context_window=128_000,
        safe_budget=95_000,
        cost_multiplier=0.1,
        provider="deepseek",
    ),
    "claude-3-5-haiku": ModelSpec(
        name="claude-3-5-haiku",
        tier=ModelTier.WORKHORSE,
        context_window=200_000,
        safe_budget=130_000,
        cost_multiplier=0.25,
        provider="anthropic",
    ),
    "scout-flash": ModelSpec(
        name="scout-flash",
        tier=ModelTier.SCOUT,
        context_window=1_000_000,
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

        # Fast scout for reconnaissance, logs, search
        if any(w in task_lower for w in ("scout", "log", "search", "grep", "read_large")):
            return self._find_first(ModelTier.SCOUT)

        # Workhorse for pure test runs or simple maintenance
        if any(w in task_lower for w in ("test", "format", "lint", "dryer", "crapper")):
            return self._find_first(ModelTier.WORKHORSE)

        # Check if approaching budget limits
        frontier = self._find_first(ModelTier.FRONTIER)
        if current_tokens >= frontier.safe_budget:
            # Shift to high-window scout or compact workhorse
            return self._find_first(ModelTier.SCOUT)

        return frontier

    def fallback_on_error(self, failed_model: str, error_type: str = "rate_limit") -> ModelSpec:
        """Select replacement model if primary model fails or hits 429 rate limit."""
        spec = self.catalog.get(failed_model)
        tier = spec.tier if spec else ModelTier.FRONTIER

        # Try to find another model in the same tier from different provider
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
