# bb automation: presets, masters and a pusher

This document describes the pattern used by the template. The generic instruction files live in
`bb/`; the board-specific scripts are intentionally not included.

## Presets

A preset is a named bundle: provider, model, reasoning level, permission mode and instructions.
Executors are started from a preset, so the same task always runs with the same rules.

- Create presets with `bb tasks preset create ... --instructions "$(cat bb/preset_instructions.md)"`.
- Keep a `presets.json` in your automation repository and sync it with `bb/sync_presets.py`.
- Presets created by the script are recorded in `presets.state.json`; hand-made presets with the
  same name are left alone unless you pass `--adopt`.
- Review presets are useful too: one preset per reviewer model with instructions telling it to
  inspect only the task diff and never change code.

## Master threads

One pinned master thread per board project. The master:

- reads its project review task and the repository log;
- dispatches tasks with `bb tasks dispatch`, then reparents the executor under itself
  (`bb thread update <id> --parent-thread $BB_THREAD_ID`);
- accepts results, closes verified tasks, dispatches the next one;
- reports to the owner only decisions, failures and questions;
- saves state to `memory/masters/<projectId>.md` when the context guard asks, and re-reads it after
  compaction.

Spawn a master with:

```bash
bb thread spawn --project <project-id> --provider claude-code \
  --model <model-id> --reasoning-level medium --permission-mode full \
  --title "<PREFIX> · master" --prompt-file bb/master_instructions.md
```

Replace `{name}` and `{prefix}` in the instructions when spawning, or keep a small shell wrapper
that does the substitution.

## Master of masters

A senior thread can coordinate several masters. It does not dispatch executors and does not change
code; it passes the owner's instructions to the right master and collects reports. Use
`bb/demiurge_instructions.md` as the prompt.

## Pusher (optional)

A pusher is a cron job that wakes an idle master:

1. Find projects with open tasks and no executor in `working` state.
2. Pick at most one master per run; do not poke the same master more often than every few hours.
3. Send it a message starting with `[pusher]` that lists the open task keys and says: check the
   result of in-progress tasks, restart unfinished ones, take the next task that does not need the
   owner, and ask the owner only for the “Stop” decisions.
4. Respect safety limits: do not wake anyone when the machine is low on memory or disk, or when
   too many threads are already active.
5. Keep a state file so a restart does not double-poke, and log every run.

The original implementation is coupled to a particular board schema and notification routing, so it
is not copied here. The pattern above is enough to build one after your board settles.

## Dispatch loop

```
task todo/backlog
   -> master writes acceptance criteria
   -> bb tasks dispatch (preset)
   -> executor works, logs, comments, pushes
   -> code changed? -> reviewer preset -> reviewer sets done or returns it
   -> master closes, archives executor threads, takes the next task
```

The owner should only see:

- decisions that need money, deletion, external contact, an irreversible production step or an
  owner-only action;
- failures that the master cannot fix;
- a periodic summary if the master of masters is used.
