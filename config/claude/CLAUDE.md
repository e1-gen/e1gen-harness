# Global agent rules

This file is loaded by Claude Code in every session on this machine.

## Startup read (before the first task)

1. `@HOME@/CLAUDE.md` — master map: products, hosts, rules, links.
2. `@MEMORY_DIR@/MEMORY.md` — memory index; open only the leaves a task routes to.
3. `@MEMORY_DIR@/feedback_logging_hierarchy.md` — where to write each kind of event.

Do not scan the whole home directory when the map already gives a route. If the route is unknown,
search: `rg -l -i '<topic>' @MEMORY_DIR@/*.md`.

## Shared memory

Claude Code, opencode and bb threads use the same files. There is no per-agent memory.

- `user_*.md` — owner preferences and role.
- `feedback_*.md` — durable rules, gotchas, anti-patterns.
- `project_*.md` — current project state.
- `ref_*.md` — stable reference facts and runbooks.

Update a leaf only with recurring knowledge. Replace state instead of appending a changelog.
Never delete history; mark superseded entries and link to the current canon.

Per-repository canon: `docs/PRODUCT.md` (product), `docs/DESIGN.md` (UI), `docs/SECURITY.md` (auth/API/data/GDPR/secrets), `.claude/skills/verify/SKILL.md` (before QA). Read lazily per task, never all at once; state not diary, <= 4 KB / 80 lines, history in `*_history.md`, no copy-paste into `MEMORY.md`/`HANDOFF.md`.

## Logging

- Significant action in a repository → `{repo}/CHANGELOG.md`, entry
  `## YYYY-MM-DD HH:MM — KEY — what was done (agent)`.
- Durable rule → `feedback_*.md`.
- Project state → `project_*.md` (replace).
- Cross-project decision → the agreed cross-project log.
- Handoff of a long thread → `{repo}/HANDOFF.md` or `memory/masters/<project>.md`.

One event = one canonical destination. Do not duplicate.

## Git

- Pull before every commit (or run `@MEMORY_DIR@/ops/memory-sync.sh`).
- After changes: add, commit, push. Logs are not saved until pushed.
- Remote URLs contain no credentials; use a Git credential helper.
- Read the actual hash after a push, not just the exit status.
- Never use `git reset --hard` as a sync mechanism.

## Critical rules

- Do not delete files, containers, branches, backups or data without explicit owner approval.
- Do not invent facts. Verify, or say “I don't know”.
- Never print or commit secrets; store the path to the secret file.
- Ask the owner before money, external contact, irreversible production changes, or actions only
  the owner can perform (login, key, payment, access).
- Keep always-loaded files small: master ≤ 12 KB, index ≤ 10 KB, one leaf ≤ 12 KB.

## Style

Reply in the owner's language, briefly and concretely. Use absolute dates and one agreed timezone.
Prefer small commits with a “why” in the message.
