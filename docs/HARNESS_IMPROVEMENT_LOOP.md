# HARNESS_IMPROVEMENT_LOOP — silent self-improvement for the agent harness

Local-only loop: **zero messages to chat/Telegram**; audit and regression cases stay on disk.

## Inputs
- `state/harness_trace.jsonl` — compact Pi `tool-guard` trace (15 fields, no bodies/secrets;
  rotation above 20 MB is an optional external job that is not shipped in this repository;
  spill logs under `/tmp/pi-tool-spill` expire after 24 h). The Pi `tool-guard` extension is
  also an optional external component, passed to `ops/harness_eval.py` via `--tool-guard`
  when modes B/C run against a real agent (not needed with `--fake`).
- `state/tokens/tokens.db` — token facts and cache drops (`hit < 50%` on turn >= 3).
- `state/harness_eval_result.json` — output of `ops/harness_eval.py` (A/B/C, 6 stages).

## Loop
1. `python3 ops/harness_improve.py --dry-run` — read-only preview of top leaks, cache-drop
   reasons, candidate regression cases and the acceptance gate; writes nothing.
2. `python3 ops/harness_improve.py --apply` — idempotently appends new cases to
   `ops/harness_eval_cases.jsonl` (hash12 ids, no payload bodies) and refreshes
   `state/harness_audit.md`. Every real leak/failure becomes a regression test.
3. Any harness change (MD rule, tool guard, compaction) passes:
   - `ops/harness_eval.py` A/B/C with the six-stage BEFORE -> AFTER table;
   - an independent `VERDICT: PASS`;
   - `acceptance_gate(before, after, verdict)` accepts only when quality does not drop and at
     least one metric (`tokens`, `cache_drops`, `peak_ctx`, `cycles`) strictly improves;
     otherwise revert.
4. **MD ablation:** periodically test removing an old canonical rule/document; accept only if
   quality does not drop and metrics do not get worse (`evaluate_ablation`).

## Scheduling
If a periodic silent job is enabled, register it in the daemon registry and accept it through
the tripwire check; output stays local, with zero chat notifications. No scheduler is installed
by default.
