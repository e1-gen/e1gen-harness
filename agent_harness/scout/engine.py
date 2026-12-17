"""Scout reconnaissance engine.

Delegates reading large files, logs, and git diffs to a targeted lightweight
pipeline, extracting verified citations with strict line bounds so the primary
agent context is not overwhelmed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ScoutEvidence:
    file_path: str
    line_start: int
    line_end: int
    quote: str
    verified: bool = False


@dataclass
class ScoutResult:
    query: str
    answer: str
    evidences: list[ScoutEvidence] = field(default_factory=list)

    @property
    def all_verified(self) -> bool:
        return bool(self.evidences) and all(e.verified for e in self.evidences)


def _check_near_hint(lines: list[str], quote_norm: str, line_hint: int, window: int) -> tuple[bool, int, int]:
    total = len(lines)
    if not (1 <= line_hint <= total):
        return False, 0, 0
    start_idx = max(0, line_hint - window - 1)
    end_idx = min(total, line_hint + window + 5)
    window_text = " ".join(" ".join(lines[start_idx:end_idx]).split())
    if quote_norm in window_text:
        return True, start_idx + 1, end_idx
    return False, 0, 0


def _scan_file_lines(lines: list[str], quote_norm: str) -> tuple[bool, int, int]:
    total = len(lines)
    file_text = " ".join(" ".join(lines).split())
    if quote_norm not in file_text:
        return False, 0, 0
    first_tokens = quote_norm.split()[:3]
    for i, line in enumerate(lines, start=1):
        if any(part in line for part in first_tokens):
            return True, i, min(total, i + 5)
    return True, 1, total


def verify_citation(
    file_path: str | Path,
    quote: str,
    line_hint: int | None = None,
    window: int = 5,
) -> tuple[bool, int, int]:
    """Verify that quote exists in file_path near line_hint (or anywhere)."""
    path = Path(file_path)
    if not path.is_file():
        return False, 0, 0

    quote_norm = " ".join(quote.split())
    if not quote_norm:
        return False, 0, 0

    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except OSError:
        return False, 0, 0

    if line_hint is not None:
        ok, start, end = _check_near_hint(lines, quote_norm, line_hint, window)
        if ok:
            return True, start, end

    return _scan_file_lines(lines, quote_norm)


def extract_targeted_snippets(
    file_path: str | Path,
    needle: str,
    context_lines: int = 3,
    max_matches: int = 5,
) -> list[ScoutEvidence]:
    """Extract snippets around needle matches without loading giant files into agent prompt."""
    path = Path(file_path)
    if not path.is_file():
        return []

    evidences: list[ScoutEvidence] = []
    needle_lower = needle.lower()

    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except OSError:
        return []

    total = len(lines)
    matches_found = 0

    for idx, line in enumerate(lines, start=1):
        if needle_lower in line.lower():
            start_l = max(1, idx - context_lines)
            end_l = min(total, idx + context_lines)
            snippet = "".join(lines[start_l - 1 : end_l]).strip()

            evidences.append(
                ScoutEvidence(
                    file_path=str(path),
                    line_start=start_l,
                    line_end=end_l,
                    quote=snippet,
                    verified=True,
                )
            )
            matches_found += 1
            if matches_found >= max_matches:
                break

    return evidences
