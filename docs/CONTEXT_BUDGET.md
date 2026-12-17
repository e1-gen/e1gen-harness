# Context Budget & Compaction Resilience

## The Context Budget Problem

Autonomous coding agents running in long sessions inevitably face context window limits:
- Sudden truncation or compaction destroys working memory, active goals, and uncommitted architectural decisions.
- Unmonitored token accumulation leads to skyrocketing API costs and degraded reasoning fidelity.

## The Two-Tier Threshold Architecture

`agent-harness` enforces two explicit context thresholds:

| Threshold | Default Value | Action |
|-----------|---------------|--------|
| **SAVE**  | 120,000 tokens | Non-blocking hook notification urging agent to record current state to `CHANGELOG.md` and `HANDOFF.md`. |
| **HARD**  | 185,000 tokens | Critical alert requiring immediate state dump before the 200,000 window limit is breached. |
| **LIMIT** | 200,000 tokens | Absolute ceiling before compulsory compaction. |

## Lifecycle Hook Integration

The harness hooks into `UserPromptSubmit` (e.g. Claude Code or custom orchestrators):

```json
{
  "hookSpecificOutput": {
    "hookEventName": "UserPromptSubmit",
    "additionalContext": "[CONTEXT BUDGET NOTICE: 125,400 / 200,000 tokens (~62.7%)]\nApproaching compaction threshold. Please update CHANGELOG.md and save active decisions."
  }
}
```

## CLI Usage

```bash
# Check current context usage against thresholds
agent-harness budget 135000
# Returns exit code 1 (SAVE needed)

agent-harness budget 192000
# Returns exit code 2 (HARD limit exceeded)
```
