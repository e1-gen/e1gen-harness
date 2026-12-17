---
name: agent-memory-audit
description: Audit and repair a bloated multi-agent memory/instruction system (CLAUDE.md, AGENTS.md, MEMORY.md index, memory leaf files, daily/project logs) without deleting or losing anything. Use when instruction files keep growing, agents dump status/changelogs into always-loaded files, memory has junk or duplicate writers, or several agents (Claude Code, Codex, opencode, others) should share one memory.
---

# Agent memory audit & lossless repair

Works for any harness where agents read instruction files at startup (Claude Code `CLAUDE.md` + auto-memory `MEMORY.md`, Codex/opencode `AGENTS.md`, etc.).

**The one principle:** nothing is deleted and nothing is paraphrased away. You only (a) stop the processes that produce junk, (b) MOVE text verbatim from always-loaded files into on-demand files, (c) prove with a script that every original line still exists somewhere. The owner's rules were earned through painful failures; losing one is worse than a big file.

Work in three phases. Finish and verify each phase before the next. Report to the owner after Phase 0 and ask before Phase 1 if you are not explicitly authorized.

---

## Hard rules (read twice)

1. **Never delete** a file, line, container, branch or backup. Superseded → mark it and link to the current canon.
2. **Never paraphrase moved text.** Cut/paste only. Summaries may be ADDED, never replace the original.
3. **Before changing any file: back it up** (git commit, or `cp -p file file.bak.YYYYMMDD`, or a copy in an `archive/` folder that is in git).
4. **Before writing, re-check the file did not change** since you read it (other agent sessions write concurrently). Compare a sha256; if it changed, re-read and redo, never overwrite blindly.
5. **Rules stay active.** Any "never / always / do not / owner decided" sentence stays in an always-loaded or routed file, even if it sits inside an old dated paragraph. Lift it into a "Rules" section; keep the original paragraph in history too.
6. **Do not kill processes or stop services** without owner confirmation. Change what they WRITE instead (smallest code change, keep a `.bak`).
7. **Never print secrets.** If you find a hardcoded token/key in a script, report the file path only.
8. Long command output → write to a file, read it in parts.

---

## Phase 0 — Audit (read-only)

Collect facts into one report. Do not change anything yet.

### 0.1 What is loaded into EVERY session (the expensive part)
List with sizes (`wc -c`, `wc -l`):
- global instructions: `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.config/opencode/AGENTS.md`, any other agent's global rules file;
- workspace/master file(s): `CLAUDE.md` / `AGENTS.md` in the home/workspace root; check if one is a symlink (`readlink -f`);
- memory index: e.g. `~/.claude/projects/<project>/memory/MEMORY.md` (Claude loads only its first **200 lines / 25 KB**).

Split each big file by headings and size each section:
```bash
awk '/^## /{if(h)print n"\t"h; h=$0; n=0} {n+=length($0)+1} END{print n"\t"h}' FILE
```
Look for: sections whose content does not match their heading; dated status paragraphs ("2026-09-25: job X RUNNING pid …"), SHA lists, counters, "pending/queued" — that is a **changelog inside a map**.

### 0.2 On-demand memory (cheap until opened, but must be findable)
```bash
M=<memory dir>
ls $M | wc -l; du -sh $M $M/.git 2>/dev/null
for f in $M/*.md; do echo "$(grep -c -E '20[0-9]{2}-[01][0-9]-[0-3][0-9]' $f) $(wc -c <$f) $(basename $f)"; done | sort -rn | head -30   # dated-line density = journal smell
for f in $M/*.md; do head -1 $f | grep -q '^---$' || echo "no frontmatter: $f"; done
```
Orphans = files not referenced from the index (and not from any catalog file):
```bash
ls $M/*.md | xargs -n1 basename | sed 's/\.md$//' | sort > /tmp/all
grep -oh '[A-Za-z0-9_.-]*\.md' $M/MEMORY.md | sed 's/\.md$//' | sort -u > /tmp/routed
comm -23 /tmp/all /tmp/routed      # unreachable except by grep
```

