---
name: feedback_logging_hierarchy
description: Which log or memory file gets which event — one canonical destination per event
type: feedback
updated: 2026-01-01
---

# Logging hierarchy

Every kind of change has **one canonical destination**. Do not duplicate the same event across
several logs.

## Levels

1. **Memory leaf** (`memory/{user,feedback,project,ref}_*.md`)
   Recurring knowledge: a durable rule, a project's current state, a stable reference fact.
   Not for one-off notes and not a diary.

2. **Master map** (`CLAUDE.md`)
   The current map: products, hosts, where details live, critical rules.
   Change it by **replacing one line** when a product or host appears/disappears or changes role.
   Never put status counters, process IDs, commit hashes or “today we did X” here.

3. **Project constitution** (`{repo}/CLAUDE.md` or `{repo}/AGENTS.md`)
   Stack, commands, architecture, deploy and test instructions for one repository.
   Update when the architecture or workflow changes.

4. **Project log** (`{repo}/CHANGELOG.md`)
   Append-only chronology of significant actions in that repository: a fix, a deploy, a decision,
   a new pipeline. One entry ≈ one significant action. Format:
   `## YYYY-MM-DD HH:MM — KEY — what was done (agent)`.

5. **Cross-project log**
   A decision that changes two or more projects or the shared setup. Link to it from the affected
   project logs; do not copy the whole text.

6. **Handoff** (`{repo}/HANDOFF.md` or `memory/masters/<project>.md`)
   State needed to continue a long thread: goal, current state, decisions, exact next steps, key
   paths. Replace, do not append. Re-read after a context compaction.

7. **Daily log** (optional, automatic)
   Session-level activity. Agents do not write it by hand; a Stop hook may capture it.

## Decision tree

```
I just made a change. Where does it go?
├─ New durable rule or gotcha?          -> memory/feedback_*.md
├─ Project state changed?               -> memory/project_*.md (replace state)
├─ New stable reference fact?           -> memory/ref_*.md
├─ Product/host appeared or disappeared? -> CLAUDE.md (replace one line)
├─ Ordinary fix, deploy or decision?    -> {repo}/CHANGELOG.md
├─ Affects 2+ projects?                 -> cross-project log + links from project logs
└─ Routine working turn?                -> nothing (optional daily log)
```

## Anti-patterns

- Duplicating one event in three or four logs.
- Writing `CHANGELOG.md` as a diary (“what I did today”); write discrete events.
- Using memory as temporary notes; memory is recurring knowledge.
- Using `CLAUDE.md` as a changelog; it is current state only.
- Appending to a `project_*.md` forever; replace the state and keep chronology elsewhere.
