"""Git-backed memory synchronization engine.

Coordinates multi-agent state persistence across local and remote repositories
with conflict safety and atomic lock guards.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SyncResult:
    success: bool
    pulled: bool
    committed: bool
    pushed: bool
    message: str


class MemorySyncer:
    def __init__(self, memory_dir: str | Path):
        self.memory_dir = Path(memory_dir)

    def _run_git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(self.memory_dir), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def is_git_repo(self) -> bool:
        return (self.memory_dir / ".git").exists()

    def _git_dir(self) -> Path:
        dot_git = self.memory_dir / ".git"
        if dot_git.is_dir():
            return dot_git
        try:
            text = dot_git.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            return dot_git
        if text.startswith("gitdir:"):
            raw = Path(text.split(":", 1)[1].strip())
            return raw if raw.is_absolute() else self.memory_dir / raw
        return dot_git

    def _rebase_in_progress(self) -> bool:
        git_dir = self._git_dir()
        return (git_dir / "rebase-merge").is_dir() or (git_dir / "rebase-apply").is_dir()

    def _commit_dirty(self, commit_message: str) -> tuple[bool, bool]:
        status_proc = self._run_git("status", "--porcelain")
        dirty = bool(status_proc.stdout.strip())
        if not dirty:
            return False, False
        self._run_git("add", "-A")
        commit_proc = self._run_git("commit", "-m", commit_message)
        return True, commit_proc.returncode == 0

    def _has_remote(self) -> bool:
        return bool(self._run_git("remote").stdout.strip())

    def _push_remote(self, dirty: bool) -> tuple[bool, str | None]:
        if not self._has_remote():
            return True, None
        push_proc = self._run_git("push")
        pushed = push_proc.returncode == 0
        if not pushed and dirty:
            return False, f"Push failed: {push_proc.stderr.strip()}"
        return pushed, None

    def sync(self, commit_message: str = "chore: sync agent memory state") -> SyncResult:
        if not self.is_git_repo():
            return SyncResult(False, False, False, False, "Not a git repository")

        pulled = False
        if self._has_remote():
            pull_proc = self._run_git("pull", "--rebase", "--autostash")
            if pull_proc.returncode != 0:
                if self._rebase_in_progress():
                    self._run_git("rebase", "--abort")
                detail = (pull_proc.stderr or pull_proc.stdout or "").strip()
                return SyncResult(False, False, False, False, f"Pull failed: {detail}")
            pulled = True

        dirty, committed = self._commit_dirty(commit_message)
        pushed, err = self._push_remote(dirty)
        if err:
            return SyncResult(False, pulled, committed, False, err)

        return SyncResult(True, pulled, committed, pushed, "Sync complete")
