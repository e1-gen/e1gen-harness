# Scout Pattern: Context-Preserving Reconnaissance

## Overview

In multi-agent systems, frontier models (such as Claude 3.5 Sonnet or GPT-4o) frequently exhaust their context windows by reading large log files, database dumps, or multi-thousand line files. 

The **Scout Pattern** decouples reconnaissance from deep reasoning:
1. **Delegation**: Large reading tasks are routed to high-speed, cost-efficient scout models (e.g. Flash / Mini) or local targeted text indexing.
2. **Verified Citations**: The scout returns structured evidence records containing exact file paths, line ranges, and verified quotes.
3. **Citation Verification**: The harness automatically checks if the claimed quote exists within ±5 lines of the specified position in the physical file before passing it to the reasoning agent.

## Architecture

```
Frontier Agent (Reasoning)
        │
        ├── Needs info from 5MB log/codebase
        ▼
   Scout Hint Hook (PreToolUse)
        │ ── "File > 40KB: Use scout search"
        ▼
   Scout Engine (Targeted Extraction)
        │
        ├── Scans file with bounded context windows (±3 lines)
        ├── Verifies line ranges and string fidelity
        ▼
Frontier Agent receives ~500 tokens of verified evidence instead of 100,000 tokens!
```

## CLI Usage

```bash
# Search for targeted evidence
agent-harness scout server.log --query "ConnectionRefused" --context 3

# Verify a quoted claim against the codebase
agent-harness scout src/auth.py --verify-quote "jwt.decode(token, verify=False)" --line 45
```
