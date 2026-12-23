# Context Budget & 1M-Window Lifecycle

Modern frontier and workhorse models provide **1,000,000-token context windows**, yet unbounded context growth still degrades reasoning accuracy, latency, and cache efficiency. `e1gen-harness` manages context proactively through named profiles in `ContextGuard` (`agent_harness/guards/context_guard.py`):

| Profile | Context Window | Checkpoint / Soft Compaction | Rotation / Hard Handoff | Intended Agents |
|---|---:|---:|---:|---|
| `1m_frontier` (default) | `1,000,000` | `250,000` | `800,000` | Demiurge & flagship project masters |
| `1m_workhorse` | `1,000,000` | `200,000–256,000` | `450,000` | Ephemeral task executors & independent reviewers |
| `200k_compact` | `200,000` | `120,000` | `185,000` | Compact-window legacy CLIs |

## Always-Loaded Budget Invariants

- Always-loaded instruction files (`CLAUDE.md`, `MEMORY.md`, `{repo}/AGENTS.md`) remain compact so every fresh session starts with >98% free context headroom.
- Master snapshots (`heavy-<PREFIX>.md`) and executor snapshots (`HANDOFF.md`) are capped at **3,500 characters**, with full history automatically archived into `*_history.md` upon rotation.
- Large logs and source files (>40 KB) are inspected through **Scout Reconnaissance** (`agent-harness scout`) rather than raw full-file reads, saving ~95% of prompt tokens.

## Usage

```bash
# Default 1M frontier profile
agent-harness budget 300000
agent-harness budget 850000

# 1M workhorse profile
agent-harness budget 220000 --profile 1m_workhorse

# Legacy 200k compact CLI profile
agent-harness budget 130000 --profile 200k_compact
```
