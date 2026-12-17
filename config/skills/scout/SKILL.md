---
name: scout
description: >
  Delegate reading large files (>40 KB), logs, search results, or git diffs to a targeted
  scout process that returns precise snippets and verified citations with exact line numbers,
  preventing context window bloat in the primary agent.
---

# Scout: Context-Preserving Reconnaissance

When you need to read logs, large code files (>40 KB), or broad diffs, **do not read the entire file into context**.
Instead, invoke the scout engine or use bounded read operations with offset and limit.

## Rules of Engagement

1. **Threshold**: Files larger than 40 KB must not be dumped into context unconditionally.
2. **Citation Verification**: Every fact extracted must cite `file_path`, `line_start`, and `line_end`.
3. **Escalation**:
   - Level 1: Run `agent-harness scout <file> --query "<keyword>"` for targeted snippets.
   - Level 2: Run `agent-harness scout <file> --verify-quote "<quote>" --line <hint>` to verify quotes.
   - Level 3: Only if targeted scout fails, read bounded slices using line ranges.
