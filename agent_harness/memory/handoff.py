"""Handoff state manager.

Maintains structured session handoffs before and after context compaction,
ensuring continuity of goal, state, decisions, and next actions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def _extract_field(pattern: str, text: str, default: str) -> str:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else default


def _extract_decisions(text: str) -> list[str]:
    m = re.search(r"## Key Decisions\s*\n([\s\S]*?)(?=\n##|\Z)", text)
    if not m:
        return []
    decisions = []
    for line in m.group(1).strip().splitlines():
        line = re.sub(r"^\s*-\s*", "", line).strip()
        if line and line.lower() != "none":
            decisions.append(line)
    return decisions


def _extract_steps(text: str) -> list[str]:
    m = re.search(r"## Next Steps\s*\n([\s\S]*?)(?=\n##|\Z)", text)
    if not m:
        return []
    steps = []
    for line in m.group(1).strip().splitlines():
        line = re.sub(r"^\s*\d+\.\s*", "", line).strip()
        if line:
            steps.append(line)
    return steps


@dataclass
class HandoffState:
    task_id: str
    goal: str
    status: str
    decisions: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_markdown(self) -> str:
        decisions_str = "\n".join(f"- {d}" for d in self.decisions) or "- None"
        steps_str = "\n".join(f"1. {s}" for s in self.next_steps) or "1. Continue execution"
        return f"""# HANDOFF STATE

- **Task ID**: {self.task_id}
- **Status**: {self.status}
- **Timestamp**: {self.updated_at}

## Active Goal
{self.goal}

## Key Decisions
{decisions_str}

## Next Steps
{steps_str}
"""

    @classmethod
    def from_markdown(cls, text: str) -> HandoffState:
        return cls(
            task_id=_extract_field(r"\*\*Task ID\*\*:\s*(\S+)", text, "UNKNOWN"),
            status=_extract_field(r"\*\*Status\*\*:\s*(\S+)", text, "in_progress"),
            goal=_extract_field(r"## Active Goal\s*\n([\s\S]*?)(?=\n##|\Z)", text, ""),
            decisions=_extract_decisions(text),
            next_steps=_extract_steps(text),
        )

    def write_to(self, file_path: str | Path) -> None:
        p = Path(file_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(self.to_markdown())

    @classmethod
    def read_from(cls, file_path: str | Path) -> HandoffState:
        p = Path(file_path)
        with open(p, "r", encoding="utf-8") as f:
            return cls.from_markdown(f.read())
