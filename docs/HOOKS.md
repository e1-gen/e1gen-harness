# Hooks

The harness installs one Claude Code hook by default and documents an optional second one.

## Context guard (installed by default)

`memory-template/ops/context-guard.py` is a `UserPromptSubmit` hook. Claude Code sends it the
transcript path; the hook counts the tokens used by the last request and keeps a tiny per-session
state file.

- **Save threshold (default 250k on the 1M frontier profile):** asks the agent to write working
  state to `memory/masters/<project>.md` (for a bb master thread) or `HANDOFF.md` (for any other
  thread), then continue in the same thread.
- **Hard threshold (default 800k, window 1M):** asks the agent to save state and continue in a
  new thread, because autocompaction did not happen and the window is about to overflow.
  Legacy 200k compact CLIs can set `CONTEXT_SAVE=120000`, `CONTEXT_HARD=185000`,
  `CONTEXT_WINDOW=200000` explicitly.
- **After a compaction:** asks the agent to re-read the saved notes before acting.

The hook never blocks a turn and swallows its own errors. Tune it with environment variables:

```bash
export CONTEXT_SAVE=250000
export CONTEXT_HARD=800000
export CONTEXT_WINDOW=1000000
export CLAUDE_MEMORY_DIR="$HOME/.claude/projects/-home-<user>/memory"
```

If the hook is installed by hand, the command in `~/.claude/settings.json` is:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {"hooks": [{"type": "command", "command": "python3 \"/path/to/memory/ops/context-guard.py\""}]}
    ]
  }
}
```

## Optional daily log

A `Stop` hook can append a one-line summary of each turn to a daily log. It is deliberately not
installed: it costs an extra model call per turn and is noisy for a small team. If you want it:

1. Write a script that reads the JSON on stdin, extracts the last user/assistant turn, and calls
   your model CLI in a non-interactive mode. Set a recursion guard environment variable so the
   inner call does not trigger the hook again.
2. Run the model call in the background so the hook returns immediately.
3. Add it under `hooks.Stop` in `~/.claude/settings.json`.
4. Write one line per turn to `daily-logs/YYYY-MM-DD.md`; never let the hook block or fail the
   agent turn.
