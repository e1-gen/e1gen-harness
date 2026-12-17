"""Context budget guard and compaction resilience.

Monitors token consumption and triggers state persistence before automatic
context compaction occurs, preventing agent amnesia across long sessions.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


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
    DEFAULT_SAVE = 120_000
    DEFAULT_HARD = 185_000
    DEFAULT_WINDOW = 200_000

    def __init__(
        self,
        save_threshold: int = DEFAULT_SAVE,
        hard_threshold: int = DEFAULT_HARD,
        window_limit: int = DEFAULT_WINDOW,
        state_dir: str | None = None,
    ):
        self.save_threshold = int(os.environ.get("CONTEXT_SAVE", save_threshold))
        self.hard_threshold = int(os.environ.get("CONTEXT_HARD", hard_threshold))
        self.window_limit = int(os.environ.get("CONTEXT_WINDOW", window_limit))

        if state_dir:
            self.state_dir = Path(state_dir)
        else:
            base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
            self.state_dir = Path(base) / "agent-ctxguard"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def check_tokens(self, tokens: int) -> BudgetStatus:
        """Evaluate token count against warning and hard limits."""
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
        """Format UserPromptSubmit hook response for Claude Code or similar CLIs."""
        status = self.check_tokens(tokens)
        msg_parts = []

        if status.is_hard_limit:
            msg_parts.append(
                f"[CRITICAL CONTEXT WARNING: {tokens:,} / {self.window_limit:,} tokens (~{status.percentage}%)]\n"
                "Context limit is imminent. Immediately save your active task state to HANDOFF.md "
                "and conclude current work to avoid state truncation."
            )
        elif status.is_save_needed:
            msg_parts.append(
                f"[CONTEXT BUDGET NOTICE: {tokens:,} / {self.window_limit:,} tokens (~{status.percentage}%)]\n"
                "Approaching compaction threshold. Please update CHANGELOG.md and save active decisions."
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
