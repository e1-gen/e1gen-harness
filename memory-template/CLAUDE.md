# Master context

This file is loaded into every agent session. Keep it a **map**, not a diary:
one line per product/host, links to details, and the rules that must never be missed.
Target size: ≤ 12 KB. Everything longer belongs in a memory leaf or a project log.

## How to navigate

1. Identify the project or host in the table below.
2. Read `{repo}/CLAUDE.md` or `{repo}/AGENTS.md` if it exists.
3. Open `MEMORY.md` and only the leaves it routes to. Do not read all memory.
4. Read the target code/config last.

If you do not know where a fact lives, search first:

```bash
rg -l -i '<topic>' ~/.claude/projects/*/memory/*.md
```

## Products

| Product | Repository / path | State |
|---|---|---|
| Example product | `~/src/example` | active |
| Example service | `~/src/example-service` | paused |

Replace these rows with your own. One row per product. Status belongs here only as a word
(`active`, `paused`, `retired`); process IDs, counters and commit hashes do not.

## Hosts

| Host | Address | Role / limits |
|---|---|---|
| workstation | local | main development machine |
| build-box | `<hostname or address>` | heavy jobs only |

Keep production credentials out of this file. Store paths to secret files in a `ref_*` leaf.

## Memory — three levels

1. **Master** — this file. Current map. Replace a line when a product/host appears or disappears.
2. **Index** — `MEMORY.md` + leaf files in this directory:
   - `user_*.md` — owner preferences and role;
   - `feedback_*.md` — durable behavioural rules and gotchas;
   - `project_*.md` — current project state;
   - `ref_*.md` — stable reference facts and runbooks.
3. **Per-project** — `{repo}/CLAUDE.md` or `{repo}/AGENTS.md`: project constitution.

Rules:
- Update memory only with **recurring knowledge**, not one-off notes.
- Replace state; do not append a changelog. History goes to `CHANGELOG.md` or `*_history.md`.
- Never delete history. Mark superseded entries and link to the current canon.
- Never store secret values; store the path to the secret file.

## Logging — where to write

| Event | Destination |
|---|---|
| Durable rule, gotcha, anti-pattern | `feedback_*.md` |
| Project state or key decision | `project_*.md` (replace, do not append) |
| Stable reference fact | `ref_*.md` |
| Significant action in a repository | `{repo}/CHANGELOG.md` |
| Cross-project decision | the agreed cross-project log |
| Handoff of a long thread | `{repo}/HANDOFF.md` |
| Routine session activity | automatic daily log, if enabled |

One event = one canonical entry. Do not duplicate the same event across logs.
Read `feedback_logging_hierarchy.md` for the full decision tree.

## Critical rules

- **Do not delete** files, containers, branches, backups or data without explicit owner approval.
- **Do not invent facts.** If you do not know, verify it or say “I don't know”.
- **Secrets:** never print, commit or paste keys. Keep them in a secret file and reference the path.
- **Heavy work** (parsing, embedding, large builds) belongs on a designated worker, not on a
  storage host or a small VPS.
- **External contact** (email, messages to people or organisations) requires owner approval.
- **Production changes** that are irreversible require owner approval.
- **Long jobs** run under a supervisor (systemd or similar) with a log and a restart policy.
- **Always pull before commit; always push after changes.** Logs are not saved until pushed.

## Style

- Answer in the owner's language, briefly and concretely.
- State assumptions and verification results. Do not pad answers with summaries of what you are
  about to do.
- Use absolute dates and times. Pick one timezone for the whole team (UTC is safest).
- Prefer small, ordered commits with a “why” in the message.

## More detail

- `MEMORY.md` — index of all memory leaves.
- `feedback_logging_hierarchy.md` — which log gets which event.
- `ref_example_setup.md` — repository and machine conventions.
- Per-repository canon (lazy, one file per task): `docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`, `.claude/skills/verify/SKILL.md` — state not diary, <= 4 KB / 80 lines each, stale details -> `*_history.md`, templates in `templates/`.
