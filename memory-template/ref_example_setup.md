---
name: ref_example_setup
description: Repository, machine and secret-file conventions
type: reference
updated: 2026-01-01
---

# Setup conventions

## Repositories

- One repository per product, cloned under `~/src/<name>`.
- Every repository has `CLAUDE.md` (or `AGENTS.md`) with stack, commands and deploy notes.
- Every repository has `CHANGELOG.md`; entries start with
  `## YYYY-MM-DD HH:MM — KEY — what was done (agent)`.
- Remote URLs are tokenless: `https://github.com/<org>/<repo>.git`.
- Credentials come from a Git credential helper, never from the URL.

## Machines

| Name | Purpose | Limits |
|---|---|---|
| workstation | editing, tests, small jobs | no production data |
| worker | heavy builds, parsing, embedding | not a storage host |

## Secrets

- Store values only in `~/.secrets/<name>` (mode `600`) or an environment file outside the repo.
- Memory and logs store **the path**, never the value.
- The agent may use a key that was provided for its work; do not use another project's key without
  explicit permission.

## Git routine

```bash
git pull --ff-only
# make changes
git add -A && git commit -m "why: what changed"
git push
git log -1 --format='%H %s'
```

The memory repository follows the same rules; `ops/memory-sync.sh` automates them safely.