### 0.3 Who writes (find the junk sources — the real cause)
- If memory is a git repo: `git -C $M log --since=30.days --name-only --format= | sort | uniq -c | sort -rn | head` → a file with hundreds of commits is an **automatic writer**.
- `crontab -l` on EVERY machine that holds a replica (memory is often synced to a second server — check there too), `systemctl --user list-timers`, `systemctl list-timers`.
- Hooks: `~/.claude/settings.json` → `hooks` (e.g. Stop hook writing daily logs). Read the scripts they call.
- Grep for scripts that write to the master: `grep -rl '<path to master file>' ~/bin ~/.claude/scripts <ops dirs>`.
- Live agent sessions: `ps aux | grep -E 'claude|codex|opencode'`, `tmux ls` (these are concurrent writers; do not kill them).
- Typical junk producers:
  - cron that rewrites a file every N minutes although only a timestamp changed → git noise;
  - log hook that writes an error/placeholder line as if it were a summary;
  - health checks that alert on a normal race (e.g. "replica behind remote" between syncs);
  - agents told "update the master file" that append a paragraph per action instead of replacing one row.

### 0.4 Check existing policy
Look for an existing canon (memory schema doc, logging hierarchy, budget config). Often the right architecture exists and only enforcement is missing. Note contradictions between the canon and reality.

### 0.5 Report
Write the audit (numbers, causes, plan) to the owner's cross-project log, commit, push. Then ask for approval if needed.

---

## Phase 1 — Stop the junk at the source

For each writer found in 0.3, make the smallest change, keep `.bak`:
- **Timestamp-only rewrites:** compare the new content without the timestamp line to the current file; if equal, skip the write.
- **Placeholder lines in logs:** send failure notices to stderr, keep the failed input in a pending file/queue for later retry; never write them as log content.
- **False alarms:** alert only on real failure (e.g. local commits not pushed: `git merge-base --is-ancestor HEAD origin/main`), not on "behind remote".
- **Budget enforcement (warn-only):** add an hourly checker (see script A) to the existing health cron. It must never edit files; it alerts once on ok→over and once on recovery.
- **Version the always-loaded files** if they are not in git (copy them into the memory repo per host on each sync: `workspace/<hostname>/…`).
- **Put the rule where the writers read it:** at the top of the master file, 3 lines: what belongs here, where job status goes (project log), "change = replace the row, not add a paragraph", the size budget.

Verify each fix (run the script once, check its output/state file), commit, push, log.

---

## Phase 2 — Recompose the master file (lossless)

1. Snapshot: copy the master verbatim into `archive/<name>/YYYY-MM-DD-before-recompose.md` (in git). Record its sha256.
2. Classify every block: **keep** (navigation, one row per product/host, critical rules, routes) vs **move** (dated status paragraphs, job/batch/SHA details, long host rows).
3. Move blocks verbatim into `project_<name>_history.md` files with a header:
   `> Moved verbatim from <master> on YYYY-MM-DD. Full original: archive/…, sha256 … . Historical state, not live.`
4. Long table rows: keep a one-line row (role + hard limits + pointer); put the full old row in history.
5. Lift active owner rules found inside moved blocks into the project's main memory file under "Active owner rules" (keep the original text in history too).
6. Write the new master with a race check (sha256 of the file must still equal the snapshot sha, else abort without replacing).
7. Run the lossless check (script B) with ORIG = snapshot and the new master + all history files as targets. Every non-blank original line must be found. Only intentionally dropped lines (e.g. a wrong heading) may be missing; list them in the log.
8. One shared memory for several agents: make other agents' entry file a **symlink to the master** (e.g. `AGENTS.md -> CLAUDE.md`) after archiving its old content; add a pointer to the master in each agent's GLOBAL instructions (Codex, for example, does not load workspace-root files when it runs inside a git repo).

---

## Phase 3 — Leaf files (one by one, lossless)

