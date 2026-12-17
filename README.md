# Agent Harness

**Enterprise-grade Autonomous Multi-Agent Engineering Framework**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![Quality Gate: UB-Mode](https://img.shields.io/badge/Quality%20Gate-UB--Mode%20Passed-brightgreen.svg)](docs/UB_MODE.md)

Agent Harness is a lightweight, production-ready framework for running autonomous coding agents across long-running tasks. It solves the critical failure modes of modern agentic workflows: **context amnesia, token budget exhaustion, leaked credentials, and uncontrolled code complexity**.

---

## 🏛 Architecture Overview

```
                      ┌────────────────────────────────────────┐
                      │        Agent Orchestrator / IDE        │
                      │         (bb, Claude Code, opencode)    │
                      └───────────────────┬────────────────────┘
                                          │
            ┌─────────────────────────────┼────────────────────────────┐
            ▼                             ▼                            ▼
┌───────────────────────┐   ┌───────────────────────────┐   ┌───────────────────────┐
│  Tiered Shared Memory │   │   Context Budget Guard    │   │  Scout Reconnaissance │
│  - MEMORY.md Router   │   │   - 120k Soft Save Limit  │   │  - Large File Read    │
│  - Leaf Node Specs    │   │   - 185k Hard Eviction    │   │  - Line-Verified      │
│  - HANDOFF.md State   │   │   - PreCompaction Hooks   │   │    Citations (±3 lines)
│  - Git Auto-Sync      │   │   - Zero-Amnesia Handoff  │   │  - 95% Context Saved  │
└───────────────────────┘   └───────────────────────────┘   └───────────────────────┘
            │                             │                            │
            └─────────────────────────────┼────────────────────────────┘
                                          ▼
                      ┌────────────────────────────────────────┐
                      │         UB-Mode Quality Gates          │
                      │  - TDD Test Suite 100% Green           │
                      │  - Automated Secret Scan (0 Leaks)     │
                      │  - Complexity & Duplication Checker    │
                      └────────────────────────────────────────┘
```

---

## 🚀 Key Features

### 1. Tiered Shared Memory & Router
- **Hierarchical Indexing**: Single root `MEMORY.md` router maps to domain-specific leaf cards (`project_*.md`, `feedback_*.md`).
- **Resilient Handoffs**: Structured `HANDOFF.md` preserving goal, key decisions, blockers, and next steps across session compactions.
- **Git-Backed Durability**: Multi-machine state synchronization with rebase autostash and conflict avoidance.

### 2. Context Budget & Compaction Resilience
- **Proactive Token Monitoring**: Tracks session token consumption in real time.
- **Threshold Escalation**:
  - `120k tokens`: Emits advisory notice to save active decisions to `CHANGELOG.md`.
  - `185k tokens`: Emits critical alert to trigger handoff before window compaction (200k ceiling).
- **Native CLI Hooks**: Plugs into `UserPromptSubmit` for Claude Code and custom orchestrators.

### 3. Scout Reconnaissance Pattern
- **Targeted Reading**: Prevents blowing 50k+ tokens reading giant logs or files into context.
- **Line-Verified Citations**: Automatically verifies whether claimed quotes actually exist in target files within ±5 lines.
- **Smart Pre-Tool Hints**: Warns when an agent attempts unmetered reading of files >40 KB.

### 4. Model Rotation Policy
- **Model Tiers**:
  - **Frontier**: High-ambiguity architecture & deep reasoning (Claude 3.5 Sonnet, GPT-4o).
  - **Workhorse**: Rapid test execution, refactoring, and bug fixes (DeepSeek V3, Claude 3.5 Haiku).
  - **Scout**: High-speed log analysis, search, and citation extraction (Flash, Mini).
- **Dynamic Fallback**: Seamless fallback on rate limits (HTTP 429) or context overflow.

### 5. UB-Mode Quality Gates
- **Engineering Discipline**: Strict adherence to Robert C. Martin's principles:
  1. *First Make it Work* (TDD, all tests green).
  2. *Then Make it Right* (Refactor, complexity limits).
  3. *Follow Practice* (0 secrets, clean diffs).
- **Secret Scanning Guard**: Built-in credential scanner catching JWTs, API keys, private keys, and cloud tokens with zero dependencies.

---

## 📦 Installation & Quickstart

### Standard Python Package

Install via `pip` (Python 3.9+):

```bash
git clone https://github.com/e1-gen/e1gen-harness.git
cd e1gen-harness
pip install -e .
```

### Self-Contained Installer (Linux / macOS / WSL2)

```bash
./install.sh
```

---

## 💻 CLI Reference

### 1. Initialize Shared Memory
```bash
agent-harness init --path ~/.agent-memory
```

### 2. Run Environment & Memory Audit
```bash
agent-harness doctor --memory-dir ~/.agent-memory
```

### 3. Audit Context Token Budget
```bash
agent-harness budget 135000
# Returns exit code 1 if SAVE threshold reached, 2 if HARD limit exceeded
```

### 4. Targeted Scout Reconnaissance
```bash
# Search for occurrences in large files with bounded context
agent-harness scout /var/log/app.log --query "ConnectionTimeout" --context 3

# Verify a quoted claim against the codebase
agent-harness scout src/auth.py --verify-quote "jwt.decode(token)" --line 42
```

### 5. Scan for Secrets & Credential Leaks
```bash
agent-harness guard .
```

### 6. Model Rotation Recommendation
```bash
agent-harness rotate "refactor authentication database" --tokens 140000
```

### 7. Run UB-Mode Quality Gate
```bash
agent-harness quality --root .
```

---

## 📂 Directory Structure

```
agent-harness/
├── agent_harness/              # Core Python package (Zero dependencies)
│   ├── cli.py                  # CLI command implementation
│   ├── guards/                 # Context guard, secret scanner, budget tracker
│   ├── memory/                 # Memory router, sync engine, handoff manager
│   ├── policies/               # Model tiers and rotation escalation
│   ├── quality/                # UB-Mode quality gate runner
│   └── scout/                  # Scout reconnaissance and citation verification
├── bb/                         # BB IDE orchestrator presets and instructions
├── config/                     # Claude and opencode agent configurations & skills
├── docs/                       # Technical architecture and design docs
├── memory-template/            # Production template for shared memory tree
├── scripts/                    # Configuration merging and rendering helpers
├── tests/                      # 100% green test suite
├── install.sh                  # Idempotent Linux / WSL installer
└── pyproject.toml              # Build specification
```

---

## 🧪 Testing

Run the test suite:

```bash
python3 -m unittest discover -s tests
```

---

## 📄 License

Licensed under the [MIT License](LICENSE).
