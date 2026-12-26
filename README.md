# e1gen-harness

**Production Autonomous Multi-Agent Engineering Harness (1M-Context Native · 8-Layer Persistent Memory · Independent QA Gates)**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![Quality Gate: UB-Mode](https://img.shields.io/badge/Quality%20Gate-UB--Mode%20Passed-brightgreen.svg)](docs/UB_MODE.md)

`e1gen-harness` is a lightweight, zero-dependency framework for running autonomous coding and research agents continuously across 20+ production repositories. It solves the real failure modes of long-horizon multi-agent engineering: **context amnesia across compactions and session rotations, runaway token/GPU spend, self-approved broken code, leaked credentials, and zombie background processes**.

---

## Architecture Overview

```text
                      ┌────────────────────────────────────────────────┐
                      │       3-Tier Autonomous Agent Hierarchy        │
                      │  Demiurge (Architect) -> Project Masters       │
                      │    -> Fresh Ephemeral Executors (1/task)       │
                      │    -> Independent QA Reviewer (VERDICT: PASS)  │
                      └───────────────────────┬────────────────────────┘
                                              │
        ┌─────────────────────────────────────┼─────────────────────────────────────┐
        ▼                                     ▼                                     ▼
┌───────────────────────────┐   ┌───────────────────────────────┐   ┌───────────────────────────┐
│ 8-Layer Persistent Memory │   │  1M-Token Context Lifecycle   │   │   Scout Reconnaissance    │
│ 1. Master Map (CLAUDE.md) │   │  - 1M Frontier: 250k ckpt /   │   │  - Bounded Large-File &   │
│ 2. Repo AGENTS.md Rules   │   │    800k zero-amnesia rotation │   │    Log Extraction         │
│ 3. MEMORY.md Router       │   │  - 1M Workhorse: 200-256k     │   │  - Line-Verified Citations│
│ 4. Domain Leaf Cards      │   │    soft compact / 450k rotate │   │    (±5 line verification) │
│ 5. Semantic Recall (RAG)  │   │  - Optional 200k Compact CLI  │   │  - ~95% Context Saved     │
│ 6. Master Notes (<=3.5KB) │   │  - Auto-Archive on Rotation   │   │  - Pre-Tool Size Hints    │
│ 7. Task HANDOFF.md        │   │                               │   │                           │
│ 8. PROJECT_LOG / WORKLOG  │   │                               │   │                           │
└───────────────────────────┘   └───────────────────────────────┘   └───────────────────────────┘
        │                                     │                                     │
        └─────────────────────────────────────┼─────────────────────────────────────┘
                                              ▼
                      ┌────────────────────────────────────────────────┐
                      │   Deterministic Quality, QA & Security Gates   │
                      │  - Independent Reviewer Gate (Author != QA)    │
                      │  - UB-Mode: TDD + AST CC <= 10 + 0 Secrets     │
                      │  - Zero-Leak Secret Scanner (0 Dependencies)   │
                      │  - Daemon Registry & GPU Lease Teardown Guards │
                      └────────────────────────────────────────────────┘
```

---

## Key Capabilities

### 1. Custom 8-Layer Persistent Memory Architecture
Prevents context loss across long-horizon runs, soft compactions, and full thread rotations without requiring an external database service:
1. **Always-Loaded Master Map (`CLAUDE.md` / `AGENTS.md`)** — hard size-budgeted topology of products, hosts, and global invariants.
2. **Repo-Local Rules (`{repo}/AGENTS.md`)** — per-project contracts, commands, and safety boundaries.
3. **Canonical Router (`MEMORY.md`)** — single-line index pointing to leaf cards.
4. **Domain Leaf Cards (`project_*.md`, `feedback_*.md`, `ref_*.md`) + Canonical Project Docs** — loaded on demand, never bloating the prompt. Per-repository canon (`docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`) and `.claude/skills/verify/SKILL.md` live here as **state, not a diary**: hard-capped at **<= 4096 bytes / <= 80 lines**, stale details archived to `docs/*_history.md` (never read by default), read lazily one at a time, and never copy-pasted into `MEMORY.md`/`HANDOFF.md` (one-line link only).
5. **Semantic Recall (`memrag`)** — hybrid vector + full-text search across memory cards and project logs when no direct route exists.
6. **Per-Master Bounded State (`masters/heavy-<PROJECT>.md` ≤ 3.5 KB)** — live operational snapshot auto-archived into `masters/history/*_history.md` on rotation.
7. **Per-Task Executor Snapshot (`{repo}/HANDOFF.md` ≤ 3.5 KB)** — structured goal, decisions, blockers, and verification receipts (`HANDOFF_history.md`).
8. **Chronological Audit Trail (`{repo}/PROJECT_LOG.md` + cross-project `WORKLOG.md`)** — append-only, git-backed durability across machines.

### 2. 1M-Token Context Lifecycle & Window Profiles
Replaces brittle 200k hard ceilings with declarative per-model profiles (`ContextGuard.from_profile(...)`):
- **`1m_frontier` (default — 1,000,000 window):** Periodic state checkpointing at **250k tokens**, seamless zero-amnesia thread rotation at **800k tokens** with automatic archival of bounded notes.
- **`1m_workhorse` (1,000,000 window):** Proactive soft compaction at **200k–256k tokens** (retaining recent context + pre-compaction notes), rotation at **450k tokens**.
- **`200k_compact` (optional legacy profile):** `120k` save / `185k` hard handoff for compact-window CLIs.

### 3. 3-Tier Autonomous Hierarchy & Independent QA Gate
- **Demiurge (Cross-Project Architect):** Coordinates autonomous project masters, budgets, and cross-repo decisions.
- **Project Masters:** Own each repository's backlog, write acceptance criteria, and dispatch isolated workers.
- **Fresh Ephemeral Executors:** One clean session per task — never inheriting stale state from unrelated work.
- **Independent Reviewer Gate (`Author != QA`):** Authors **never** mark their own work `done`. A separate reviewer model runs deterministic checks (`ub-mode` AST bounds/secrets plus optional duplication/mutation gates, E2E/contract verification) and only marks `done` after an evidence-backed `VERDICT: PASS`.

### 4. Multi-Tier 1M Model Rotation Policy
- **Frontier (`1M` window, `800k` safe budget):** Architecture, planning, high-ambiguity debugging (`gemini-4-hydrogen`, `gemini-4-neon`).
- **Workhorse (`1M` window, `450k` safe budget):** High-throughput coding, refactoring, and test execution (`deepseek-v4.1-flash`, `muse-ember-1.1`).
- **Independent Reviewer (`1M` window):** Dedicated verification and code-audit model (`mimo-v2.6-flash`).
- **Scout (`1M` window):** Fast log reconnaissance, targeted extraction, and line-verified citations (`±5` lines, saving ~95% of context).

### 5. Front-Loaded Intake, Budget Caps & Anti-False-Pause Guards
- **Front-Loaded Intake:** if a task is vague or has no budget, ask one short packet **before starting** (Goal + Definition of Done + budget cap `approved_budget_usd` + constraints), record it in the task description, then execute to completion without intermediate "should I?" pauses.
- **`approved_budget_usd`:** canonical marker in the task description (for example `approved_budget_usd: 0` or `approved_budget_usd: 1.00`). Inside this cap, agents do not re-ask permission to start, run `$0` checks or fix their own mistakes.
- **Stop triggers only:** money or paid runs beyond the cap, deletion, external contact, irreversible production steps, changing owner-assigned models/presets, or a new top-level goal.
- **Anti-false-pause:** a `$0` fix, test or retry inside an already approved goal is never a reason to stop; a false pause is automatically reversed by the pusher loop (up to 2 attempts, with a log entry) and the agent continues.

### 6. Deterministic Quality & Security Gates
- **UB-Mode Discipline:** *First Make it Work* (TDD, 100% green tests) → *Then Make it Right* (AST-checked function length ≤ 100 lines and cyclomatic complexity ≤ 10; duplication and mutation are separate optional gates) → *Follow Practice* (zero secret leaks, clean diffs).
- **Verify Skill:** `.claude/skills/verify/SKILL.md` (template in `templates/verify/SKILL.md`) runs the fast end-to-end pre-review check — targeted tests, quality gate, launch/UI/diff/secrets — without the heavy full suite.
- **Zero-Dependency Secret Guard:** Catches API keys, JWTs, private keys, and cloud tokens before commits or public exports.
- **Operational Safety Guards:** Declarative daemon/cron registry and lock-gated GPU session leases with guaranteed `finally` teardown.

---

## Installation & Quickstart

```bash
git clone https://github.com/e1-gen/e1gen-harness.git
cd e1gen-harness
pip install -e .
```

Self-contained Linux / macOS / WSL2 setup:

```bash
./install.sh
```

---

## CLI Reference

```bash
# 1. Initialize shared memory router
agent-harness init --path ~/.agent-memory

# 2. Audit memory links & environment health
agent-harness doctor --memory-dir ~/.agent-memory

# 3. Check 1M-context budget (profiles: 1m_frontier [default], 1m_workhorse, 200k_compact)
agent-harness budget 300000                          # exit 1 (250k checkpoint reached)
agent-harness budget 850000                          # exit 2 (800k rotation triggered)
agent-harness budget 220000 --profile 1m_workhorse   # exit 1 (200k soft compaction)

# 4. Targeted Scout reconnaissance & ±5-line citation verification
agent-harness scout /var/log/app.log --query "ConnectionTimeout" --context 3
agent-harness scout src/auth.py --verify-quote "jwt.decode(token)" --line 42

# 5. Zero-leak secret scan
agent-harness guard .

# 6. Model tier recommendation (frontier / workhorse / reviewer / scout)
agent-harness rotate "independent QA code review"
agent-harness rotate "design distributed index" --tokens 400000

# 7. Run UB-Mode quality gate
agent-harness quality --root .
```

---

## Directory Structure

```text
e1gen-harness/
├── agent_harness/              # Core Python package (zero external runtime dependencies)
│   ├── cli.py                  # Unified CLI entry point
│   ├── guards/                 # 1M/200k ContextGuard profiles, SecretGuard, BudgetGuard
│   ├── memory/                 # Memory router, git sync engine, bounded HANDOFF manager
│   ├── policies/               # 1M-context multi-tier model catalog & rotation policy
│   ├── quality/                # UB-Mode quality gate runner
│   ├── scout/                  # Scout reconnaissance & line-verified citation engine
│   └── ops/                    # Incident alert router & closed-loop CVE watcher
├── bb/                         # Multi-agent orchestrator instructions & presets
├── config/                     # Agent configurations & reusable skills
├── docs/                       # Architecture, context budget, hooks & QA docs
├── memory-template/            # Production template for the 8-layer memory tree
├── templates/                  # Canonical PRODUCT/DESIGN/SECURITY + verify skill (<=4 KB, <=80 lines)
├── scripts/                    # Config merge & rendering helpers + doc_budget.py
├── tests/                      # Automated unit test suite
├── install.sh                  # Idempotent installer
└── pyproject.toml              # Build configuration
```

---

## Trajectory Eval & Silent Improvement Loop

- `ops/harness_eval.py` runs five isolated-worktree tasks in modes A (bare), B (one lazily
  routed canonical MD + verify + tool guard) and C (all four MD together), then writes a
  six-stage BEFORE -> AFTER table and local `state/harness_eval_report.md` (use `--fake` for
  deterministic offline tests, `--workers N` for real model runs).
- `ops/harness_improve.py` silently turns real trace/token leaks into regression cases in
  `ops/harness_eval_cases.jsonl`; `--dry-run` writes nothing, `--apply` refreshes local
  `state/harness_audit.md`; acceptance requires an independent PASS plus strictly better eval
  metrics, otherwise revert. Ablation tests whether old MD rules can be removed safely.
- Protocol: [docs/HARNESS_IMPROVEMENT_LOOP.md](docs/HARNESS_IMPROVEMENT_LOOP.md).

## Incident Loop: Alert Router & CVE Watch

- `agent_harness/ops/alert_router.py` reads blocked/deduped journals, probes
  configured sites, checks disk/backups, deduplicates, batches alerts and
  escalations per recipient in one message per `--once`; `--resolve` closes
  stale journal alerts and `--resolve KEY` closes a specific alert. Secrets are
  scrubbed from `safe_excerpt`.
- `agent_harness/ops/cve_watch.py` scans lockfiles via OSV.dev, tracks
  `first_seen_at`, reminds every 24h while active, fires a deduplicated task
  hook for CRITICAL and patched HIGH in active repos, and escalates CRITICAL
  older than 24h or patched HIGH older than 72h.
- Recipients, sites, roots, hooks and thresholds come from JSON config and
  environment variables; both modules are portable CLIs
  (`agent-harness alerts`, `agent-harness cve-watch`, or `python3 -m`).
- Details: [docs/INCIDENT_LOOP.md](docs/INCIDENT_LOOP.md).

## Testing

```bash
python3 -m unittest discover -s tests -v
python3 scripts/doc_budget.py   # <= 4096 bytes / <= 80 lines for canonical templates
agent-harness guard .           # zero-leak secret scan
python3 -m agent_harness.ops.alert_router --dry-run --config router.json
python3 -m agent_harness.ops.cve_watch --dry --json --root ./project --config watch.json
```

---

## License

Licensed under the [MIT License](LICENSE).
