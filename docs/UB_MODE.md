# UB-Mode: Engineering Quality Gates

## The Methodology

Inspired by Robert C. Martin's principles and disciplined test-driven engineering, **UB-Mode** enforces a strict three-phase cadence for all automated code changes:

```
  ┌──────────────────────┐
  │  First Make it Work  │  ──> TDD: write failing test, make smallest edit to pass
  └──────────┬───────────┘
             ▼
  ┌──────────────────────┐
  │  Then Make it Right  │  ──> Refactor: eliminate duplication, bound complexity
  └──────────┬───────────┘
             ▼
  ┌──────────────────────┐
  │   Follow Practice    │  ──> Quality Gate: 0 credential leaks, clean diffs, no broken links
  └──────────────────────┘
```

## Quality Gates

The `agent-harness quality` command runs an automated audit before any commit or pull request:

1. **Test Gate**: Executes `pytest` or `unittest`. Must be 100% green.
2. **Security Gate**: Runs regex-based credential scanning across all tracked files. 0 secrets allowed.
3. **Complexity Gate**: Verifies function bounds to prevent unreadable monoliths.

```bash
agent-harness quality --root .
```
