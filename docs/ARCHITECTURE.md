# Architecture

```text
                      +-----------------------------------+
                      |    Private Git Memory Repository  |
                      |      (8-Layer Persistent Tree)    |
                      +-----------------+-----------------+
                                        |
         +------------------------------+------------------------------+
         |                              |                              |
   ~/CLAUDE.md                  memory/MEMORY.md               Domain Leaves
   ~/AGENTS.md                  (1-line router)           (project_*/feedback_*/
   (master map)                         |                   ref_* + memrag RAG)
         |                              |                              |
         +------------------------------+------------------------------+
                                        |
         +------------------------------+------------------------------+
         |                              |                              |
   Demiurge & Masters          Ephemeral Executors            Independent QA Gate
   (1M Frontier:               (1M Workhorse:                 (Separate Reviewer:
    250k ckpt / 800k rotate)    200-256k soft / 450k rotate)   VERDICT: PASS)
   heavy-<PROJECT>.md <=3.5KB   {repo}/HANDOFF.md <=3.5KB      ub-mode + E2E QA
   -> history/*_history.md      -> {repo}/PROJECT_LOG.md       -> marks done
```

## Why Plain Files + Git (Not a Heavy Service)

- Every CLI agent (Antigravity, Pi, Codex, opencode, Claude Code) reads plain Markdown directly without custom adapters.
- Git provides immutable history, diffs, cross-host sync, and zero-loss archival (`*_history.md`).
- Always-loaded context stays strictly bounded; domain cards and logs are retrieved on demand via `MEMORY.md` or semantic search (`memrag`).

## The 8-Layer Memory Stack

| Layer | Canonical Path | Update Policy |
|---:|---|---|
| 1 | `~/CLAUDE.md` (`~/AGENTS.md` symlink) | Always loaded; hard size budget |
| 2 | `{repo}/AGENTS.md` | Repo-local operational rules & safety boundaries |
| 3 | `memory/MEMORY.md` | Single-line router index |
| 4 | `memory/{project,feedback,ref}_*.md` + `docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`, `.claude/skills/verify/SKILL.md` | Domain cards and canonical project docs (state, not diary; <= 4096 B / <= 80 lines; lazy one-at-a-time reads; stale -> `*_history.md`) |
| 5 | Semantic recall (`memrag`) | Hybrid vector/FTS fallback across memory & logs |
| 6 | `memory/masters/heavy-<PREFIX>.md` | Bounded ≤3.5 KB snapshot; full history auto-archived |
| 7 | `{repo}/HANDOFF.md` | Bounded ≤3.5 KB executor handoff (`HANDOFF_history.md`) |
| 8 | `{repo}/PROJECT_LOG.md`, `WORKLOG.md` | Append-only chronological audit trail |

## Context Lifecycle Profiles (1M-Native)

| Profile | Window | Checkpoint / Soft Compact | Rotation / Hard Handoff | Typical Role |
|---|---:|---:|---:|---|
| `1m_frontier` (default) | 1,000,000 | 250,000 | 800,000 | Demiurge & flagship project masters |
| `1m_workhorse` | 1,000,000 | 200,000–256,000 | 450,000 | Ephemeral task executors & reviewers |
| `200k_compact` | 200,000 | 120,000 | 185,000 | Compact-window legacy CLIs |

## Core Invariants

1. **Zero amnesia:** Every rotation archives bounded state into `*_history.md` before launching the successor session.
2. **Author never self-approves:** Only an independent reviewer agent marks a task `done` after `VERDICT: PASS`.
3. **Zero leaked secrets:** Credentials live outside repositories and are verified by automated zero-dependency secret scanners.
4. **No zombie resources:** Background daemons require registry entries; GPU sessions run inside locked `try/finally` leases.
5. **Bounded canon, not diaries:** `PRODUCT.md`, `DESIGN.md`, `SECURITY.md` and the `verify` skill stay within 4 KB / 80 lines, read lazily per task, with stale details archived to `*_history.md`; templates live in `templates/`.