Target: each leaf = current state + active rules (review above ~12 KB). Only files that are **journals** get split:
- `project_X.md` keeps frontmatter, purpose, current architecture/paths, all rules/gotchas, open items, next steps, and a final pointer `Chronology: project_X_history.md`.
- Dated chronology moves verbatim to `project_X_history.md` (append if it exists), original order.
- Reference and rule files (`ref_*`, `feedback_*`, runbooks, open bug lists) usually stay whole. Only clearly superseded items (e.g. bugs fixed long ago) may move. Never move a rule.
- Run script B for every split. `LOSSLESS OK` or revert.
- Add frontmatter where missing (name, one-line description, type). Route orphans in the index under a fitting trigger/section. Respect any protection on the index file (some setups have a guard that restores a canonical copy — update the canonical copy too, in the documented order).
- Parallelize with sub-agents only on disjoint file sets; they must not commit; you verify and commit.

Finally: re-run the Phase 0 measurements, write before/after numbers to the log, commit and push every repo you touched, and list stale/contradictory facts you noticed for the owner (do not "fix" facts you cannot verify).

---

## Budgets (and why)

Always-loaded files are paid on every turn and dilute the model's attention on rules; on-demand files cost nothing until opened. Hard vendor limits: Claude auto-memory index — first 200 lines / 25 KB; Codex project instructions — 32 KiB combined (rest silently dropped). Reasonable soft targets: master 12 KB, index 12 KB/200 lines, global user file 3 KB, other global agent files 4–8 KB, per-repo instruction files 16 KB, memory leaf 12 KB (review, not a hard cap). Budgets warn; humans decide.

---

## Script A — warn-only budget check

```python
#!/usr/bin/env python3
# Warn when always-loaded files exceed budget. Never edits anything.
import json, sys
from pathlib import Path
H = Path.home()
BUDGETS = {  # path: (max_bytes, max_lines or None) — adjust to your harness
    H/'CLAUDE.md': (12000, None), H/'AGENTS.md': (12000, None),
    H/'.claude/CLAUDE.md': (3000, None), H/'.codex/AGENTS.md': (4000, None),
    # H/'.claude/projects/<project>/memory/MEMORY.md': (12000, 200),
}
over, seen = [], set()
for p, (mb, ml) in BUDGETS.items():
    if not p.exists() or p.resolve() in seen: continue
    seen.add(p.resolve()); b = p.read_bytes(); n = b.count(b'\n')
    if len(b) > mb or (ml and n > ml): over.append((str(p), len(b), n, mb, ml))
print(json.dumps({'status': 'over' if over else 'ok', 'over': over}, ensure_ascii=False))
# hook your alert here (only on state change), exit 0 always
```

## Script B — lossless split verification

```python
#!/usr/bin/env python3
"""verify_split.py ORIG TARGET [TARGET...] — every non-blank ORIG line must exist verbatim in a TARGET."""
import sys
from pathlib import Path
orig = Path(sys.argv[1]).read_text().splitlines()
pool = set()
for p in sys.argv[2:]:
    if Path(p).exists(): pool |= set(Path(p).read_text().splitlines())
missing = [(i + 1, l) for i, l in enumerate(orig) if l.strip() and l not in pool]
for i, l in missing[:20]: print(f'MISSING line {i}: {l[:120]}')
print('LOSSLESS OK' if not missing else f'{len(missing)} lines missing')
sys.exit(1 if missing else 0)
```

## Done checklist
- [ ] Audit numbers + causes logged and pushed
- [ ] Every junk writer fixed at the source (`.bak` kept), verified by one run
- [ ] Warn-only budget check scheduled
- [ ] Master snapshot archived; new master within budget; script B passed
- [ ] Active owner rules lifted into routed files
- [ ] One entry point for all agents (symlink + global pointers)
- [ ] Leaves split only where they are journals; script B passed for each
- [ ] Orphans routed, frontmatter added, index protection respected
- [ ] Before/after numbers and stale-fact list reported; all repos pushed
