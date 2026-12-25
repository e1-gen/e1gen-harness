"""Budget and spend tracker for multi-agent workflows.

Tracks cumulative token usage, API cost projections, and per-task expenditure.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ModelCostRate:
    input_cost_per_million: float
    output_cost_per_million: float


# Reference public pricing per 1M tokens (USD).
# Harness catalog models follow ModelSpec.cost_multiplier with a $2.50/$10.00 base.
DEFAULT_RATES: dict[str, ModelCostRate] = {
    "claude-3-5-sonnet": ModelCostRate(input_cost_per_million=3.0, output_cost_per_million=15.0),
    "claude-3-5-haiku": ModelCostRate(input_cost_per_million=0.8, output_cost_per_million=4.0),
    "gpt-4o": ModelCostRate(input_cost_per_million=2.5, output_cost_per_million=10.0),
    "gpt-4o-mini": ModelCostRate(input_cost_per_million=0.15, output_cost_per_million=0.6),
    "deepseek-chat": ModelCostRate(input_cost_per_million=0.14, output_cost_per_million=0.28),
    "gemini-4-hydrogen": ModelCostRate(input_cost_per_million=2.5, output_cost_per_million=10.0),
    "gemini-4-neon": ModelCostRate(input_cost_per_million=2.75, output_cost_per_million=11.0),
    "deepseek-v4.1-flash": ModelCostRate(input_cost_per_million=0.20, output_cost_per_million=0.80),
    "muse-ember-1.1": ModelCostRate(input_cost_per_million=0.375, output_cost_per_million=1.50),
    "mimo-v2.6-flash": ModelCostRate(input_cost_per_million=0.125, output_cost_per_million=0.50),
    "scout-flash": ModelCostRate(input_cost_per_million=0.075, output_cost_per_million=0.30),
}


@dataclass
class TaskSpend:
    task_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_cost_usd: float = 0.0
    runs: int = 0


class BudgetGuard:
    def __init__(self, budget_limit_usd: float = 50.0, max_tokens_per_task: int = 500_000):
        self.budget_limit_usd = budget_limit_usd
        self.max_tokens_per_task = max_tokens_per_task
        self.tasks: dict[str, TaskSpend] = {}

    def record_usage(
        self,
        task_id: str,
        input_tokens: int,
        output_tokens: int,
        model_name: str = "claude-3-5-sonnet",
    ) -> TaskSpend:
        rate = DEFAULT_RATES.get(model_name)
        if rate is None:
            raise ValueError(
                f"Unknown model '{model_name}': no pricing in DEFAULT_RATES; "
                "add an explicit rate instead of silent fallback"
            )
        cost = (
            (input_tokens / 1_000_000.0) * rate.input_cost_per_million
            + (output_tokens / 1_000_000.0) * rate.output_cost_per_million
        )

        task = self.tasks.setdefault(task_id, TaskSpend(task_id=task_id))
        task.input_tokens += input_tokens
        task.output_tokens += output_tokens
        task.total_cost_usd += cost
        task.runs += 1
        return task

    def is_task_over_budget(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if not task:
            return False
        return (task.input_tokens + task.output_tokens) > self.max_tokens_per_task

    def total_spend_usd(self) -> float:
        return sum(t.total_cost_usd for t in self.tasks.values())

    def is_total_budget_exceeded(self) -> bool:
        return self.total_spend_usd() >= self.budget_limit_usd
