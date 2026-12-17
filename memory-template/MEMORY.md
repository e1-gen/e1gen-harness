# Memory index

Canonical short index for all agents. One line per leaf. Details live in the leaf, not here.
Keep this file under ~10 KB.

## Read order

1. `CLAUDE.md` — master map.
2. `{repo}/CLAUDE.md` or `{repo}/AGENTS.md` — project constitution, if it exists.
3. The leaves below that match the task.
4. Target code/config last.

No route? `rg -l -i '<topic>' ~/.claude/projects/*/memory/*.md`.

## Rules and preferences

- [User profile](user_profile.md) — owner role, language, communication style.
- [Logging hierarchy](feedback_logging_hierarchy.md) — what goes to memory, project logs and handoff.
- [Example rule](feedback_example_rule.md) — a durable behavioural rule with a verification step.

## Projects

- [Example project](project_example.md) — current state of an example project.

## Reference

- [Example setup](ref_example_setup.md) — repository, machine and secret-file conventions.

## Adding a leaf

1. Pick the prefix and `type`: `user`, `feedback`, `project` or `reference`.
2. Create `<prefix>_<topic>.md` with frontmatter (`name`, `description`, `type`, `updated`).
3. Add one route line to this index.
4. Keep it under 12 KB; move chronology to `{repo}/CHANGELOG.md` or a `*_history.md` file.
