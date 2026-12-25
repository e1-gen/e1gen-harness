---
name: verify
description: >
  Fast end-to-end self-check before handing a task to an independent reviewer.
  Targeted tests, quality gate, launch/UI/diff/secrets — without the heavy full suite.
---

# verify — fast end-to-end run before review

Goal: prove the change works and nothing regressed **before** handing it to the independent
reviewer. Work in an isolated worktree; never touch live checkouts or production.
Do not run the full heavy test suite on a constrained host — run targeted tests.

## 1. Tests (targeted)
```bash
python3 -m pytest tests/test_<affected>.py -q
# or: python3 -m unittest tests.test_<affected> -v
```
New code is covered; fix failures before review, no `skip`/`xfail` placeholders.

## 2. Quality gate (UB-Mode)
```bash
agent-harness quality --root .
```
Expected: pass; AST function length <= 100 lines, cyclomatic complexity <= 10, zero secrets.
The built-in gate runs `python3 -m unittest discover -s tests` (or a custom test command) and
does not check duplication or mutation; those are separate optional gates. When enabled,
mutation testing on changed files must kill survivors (`0 survived`), otherwise add tests.

## 3. Launch / UI (if touched)
- App/CLI starts cleanly with no errors or warnings in the log.
- UI: full **1440** and **390** screenshots; `0` console errors and failed requests; no horizontal
  scroll; Strict CSP without `unsafe-inline`/`unsafe-eval`; loading/empty/error/success states.
- Public links/CTAs work; no placeholders or demo data in production.

## 4. Diff and hygiene
```bash
git diff --check
git status --short
```
- Only intended files are committed; metrics, build output, logs and temp files stay untracked.
- Secrets: never print/commit key values; run `agent-harness guard .` — `0` findings.
- Add one task-keyed log entry with timezone and verification results.

## 5. Handoff
- Commit and push the branch (no credentials in remote URL); verify acceptance criteria.
- Comment on the task: branch, SHA, checks and results; keep it `in_progress` for code changes.
- Report to the master that the code is ready for review; the independent reviewer decides `done`.
