"""Memory router and structural validator.

Parses hierarchical memory indexes (MEMORY.md, CLAUDE.md), ensures leaf node
integrity, and locates facts across the shared agent memory tree.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class MemoryLink:
    title: str
    target: str
    exists: bool
    is_leaf: bool


def _search_single_file(file_path: Path, rel_path: str, q_lower: str) -> list[tuple[str, int, str]]:
    matches: list[tuple[str, int, str]] = []
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            for idx, line in enumerate(f, start=1):
                if q_lower in line.lower():
                    matches.append((rel_path, idx, line.strip()))
    except OSError:
        pass
    return matches


class MemoryRouter:
    def __init__(self, memory_dir: str | Path):
        self.memory_dir = Path(memory_dir)

    @property
    def index_path(self) -> Path:
        return self.memory_dir / "MEMORY.md"

    def is_initialized(self) -> bool:
        return self.index_path.is_file()

    def parse_links(self) -> list[MemoryLink]:
        """Extract markdown links from MEMORY.md and verify their target files."""
        if not self.is_initialized():
            return []

        with open(self.index_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        link_regex = re.compile(r"\[([^\]]+)\]\(([^)]+\.md)\)")
        links: list[MemoryLink] = []

        for match in link_regex.finditer(content):
            title, target = match.groups()
            target_path = (self.memory_dir / target).resolve()
            exists = target_path.is_file()
            is_leaf = not (target.endswith("MEMORY.md") or target.endswith("INDEX.md"))
            links.append(MemoryLink(title=title, target=target, exists=exists, is_leaf=is_leaf))

        return links

    def find_broken_links(self) -> list[str]:
        """Return list of referenced markdown files that do not exist."""
        return [l.target for l in self.parse_links() if not l.exists]

    def search_memory(self, query: str) -> list[tuple[str, int, str]]:
        """Search memory files for a keyword query. Returns (relative_path, line_no, text)."""
        results: list[tuple[str, int, str]] = []
        if not self.memory_dir.is_dir():
            return results

        q_lower = query.lower()
        for root, _, files in os.walk(self.memory_dir):
            if ".git" in root:
                continue
            for file_name in files:
                if file_name.endswith(".md"):
                    file_path = Path(root) / file_name
                    rel_path = str(file_path.relative_to(self.memory_dir))
                    results.extend(_search_single_file(file_path, rel_path, q_lower))

        return results
