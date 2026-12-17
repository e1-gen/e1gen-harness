# Architecture

```
                 +----------------------+
                 |   private Git repo   |
                 |   (memory)           |
                 +----------+-----------+
                            |
          +-----------------+-----------------+
          |                 |                 |
     ~/CLAUDE.md       MEMORY.md         leaf files
     (master map)      (router)       (user/feedback/
                                     project/reference)
          |                 |                 |
          +-----------------+-----------------+
                            |
              +-------------+-------------+
              |                           |
       Claude Code                   opencode
   ~/.claude/CLAUDE.md            ~/.config/opencode/
   ~/.claude/settings.json        opencode.json
   hooks: context-guard           instructions[]
              |
           bb threads
      (executors, masters)
```

## Why files, not a service

- Every agent can read plain files; no adapter or sync daemon is required.
- Git gives history, diffs, backup and a natural review surface.
- Moving to another machine is a clone plus `install.sh`.
- The always-loaded part is small; everything else is read on demand.

## Components

| Component | Path | Purpose |
|---|---|---|
| master map | `~/CLAUDE.md` | current products/hosts/rules; always loaded |
| agents link | `~/AGENTS.md` | symlink so Codex/opencode-style agents read the same map |
| memory index | `memory/MEMORY.md` | router: one line per leaf |
| leaves | `memory/*_*.md` | durable knowledge, read only when routed |
| sync | `memory/ops/memory-sync.sh` | fetch, merge, commit, push, verify |
| context guard | `memory/ops/context-guard.py` | save/re-read state around compaction |
| budget check | `memory/ops/context-budget-check.py` | warn when always-loaded files grow |
| Claude config | `~/.claude/settings.json` | hooks and compaction window |
| opencode config | `~/.config/opencode/opencode.json` | instruction paths |
| skills | `~/.claude/skills`, `~/.agents/skills` | reusable instructions |
| bb instructions | `memory/bb/*.md` | executor/master/demiurge prompts |

## Invariants

1. The memory tree is private and tokenless in its remote URL.
2. Always-loaded files have hard size limits.
3. A fact has exactly one canonical home.
4. The sync never resets or deletes local work.
5. Hooks never block an agent turn.
