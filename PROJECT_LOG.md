# Project Log

## 2026-12-26 19:16 — OPS — portable incident alert router and closed-loop CVE watch (agent)

- Added `agent_harness/ops/alert_router.py`: journal/HTTP/disk/backup checks,
  dedup, one-message batching per recipient, `--resolve` stale closure, secret
  scrubbing, config/env-driven recipients and thresholds.
- Added `agent_harness/ops/cve_watch.py`: lock/manifest scan, OSV.dev cache,
  `first_seen_at`, 24h reminders, deduplicated task hook for CRITICAL and
  patched HIGH in active repos, 24h/72h escalation thresholds.
- Added shared `agent_harness/ops/common.py`, CLI entry points, tests, and
  `docs/INCIDENT_LOOP.md`; verified with full pytest, `scripts/doc_budget.py`,
  and the cold-audit guard.

## 2026-12-26 19:22 — OPS — keyed alert resolve and journal event suppression (agent)

- `alert_router --resolve [KEY]` now closes stale journal alerts by default or
  one explicit alert key, suppressing its journal event until a newer event
  timestamp appears; docs and regression tests updated.
