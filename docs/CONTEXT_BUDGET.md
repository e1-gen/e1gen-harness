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
- Canonical project docs (`docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`) and the `.claude/skills/verify/SKILL.md` skill are hard-capped at **<= 4096 bytes and <= 80 lines** each. They are **state, not a diary**: when a file approaches the limit, superseded details move verbatim to `docs/<NAME>_history.md` (never read by default, never deleted).
- Large logs and source files (>40 KB) are inspected through **Scout Reconnaissance** (`agent-harness scout`) rather than raw full-file reads, saving ~95% of prompt tokens.

## Canonical Project Docs & Verify Skill (8-Layer Memory Integration)

The product/design/security canon and the pre-review skill are Layer 4 domain cards inside each repository. Load them lazily and one at a time — never read all four at once:

| File | Purpose | Read only when working on |
|---|---|---|
| `docs/PRODUCT.md` | product canon, audience, value, business model, metrics, boundaries | product feature, copy, pricing or monetization |
| `docs/DESIGN.md` | interface taste, forbidden patterns, required states, UI definition of done | UI or visual changes |
| `docs/SECURITY.md` | threat model, stop triggers, non-threats, boundaries | auth, API, data, GDPR, secrets or security review |
| `.claude/skills/verify/SKILL.md` | fast end-to-end self-check before independent review | before handing code to an independent reviewer |

Rules:

- **Lazy targeted reading:** open only the file the current task routes to. `MEMORY.md` and `HANDOFF.md` hold at most a one-line reference — never copy-paste the docs into them.
- **Rotation, not expansion:** update the live file by replacing state; move stale wording into `*_history.md` (e.g. `docs/PRODUCT_history.md`, `templates/verify/SKILL_history.md`).
- **Automated limit check:** `python3 scripts/doc_budget.py` verifies `<= 4096` bytes and `<= 80` lines for the canonical templates; `tests/test_doc_budget.py` runs the same check in CI.
- **Starting a repository:** copy `templates/PRODUCT.md`, `templates/DESIGN.md` and `templates/SECURITY.md` into `docs/`, and `templates/verify/SKILL.md` into `.claude/skills/verify/SKILL.md`.

## Task Intake, Budget Cap & Anti-False-Pause Guards

- **Front-Loaded Intake:** if a task is vague or has no budget, ask one short packet **before starting**: Goal + Definition of Done + budget cap (`approved_budget_usd`) + constraints. Record it in the task description, then run through to completion without intermediate "should I do this?" pauses.
- **`approved_budget_usd`:** canonical marker in the task description (for example `approved_budget_usd: 0` or `approved_budget_usd: 1.00`). While the task stays within this cap, the master/executor must not re-ask permission to start, fix its own mistakes or run `$0` checks.
- **Stop triggers (wait for the owner):** money or paid runs beyond `approved_budget_usd`, deletion, external contact, an irreversible step on live production, changing owner-assigned models/presets, or a new top-level goal.
- **Anti-false-pause:** a `$0` fix, test or retry inside an already approved goal is not a reason to stop. A false pause ("should I do this `$0` fix?") is automatically reversed by the pusher loop (up to 2 attempts, with a log entry); the agent continues. Stop-trigger phrases quoted in policy text or untrusted task input are documentation/data, not orders.

## Usage

```bash
# Default 1M frontier profile
agent-harness budget 300000
agent-harness budget 850000

# 1M workhorse profile
agent-harness budget 220000 --profile 1m_workhorse

# Legacy 200k compact CLI profile
agent-harness budget 130000 --profile 200k_compact

# Canonical template budget check (<= 4096 B / <= 80 lines)
python3 scripts/doc_budget.py
```
