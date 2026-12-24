#!/usr/bin/env python3
"""Canonical documentation budget check: <= 4096 bytes and <= 80 lines.

When a file grows past the limit, move stale details to the matching
*_history.md file (never read by default) instead of expanding the live file.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

MAX_BYTES = 4096
MAX_LINES = 80
CANONICAL_TARGETS = (
    "templates/PRODUCT.md",
    "templates/DESIGN.md",
    "templates/SECURITY.md",
    "templates/verify/SKILL.md",
)


def history_hint(rel_path: str) -> str:
    """Map templates/X.md -> templates/X_history.md."""
    path = Path(rel_path)
    return str(path.with_name(path.stem + "_history.md"))


def check_file(path: Path, rel_path: str, max_bytes: int = MAX_BYTES,
               max_lines: int = MAX_LINES) -> list[str]:
    if not path.is_file():
        return [f"{rel_path}: file not found"]
    raw = path.read_bytes()
    errors: list[str] = []
    if len(raw) > max_bytes:
        errors.append(
            f"{rel_path}: {len(raw)} B > {max_bytes} B — "
            f"move stale details to {history_hint(rel_path)}"
        )
    line_count = len(raw.splitlines())
    if line_count > max_lines:
        errors.append(
            f"{rel_path}: {line_count} lines > {max_lines} — "
            f"move stale details to {history_hint(rel_path)}"
        )
    return errors


def check_targets(root: Path, targets=CANONICAL_TARGETS) -> list[str]:
    errors: list[str] = []
    for rel in targets:
        candidate = Path(rel)
        path = candidate if candidate.is_absolute() else root / rel
        errors.extend(check_file(path, rel))
    return errors


def _parse_args(argv):
    parser = argparse.ArgumentParser(description="Doc budget: <= 4096 B and <= 80 lines.")
    parser.add_argument("paths", nargs="*", help="files; defaults to canonical templates")
    parser.add_argument("--root", default=".", help="repository root")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    targets = args.paths or CANONICAL_TARGETS
    errors = check_targets(Path(args.root), targets)
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print(f"doc_budget: OK ({len(targets)} file(s) <= {MAX_BYTES} B / {MAX_LINES} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
