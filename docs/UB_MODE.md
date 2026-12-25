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

1. **Test Gate**: Executes `python3 -m unittest discover -s tests` by default (the Python API
   `UBModeQualityGate.run_tests(test_cmd=...)` accepts pytest or another command). Must be green.
2. **Security Gate**: Runs credential/PII pattern scanning over text files; binary files and
   files larger than 4 MB are skipped. 0 secrets allowed.
3. **Complexity Gate**: Parses every non-test Python file with stdlib `ast` and checks real
   function length (from `def` line through last body line, <= 100 lines) and cyclomatic
   complexity (<= 10: if/for/while/except/IfExp branches, boolean operands beyond the first,
   comprehension generators and filters, match cases; nested function bodies are scored
   separately).

It does **not** check duplication, mutation testing, type annotations, or runtime coverage;
those belong to separate optional tools. Tests are run only when a `tests/` directory exists.

```bash
agent-harness quality --root .
```
