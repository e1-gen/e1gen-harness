"""Context budget guard and compaction resilience.

Monitors token consumption across 1M-token and compact-window models, triggering
periodic state checkpoints and zero-amnesia thread rotations before automatic
context compaction or overflow occurs.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WindowProfile:
    name: str
    window_limit: int
    save_threshold: int
    hard_threshold: int
    description: str


WINDOW_PROFILES: dict[str, WindowProfile] = {
    "1m_frontier": WindowProfile(
        name="1m_frontier",
        window_limit=1_000_000,
        save_threshold=250_000,
        hard_threshold=800_000,
        description="1M-context frontier orchestrators (250k checkpoints, 800k zero-amnesia rotation)",
    ),
    "1m_workhorse": WindowProfile(
        name="1m_workhorse",
        window_limit=1_000_000,
        save_threshold=200_000,
        hard_threshold=450_000,
        description="1M-context high-throughput executors (200k-256k soft compaction, 450k rotation)",
    ),
    "200k_compact": WindowProfile(
        name="200k_compact",
        window_limit=200_000,
        save_threshold=120_000,
        hard_threshold=185_000,
        description="Compact 200k-context legacy CLIs (120k save, 185k hard handoff)",
    ),
}


@dataclass
class BudgetStatus:
    used_tokens: int
    window_limit: int
    save_threshold: int
    hard_threshold: int
    percentage: float
    is_save_needed: bool
    is_hard_limit: bool


class ContextGuard:
    DEFAULT_SAVE = 250_000
    DEFAULT_HARD = 800_000
    DEFAULT_WINDOW = 1_000_000

    def __init__(
        self,
        save_threshold: int | None = None,
        hard_threshold: int | None = None,
        window_limit: int | None = None,
        state_dir: str | None = None,
    ):
        self.save_threshold = int(
            save_threshold if save_threshold is not None
            else os.environ.get("CONTEXT_SAVE", self.DEFAULT_SAVE)
        )
        self.hard_threshold = int(
            hard_threshold if hard_threshold is not None
            else os.environ.get("CONTEXT_HARD", self.DEFAULT_HARD)
        )
        self.window_limit = int(
            window_limit if window_limit is not None
            else os.environ.get("CONTEXT_WINDOW", self.DEFAULT_WINDOW)
        )

        if state_dir:
            self.state_dir = Path(state_dir)
        else:
            base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
            self.state_dir = Path(base) / "agent-ctxguard"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_profile(cls, profile: str = "1m_frontier", state_dir: str | None = None) -> "ContextGuard":
        """Create a ContextGuard from a named window profile."""
        if profile not in WINDOW_PROFILES:
            valid = ", ".join(sorted(WINDOW_PROFILES))
            raise ValueError(f"Unknown context profile '{profile}'. Valid profiles: {valid}")
        spec = WINDOW_PROFILES[profile]
        return cls(
            save_threshold=spec.save_threshold,
            hard_threshold=spec.hard_threshold,
            window_limit=spec.window_limit,
            state_dir=state_dir,
        )

    def check_tokens(self, tokens: int) -> BudgetStatus:
        """Evaluate token count against checkpoint/soft-compaction and rotation limits."""
        pct = (tokens / self.window_limit) * 100 if self.window_limit > 0 else 0.0
        return BudgetStatus(
            used_tokens=tokens,
            window_limit=self.window_limit,
            save_threshold=self.save_threshold,
            hard_threshold=self.hard_threshold,
            percentage=round(pct, 2),
            is_save_needed=tokens >= self.save_threshold,
            is_hard_limit=tokens >= self.hard_threshold,
        )

    def estimate_tokens(self, text: str) -> int:
        """Fast character-heuristic token estimator (~4 chars per token)."""
        return max(1, len(text) // 4)

    def generate_hook_output(self, session_id: str, tokens: int, memory_dir: str | None = None) -> dict:
        """Format UserPromptSubmit hook response for agent CLIs and orchestrators."""
        status = self.check_tokens(tokens)
        msg_parts = []

        if status.is_hard_limit:
            msg_parts.append(
                f"[CRITICAL CONTEXT WARNING: {tokens:,} / {self.window_limit:,} tokens (~{status.percentage}%)]\n"
                "Rotation threshold reached. Immediately checkpoint bounded state to HANDOFF.md "
                "or heavy-<PROJECT>.md and rotate to a fresh session without context loss."
            )
        elif status.is_save_needed:
            msg_parts.append(
                f"[CONTEXT BUDGET NOTICE: {tokens:,} / {self.window_limit:,} tokens (~{status.percentage}%)]\n"
                "Checkpoint threshold reached. Persist active decisions to PROJECT_LOG.md / HANDOFF.md."
            )

        additional_context = "\n".join(msg_parts) if msg_parts else None
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": additional_context,
            }
        }

    def record_session_tokens(self, session_id: str, tokens: int) -> None:
        """Record last seen token count for a session."""
        session_file = self.state_dir / f"{session_id}.json"
        with open(session_file, "w", encoding="utf-8") as f:
            json.dump({"session_id": session_id, "tokens": tokens}, f)

    def get_session_tokens(self, session_id: str) -> int:
        """Retrieve last recorded token count for a session."""
        session_file = self.state_dir / f"{session_id}.json"
        if not session_file.exists():
            return 0
        try:
            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("tokens", 0)
        except (OSError, json.JSONDecodeError):
            return 0
