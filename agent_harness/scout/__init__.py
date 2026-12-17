"""Scout targeted exploration and reading hint subsystem."""

from agent_harness.scout.engine import (
    ScoutEvidence,
    ScoutResult,
    extract_targeted_snippets,
    verify_citation,
)
from agent_harness.scout.hint import format_scout_hint, should_suggest_scout

__all__ = [
    "ScoutEvidence",
    "ScoutResult",
    "verify_citation",
    "extract_targeted_snippets",
    "should_suggest_scout",
    "format_scout_hint",
]
