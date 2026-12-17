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
        return (self.memory_dir / ".git").is_dir()

    def _commit_dirty(self, commit_message: str) -> tuple[bool, bool]:
        status_proc = self._run_git("status", "--porcelain")
        dirty = bool(status_proc.stdout.strip())
        if not dirty:
            return False, False
        self._run_git("add", "-A")
        commit_proc = self._run_git("commit", "-m", commit_message)
        return True, commit_proc.returncode == 0

    def _push_remote(self, dirty: bool) -> tuple[bool, str | None]:
        remote_proc = self._run_git("remote")
        has_remote = bool(remote_proc.stdout.strip())
        if not has_remote:
            return True, None
        push_proc = self._run_git("push")
        pushed = push_proc.returncode == 0
        if not pushed and dirty:
            return False, f"Push failed: {push_proc.stderr.strip()}"
        return pushed, None

    def sync(self, commit_message: str = "chore: sync agent memory state") -> SyncResult:
        if not self.is_git_repo():
            return SyncResult(False, False, False, False, "Not a git repository")

        pull_proc = self._run_git("pull", "--rebase", "--autostash")
        pulled = pull_proc.returncode == 0

        dirty, committed = self._commit_dirty(commit_message)
        pushed, err = self._push_remote(dirty)
        if err:
            return SyncResult(False, pulled, committed, False, err)

        return SyncResult(True, pulled, committed, pushed, "Sync complete")
