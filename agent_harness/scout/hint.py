"""PreToolUse hint generator for reading operations.

Interprets pending tool calls or commands. If a command attempts to read
a large file (>40 KB) without bounds, emits a non-blocking scout recommendation.
"""
from __future__ import annotations

import os
from pathlib import Path

MAX_SAFE_BYTES = 40 * 1024


def should_suggest_scout(file_path: str | Path, offset: int | None = None, limit: int | None = None) -> bool:
    """True if reading the file is likely to exhaust context and scout should be used."""
    if offset is not None or limit is not None:
        return False

    try:
        size = os.path.getsize(file_path)
        return size > MAX_SAFE_BYTES
    except OSError:
        return False


def format_scout_hint(file_path: str, size_bytes: int) -> str:
    kb = size_bytes // 1024
    return (
        f"[SCOUT ADVISORY: {file_path} is {kb} KB]\n"
        "Reading the entire file into context will consume valuable tokens. "
        "Recommendation: Use targeted scout search or specify offset/limit."
    )
