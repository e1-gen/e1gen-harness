# Incident Loop: Alert Router and Closed-Loop CVE Watch

Portable, zero-dependency operational modules with configurable recipients and
thresholds (JSON config + environment variables, no built-in private targets):

- `agent_harness/ops/alert_router.py` — journal, HTTP, disk and backup checks.
- `agent_harness/ops/cve_watch.py` — manifest/lock scan via OSV.dev with closed lifecycle.
- `agent_harness/ops/common.py` — atomic JSON writes, time parsing, secret scrubbing.

Both modules expose a CLI via `python3 -m agent_harness.ops.<module>` and the
installed `agent-harness-alerts` / `agent-harness-cve-watch` entry points.

## Alert Router

Inputs: JSONL journals of blocked/deduped alerts (status, class, source, text,
timestamp), optional HTTPS site probes, free disk space on a target path, and a
backup journal containing `{"result": "ok", "kind": "...", "ts": "..."}` rows.

Behavior:

- Polls configured sites over HTTPS; 5xx/unreachable escalates immediately.
- Checks minimum free disk space and backup freshness per configured kind.
- Deduplicates per incident key (default 6h) and escalation separately.
- Batches every due alert and escalation for one recipient into a single message
  per `--once` run.
- `--resolve` reports and closes stale journal alerts older than the freshness
  window and removes them from state. `--resolve KEY` closes one specific
  alert key and suppresses that journal event until a newer event appears.
- `safe_excerpt` scrubs tokens/passwords and truncates all message summaries.
- Config: `--config router.json` or `ALERT_ROUTER_CONFIG`; env overrides include
  `ALERT_ROUTER_RECIPIENTS` (JSON map), `ALERT_ROUTER_SITES` (JSON list),
  `ALERT_ROUTER_ESCALATION_RECIPIENT`, `ALERT_ROUTER_BACKUP_KINDS`,
  `ALERT_ROUTER_STATE_DIR`, `ALERT_ROUTER_SEND_CMD`, and threshold variables
  (`ALERT_ROUTER_DEDUP_SECONDS`, `ALERT_ROUTER_DISK_MIN_FREE_BYTES`, ...).

Example config:

```json
{
  "recipients": {"ops": "team-ops-target"},
  "default_owner": "ops",
  "escalation_recipient": "oncall-target",
  "sites": [{"host": "status.example.org", "owner": "ops"}],
  "backup_kinds": ["database", "files"],
  "disk_path": "/",
  "disk_min_free_bytes": 5368709120,
  "send_command": ["bb", "thread", "tell", "{target}", "--message-file", "-"]
}
```

```bash
python3 -m agent_harness.ops.alert_router --once --config router.json
python3 -m agent_harness.ops.alert_router --dry-run --config router.json
python3 -m agent_harness.ops.alert_router --once --resolve --config router.json
python3 -m agent_harness.ops.alert_router --once --resolve journal:B_prod_data:job.py:failure --config router.json
```

## Closed-Loop CVE Watcher

Scans configured roots for Python/Node lock/manifest files plus Dockerfile/compose
images, queries OSV.dev in batches with a file TTL cache, and skips `.env`,
secret directories, private keys and symlinks.

Closed lifecycle:

- `first_seen_at` is preserved in state while a finding stays active.
- Active findings get a reminder every 24h (configurable `remind_seconds`).
- A deduplicated task hook fires once per finding key for CRITICAL and patched
  HIGH findings in active repositories; hook failures retry on the next run.
- Escalation fires for CRITICAL older than 24h and patched active HIGH older
  than 72h (both thresholds configurable), batched in one message per run.
- Resolved findings leave `active` and are reported/journalled.

The hook receives a JSON payload on stdin with finding identity, repository,
severity, patch info, `first_seen_at`, and `reason`. Configure `roots`,
`recipients`/`repo_owners`, `active_repos` (omit or `null` for all repos),
`task_hook`, `escalation_recipient`, `send_command`, and thresholds in
`CVE_WATCH_CONFIG` or env (`CVE_WATCH_STATE`, `CVE_WATCH_JOURNAL`,
`CVE_WATCH_ROOTS`, `CVE_WATCH_RECIPIENTS`, `CVE_WATCH_TASK_HOOK`, ...).

```bash
python3 -m agent_harness.ops.cve_watch --once --config watch.json
python3 -m agent_harness.ops.cve_watch --dry --json --root ./project --config watch.json
```

State and journals live under the configured state directory and are written
atomically. Run `python3 -m pytest -q tests` and `python3 scripts/doc_budget.py`
to verify the repository.
