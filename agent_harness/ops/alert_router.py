#!/usr/bin/env python3
"""Portable incident alert router with journal, HTTP, disk and backup checks.

Reads blocked/deduped journal records, probes configured sites, checks free
disk space and backup freshness, deduplicates alerts per incident key, and
batches all due alerts and escalations for one recipient into a single message
per ``--once`` run. ``--resolve`` closes stale journal alerts older than the
freshness window, and ``--resolve KEY`` closes one specific alert key
(suppressing that journal event until a newer event appears). Targets,
recipients, thresholds and the delivery command are loaded from JSON config
and environment variables; no private hosts, threads or paths are built in.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_harness.ops import common

DEFAULT_CONFIG = {
    "recipients": {},
    "default_owner": "default",
    "default_recipient": None,
    "escalation_recipient": None,
    "owner_rules": [],
    "sites": [],
    "backup_kinds": [],
    "backup_journal": None,
    "backup_owner": None,
    "disk_path": "/",
    "disk_owner": None,
    "disk_min_free_bytes": 5 * 1024 ** 3,
    "dedup_seconds": 6 * 3600,
    "escalate_after_seconds": 2 * 3600,
    "journal_fresh_seconds": 24 * 3600,
    "backup_max_age_seconds": 2 * 24 * 3600,
    "http_timeout": 5,
    "http_attempts": 2,
    "alert_statuses": ["blocked", "deduped"],
    "alert_classes": ["B_prod_data", "C_security"],
    "backup_event_source": "backup_health.py",
    "action_hints": {},
    "journal_paths": None,
    "state_dir": None,
    "send_command": list(common.DEFAULT_SEND_COMMAND),
}
_NUMERIC_ENV = {
    "ALERT_ROUTER_DEDUP_SECONDS": "dedup_seconds",
    "ALERT_ROUTER_ESCALATE_AFTER_SECONDS": "escalate_after_seconds",
    "ALERT_ROUTER_JOURNAL_FRESH_SECONDS": "journal_fresh_seconds",
    "ALERT_ROUTER_BACKUP_MAX_AGE_SECONDS": "backup_max_age_seconds",
    "ALERT_ROUTER_DISK_MIN_FREE_BYTES": "disk_min_free_bytes",
    "ALERT_ROUTER_HTTP_TIMEOUT": "http_timeout",
    "ALERT_ROUTER_HTTP_ATTEMPTS": "http_attempts",
}
_STRING_ENV = {
    "ALERT_ROUTER_DEFAULT_OWNER": "default_owner",
    "ALERT_ROUTER_DEFAULT_RECIPIENT": "default_recipient",
    "ALERT_ROUTER_ESCALATION_RECIPIENT": "escalation_recipient",
    "ALERT_ROUTER_BACKUP_JOURNAL": "backup_journal",
    "ALERT_ROUTER_BACKUP_OWNER": "backup_owner",
    "ALERT_ROUTER_DISK_PATH": "disk_path",
    "ALERT_ROUTER_DISK_OWNER": "disk_owner",
    "ALERT_ROUTER_STATE_DIR": "state_dir",
}
_LIST_ENV = {
    "ALERT_ROUTER_BACKUP_KINDS": "backup_kinds",
    "ALERT_ROUTER_ALERT_STATUSES": "alert_statuses",
    "ALERT_ROUTER_ALERT_CLASSES": "alert_classes",
    "ALERT_ROUTER_JOURNAL_PATHS": "journal_paths",
}


def default_config():
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _read_config_file(path):
    data = common.load_json(path, {})
    return data if isinstance(data, dict) else {}


def _merge_config_data(config, data):
    thresholds = data.get("thresholds")
    if isinstance(thresholds, dict):
        for key, value in thresholds.items():
            if key in config:
                config[key] = value
    for key, value in data.items():
        if key == "thresholds" or key not in config:
            continue
        config[key] = value
    return config


def _apply_env_lists(config):
    for env_name, key in _LIST_ENV.items():
        value = common.env_list(env_name)
        if value is not None:
            config[key] = value
    recipients = common.env_json("ALERT_ROUTER_RECIPIENTS")
    if isinstance(recipients, dict):
        config["recipients"] = {str(k): str(v) for k, v in recipients.items()}
    sites = common.env_json("ALERT_ROUTER_SITES")
    if isinstance(sites, list):
        config["sites"] = sites
    rules = common.env_json("ALERT_ROUTER_OWNER_RULES")
    if isinstance(rules, list):
        config["owner_rules"] = rules
    command = os.environ.get("ALERT_ROUTER_SEND_CMD")
    if command:
        parsed = common.parse_command(command)
        if parsed:
            config["send_command"] = parsed


def load_config(path=None):
    """Load defaults, optional JSON config, then environment overrides."""
    config = default_config()
    config_path = path or os.environ.get("ALERT_ROUTER_CONFIG")
    if config_path:
        _merge_config_data(config, _read_config_file(config_path))
    for env_name, key in _STRING_ENV.items():
        raw = os.environ.get(env_name)
        if raw is not None and raw.strip():
            config[key] = raw.strip()
    for env_name, key in _NUMERIC_ENV.items():
        config[key] = common.env_int(env_name, config[key])
    _apply_env_lists(config)
    if config.get("journal_paths") is not None:
        config["journal_paths"] = [str(item) for item in config["journal_paths"]]
    return config


def default_state_dir(config=None):
    raw = os.environ.get("ALERT_ROUTER_STATE_DIR")
    if not raw and isinstance(config, dict):
        raw = config.get("state_dir")
    return Path(raw) if raw else Path.cwd() / "state"


def state_paths(state_dir, config=None):
    base = Path(state_dir)
    backup = (config or {}).get("backup_journal")
    return {
        "state": base / "alert_router.state.json",
        "journal": base / "tg_agent_journal.jsonl",
        "sent": base / "tg_sent.log",
        "backup": Path(backup) if backup else base / "backup_journal.jsonl",
        "lock": base / "alert_router.lock",
    }


def source_name(source):
    raw = str(source or "").strip()
    return Path(raw).name if raw else "unknown"


def _rule_keywords(rule):
    keywords = rule.get("keywords")
    if isinstance(keywords, list):
        return keywords
    match = rule.get("match")
    return [match] if match else []


def _owner_rule_match(hay, rule):
    if not isinstance(rule, dict):
        return None
    owner = rule.get("owner")
    if not owner:
        return None
    keywords = _rule_keywords(rule)
    if any(str(word).casefold() in hay for word in keywords if word):
        return str(owner)
    return None


def owner_for(source, text, config):
    hay = f"{source or ''} {text or ''}".casefold()
    for rule in config.get("owner_rules") or []:
        match = _owner_rule_match(hay, rule)
        if match:
            return match
    return str(config.get("default_owner") or "default")


def alert_key(cls, source, text):
    snippet = common.normalize_text(text)[:120].strip(" .,;:-")
    return f"journal:{cls}:{source_name(source)}:{snippet or '-'}"


def read_jsonl(path):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _first_value(*values):
    for value in values:
        if value:
            return value
    return None


def _backup_key_for_text(text, config):
    kinds = [str(kind) for kind in config.get("backup_kinds") or []]
    for kind in kinds:
        if re.search(rf"(?i)\b{re.escape(kind)}\b", str(text or "")):
            return f"backup:{kind.casefold()}"
    return None


def _event_record(cls, source, text, stamp, config):
    key = alert_key(cls, source, text)
    if source_name(source) == config.get("backup_event_source"):
        key = _backup_key_for_text(text, config) or key
    return {
        "key": key,
        "ts": stamp,
        "class": cls,
        "source": source,
        "text": text,
        "owner": owner_for(source, text, config),
        "kind": "journal",
        "summary": common.safe_excerpt(text),
        "escalate_immediate": False,
        "escalation_reason": None,
    }


def parse_event(raw, config):
    if not isinstance(raw, dict):
        return None
    policy = _as_dict(raw.get("policy"))
    caller = _as_dict(raw.get("caller"))
    status = _first_value(raw.get("status"), raw.get("result"), policy.get("status"))
    cls = _first_value(raw.get("class"), policy.get("class"))
    stamp = common.parse_time(raw.get("ts"))
    statuses = set(config.get("alert_statuses") or [])
    classes = set(config.get("alert_classes") or [])
    if status not in statuses or cls not in classes or stamp is None:
        return None
    source = str(_first_value(
        raw.get("source"), policy.get("source"), caller.get("script")) or "")
    text = str(raw.get("text") or "")
    return _event_record(cls, source, text, stamp, config)


def _iter_journal_events(paths, config):
    for path in paths:
        for raw in read_jsonl(path):
            event = parse_event(raw, config)
            if event is not None:
                yield event


def journal_incidents(paths, now, config):
    cutoff = now - timedelta(seconds=config["journal_fresh_seconds"])
    incidents = {}
    for event in _iter_journal_events(paths, config):
        if event["ts"] < cutoff or event["key"] in incidents:
            continue
        incidents[event["key"]] = event
    return incidents


def expired_journal_keys(paths, now, config):
    cutoff = now - timedelta(seconds=config["journal_fresh_seconds"])
    keys = set()
    for event in _iter_journal_events(paths, config):
        if event["ts"] < cutoff:
            keys.add(event["key"])
    return keys


def _probe_once(url, opener, timeout):
    request = urllib.request.Request(
        url, headers={"User-Agent": "agent-harness-alert-router/1.0",
                      "Cache-Control": "no-cache", "Pragma": "no-cache"})
    try:
        response = opener(request, timeout=timeout)
        try:
            return int(response.getcode()), None
        finally:
            response.close()
    except Exception as exc:  # network, timeout or TLS failure: unreachable
        return None, f"{type(exc).__name__}: {exc}"


def site_health(host, opener=None, attempts=2, timeout=5):
    opener = urllib.request.urlopen if opener is None else opener
    url = f"https://{host}/"
    status, error = None, None
    for _ in range(max(1, attempts)):
        status, error = _probe_once(url, opener, timeout)
        if status is not None and status < 500:
            break
    return {"status": status, "error": error}


def _site_owner(site, config):
    if isinstance(site, dict):
        return str(site.get("owner") or config.get("default_owner") or "default")
    return str(config.get("default_owner") or "default")


def _site_host(site):
    host = site.get("host") if isinstance(site, dict) else site
    return str(host or "").strip()


def _site_result(host, owner, result):
    status = result.get("status")
    error = result.get("error")
    if status is not None and 200 <= status < 400:
        return None, None
    if status is not None and status >= 500:
        summary = f"{host}: HTTP {status} (site returned 5xx)"
        escalate, reason = True, f"HTTP {status}"
    elif status is not None:
        summary = f"{host}: HTTP {status} (unexpected response)"
        escalate, reason = False, None
    else:
        detail = error or "no response"
        summary = f"{host}: unreachable ({detail})"
        escalate, reason = True, f"site unreachable: {detail}"
    key = f"site:{host}"
    return key, {
        "key": key, "owner": owner, "class": "B_prod_data", "kind": "site",
        "source": host, "text": summary, "summary": common.safe_excerpt(summary),
        "escalate_immediate": escalate, "escalation_reason": reason,
    }


def site_incidents(probe, config):
    incidents = {}
    for site in config.get("sites") or []:
        host = _site_host(site)
        if not host:
            continue
        owner = _site_owner(site, config)
        key, incident = _site_result(host, owner, probe(host) or {})
        if incident is not None:
            incidents[key] = incident
    return incidents


def last_ok_times(records, kinds):
    kinds = set(kinds)
    last = {}
    for item in records:
        if not isinstance(item, dict) or item.get("result") != "ok":
            continue
        kind = item.get("kind")
        if kind not in kinds:
            continue
        stamp = common.parse_time(item.get("ts"))
        if stamp is not None:
            last[kind] = max(last.get(kind, stamp), stamp)
    return last


def backup_incidents(journal_path, now, config):
    kinds = [str(kind) for kind in config.get("backup_kinds") or []]
    last = last_ok_times(read_jsonl(journal_path), kinds)
    max_age = config["backup_max_age_seconds"]
    owner = str(config.get("backup_owner") or config.get("default_owner") or "default")
    incidents = {}
    for kind in kinds:
        stamp = last.get(kind)
        age = (now - stamp).total_seconds() if stamp else None
        if age is not None and age <= max_age:
            continue
        since = stamp.isoformat(timespec="seconds") if stamp else "no records"
        hours = max_age / 3600
        summary = f"Backup {kind}: no successful copy in >{hours:g}h (last: {since})"
        key = f"backup:{kind}"
        incidents[key] = {
            "key": key, "owner": owner, "class": "B_prod_data", "kind": "backup",
            "source": "backup_health.py", "text": summary,
            "summary": common.safe_excerpt(summary), "escalate_immediate": False,
            "escalation_reason": None,
        }
    return incidents


def disk_incident(free_bytes, config):
    minimum = config["disk_min_free_bytes"]
    if free_bytes >= minimum:
        return None
    path = config.get("disk_path") or "/"
    gib = free_bytes / (1024 ** 3)
    min_gib = minimum / (1024 ** 3)
    summary = f"Disk {path}: free {gib:.1f} GiB (< {min_gib:g} GiB)"
    owner = str(config.get("disk_owner") or config.get("default_owner") or "default")
    return {
        "key": f"disk:{path}", "owner": owner, "class": "B_prod_data", "kind": "disk",
        "source": f"disk {path}", "text": summary, "summary": common.safe_excerpt(summary),
        "escalate_immediate": True,
        "escalation_reason": f"disk {path} has less than {min_gib:g} GiB free",
    }


def build_incidents(now, journal_paths, backup_journal, site_probe,
                    disk_free_bytes, config):
    incidents = site_incidents(site_probe, config)
    incidents.update(backup_incidents(backup_journal, now, config))
    if config.get("disk_path"):
        disk = disk_incident(disk_free_bytes, config)
        if disk is not None:
            incidents[disk["key"]] = disk
    for key, event in journal_incidents(journal_paths, now, config).items():
        if key in incidents or key.startswith("backup:"):
            continue
        incidents[key] = event
    return incidents


def why_text(incident, config):
    kind = incident["kind"]
    if kind == "site":
        return f"Site {incident['source']} is not responding normally: {incident['summary']}"
    if kind == "disk":
        return f"Free disk space on {config.get('disk_path') or '/'} is below threshold."
    if kind == "backup":
        return "No fresh successful backup within the configured freshness window."
    if incident["class"] == "C_security":
        return "Security class: possible secret or permission failure; alert was not delivered downstream."
    return "Production/data class: a service or data path may be at risk; alert was not delivered downstream."


def action_text(incident, config):
    kind = incident["kind"]
    if kind == "site":
        return f"Check https://{incident['source']}/ and service logs; 5xx/unreachable was escalated."
    if kind == "disk":
        return "Free space on the configured disk or raise the disk threshold."
    if kind == "backup":
        return "Check backup job logs, destination access, and the backup journal."
    name = source_name(incident["source"])
    hints = config.get("action_hints") or {}
    hint = hints.get(name) if isinstance(hints, dict) else None
    if hint:
        return str(hint)
    return f"Check source {name} and fix the cause; disable or repair the source if false."


def format_alert_message(incident, first_seen, now, escalation=False,
                         escalation_reason=None, config=None):
    config = config or default_config()
    header = "ESCALATION" if escalation else f"ALERT owner={incident['owner']}"
    age_hours = max(0.0, (now - first_seen).total_seconds() / 3600)
    dedup_hours = config.get("dedup_seconds", 6 * 3600) / 3600
    first_text = first_seen.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"[alert-router] {header}",
        f"What: {common.safe_excerpt(incident['summary'])}",
        f"Why: {why_text(incident, config)}",
        f"Action: {action_text(incident, config)}",
        f"First seen: {first_text}; age {age_hours:.1f}h; dedup window {dedup_hours:g}h.",
    ]
    if escalation:
        lines.append(
            f"Escalation: {escalation_reason}; owner {incident['owner']}.")
    return "\n".join(lines)


def escalation_reason(incident, age_seconds, config):
    if incident.get("escalate_immediate"):
        return incident.get("escalation_reason") or "immediate escalation"
    threshold = config["escalate_after_seconds"]
    if age_seconds > threshold:
        return f"unresolved for more than {threshold / 3600:g}h"
    return None


def is_due(last_sent, now, dedup_seconds):
    return last_sent is None or (now - last_sent).total_seconds() >= dedup_seconds


def empty_state():
    return {"version": 1, "updated_at": None, "alerts": {}, "closed": {}}


def load_state(path):
    data = common.load_json(path, {})
    if not isinstance(data, dict):
        return empty_state()
    raw_alerts = data.get("alerts")
    alerts = {}
    if isinstance(raw_alerts, dict):
        for key, value in raw_alerts.items():
            if isinstance(value, dict):
                alerts[str(key)] = value
    raw_closed = data.get("closed")
    closed = {}
    if isinstance(raw_closed, dict):
        for key, value in raw_closed.items():
            if isinstance(value, str):
                closed[str(key)] = value
    return {
        "version": 1, "updated_at": data.get("updated_at"),
        "alerts": alerts, "closed": closed,
    }


def write_state(path, state):
    common.write_json_atomic(path, state)


def target_for(owner, config):
    recipients = config.get("recipients") or {}
    if isinstance(recipients, dict) and recipients.get(owner):
        return str(recipients[owner])
    return config.get("default_recipient") or None


def escalation_target_for(config):
    target = config.get("escalation_recipient")
    if target:
        return str(target)
    recipients = config.get("recipients") or {}
    if isinstance(recipients, dict) and recipients.get("escalation"):
        return str(recipients["escalation"])
    return None


def _alert_item(key, incident, first_seen, now, config):
    return {
        "action": "alert", "key": key, "owner": incident["owner"],
        "thread": target_for(incident["owner"], config),
        "text": format_alert_message(incident, first_seen, now, config=config),
    }


def _escalation_item(key, incident, first_seen, now, reason, config):
    return {
        "action": "escalation", "key": key, "owner": incident["owner"],
        "thread": escalation_target_for(config),
        "text": format_alert_message(
            incident, first_seen, now, escalation=True,
            escalation_reason=reason, config=config),
    }


def _plan_incident(key, incident, prev, now, config):
    prev = _as_dict(prev)
    first_seen = common.parse_time(prev.get("first_seen")) or now
    last_sent = common.parse_time(prev.get("last_sent"))
    last_escalated = common.parse_time(prev.get("last_escalated"))
    dedup = config["dedup_seconds"]
    plan = []
    if is_due(last_sent, now, dedup):
        plan.append(_alert_item(key, incident, first_seen, now, config))
    age = (now - first_seen).total_seconds()
    reason = escalation_reason(incident, age, config)
    if reason is not None and is_due(last_escalated, now, dedup):
        plan.append(_escalation_item(key, incident, first_seen, now, reason, config))
    state = {
        "first_seen": common.iso(first_seen),
        "last_sent": common.iso(last_sent) if last_sent else None,
        "last_escalated": common.iso(last_escalated) if last_escalated else None,
    }
    return plan, state


def _plan_all(incidents, previous, now, config):
    new_alerts, plan = {}, []
    for key in sorted(incidents):
        key_plan, state = _plan_incident(
            key, incidents[key], previous.get(key), now, config)
        new_alerts[key] = state
        plan.extend(key_plan)
    return plan, new_alerts


def batch_plan(plan):
    """Group planned items by recipient target (one message per target)."""
    batches = {}
    for item in plan:
        thread = item.get("thread")
        if not thread:
            continue
        batch = batches.setdefault(thread, {
            "thread": thread, "items": [], "keys": [], "actions": []})
        batch["items"].append(item)
        batch["keys"].append(item["key"])
        batch["actions"].append(item["action"])
    return list(batches.values())


def format_batch_message(items):
    if len(items) == 1:
        return items[0]["text"]
    header = f"[alert-router] batch: {len(items)} item(s)"
    return header + "\n\n" + "\n\n".join(item["text"] for item in items)


def _send_batches(batches, new_alerts, now, sender):
    results = []
    for batch in batches:
        text = format_batch_message(batch["items"])
        try:
            ok = bool(sender(batch["thread"], text))
        except Exception:
            ok = False
        results.append({
            "thread": batch["thread"], "keys": list(batch["keys"]),
            "actions": list(batch["actions"]), "sent": ok, "text": text,
        })
        if not ok:
            continue
        stamp = common.iso(now)
        for item in batch["items"]:
            entry = new_alerts.get(item["key"])
            if entry is None:
                continue
            field = "last_sent" if item["action"] == "alert" else "last_escalated"
            entry[field] = stamp
    return results


def _disk_free(disk_free_bytes, disk_path):
    if callable(disk_free_bytes):
        return disk_free_bytes()
    if disk_free_bytes is not None:
        return disk_free_bytes
    return shutil.disk_usage(disk_path).free


def _resolve_request(resolve):
    if not resolve:
        return False, []
    if isinstance(resolve, str):
        return True, ([] if resolve == "*" else [resolve])
    if isinstance(resolve, (list, tuple, set)):
        return True, [str(item) for item in resolve if item]
    return True, []


def _apply_closed(incidents, closed, explicit):
    for key in explicit:
        incidents.pop(key, None)
    for key in list(incidents):
        if not key.startswith("journal:"):
            continue
        closed_at = common.parse_time(closed.get(key))
        event_ts = incidents[key].get("ts")
        if closed_at is not None and event_ts is not None and event_ts <= closed_at:
            incidents.pop(key, None)


def _prune_closed(closed, now, config):
    horizon = max(1, int(config["journal_fresh_seconds"])) * 2
    kept = {}
    for key, raw in closed.items():
        stamp = common.parse_time(raw)
        if stamp is None:
            continue
        if (now - stamp).total_seconds() <= horizon:
            kept[key] = common.iso(stamp)
    return kept


def _resolved_keys(previous, incidents, journal_paths, now, config, resolve):
    auto_expire, _ = _resolve_request(resolve)
    if not auto_expire:
        return []
    expired = expired_journal_keys(journal_paths, now, config)
    prior = {key for key in previous if key.startswith("journal:")}
    return sorted((expired | prior) - set(incidents))


def _apply_resolution(incidents, previous_state, journal_paths, now,
                      config, resolve):
    previous = previous_state["alerts"]
    closed = previous_state.get("closed") or {}
    _, explicit = _resolve_request(resolve)
    _apply_closed(incidents, closed, explicit)
    resolved = _resolved_keys(
        previous, incidents, journal_paths, now, config, resolve)
    resolved = sorted(set(resolved) | set(explicit))
    new_closed = _prune_closed(closed, now, config)
    for key in explicit:
        new_closed[key] = common.iso(now)
    return resolved, new_closed


def run_once(now=None, *, state_path, journal_paths, backup_journal, dry=False,
             site_probe=None, disk_free_bytes=None, disk_path=None,
             sender=None, config=None, resolve=False):
    config = load_config() if config is None else config
    now = datetime.now(timezone.utc) if now is None else now
    disk_path = config.get("disk_path") if disk_path is None else disk_path
    probe = site_probe if site_probe is not None else (
        lambda host: site_health(
            host, attempts=config["http_attempts"], timeout=config["http_timeout"]))
    free = _disk_free(disk_free_bytes, disk_path) if disk_path else 0
    incidents = build_incidents(
        now, journal_paths, backup_journal, probe, free, config)
    previous_state = load_state(state_path)
    resolved, new_closed = _apply_resolution(
        incidents, previous_state, journal_paths, now, config, resolve)
    plan, new_alerts = _plan_all(incidents, previous_state["alerts"], now, config)
    results = []
    if not dry:
        send = sender if sender is not None else common.command_sender(
            config.get("send_command"))
        results = _send_batches(batch_plan(plan), new_alerts, now, send)
        state = {"version": 1, "updated_at": common.iso(now), "alerts": new_alerts}
        if new_closed:
            state["closed"] = new_closed
        write_state(state_path, state)
    return {
        "generated_at": common.iso(now), "dry": bool(dry),
        "state_path": str(state_path), "active": sorted(incidents),
        "resolved": resolved, "plan": plan, "results": results,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Portable incident alert router (journal, HTTP, disk, backups)")
    parser.add_argument("--dry-run", action="store_true",
                        help="show the JSON plan without sending or writing state")
    parser.add_argument("--once", action="store_true",
                        help="single run (cron mode; always single-run)")
    parser.add_argument("--resolve", nargs="?", const="*", default=None,
                        metavar="KEY",
                        help="close stale journal alerts (optionally one KEY)")
    parser.add_argument("--state-dir", default=None, help="state directory")
    parser.add_argument("--config", default=None, help="path to JSON config")
    parser.add_argument("--disk-path", default=None, help="path to check for free space")
    return parser.parse_args(argv)


def acquire_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def release_lock(handle):
    fcntl.flock(handle, fcntl.LOCK_UN)
    handle.close()


def _journal_paths(paths, config):
    if config.get("journal_paths"):
        return tuple(str(item) for item in config["journal_paths"])
    return (paths["journal"], paths["sent"])


def _run_locked(args, config, paths):
    kwargs = {
        "now": datetime.now(timezone.utc),
        "state_path": paths["state"],
        "journal_paths": _journal_paths(paths, config),
        "backup_journal": paths["backup"],
        "disk_path": args.disk_path if args.disk_path is not None
        else config.get("disk_path"),
        "config": config,
        "resolve": args.resolve,
    }
    if args.dry_run:
        return run_once(dry=True, **kwargs)
    lock = acquire_lock(paths["lock"])
    if lock is None:
        return {"dry": False, "skipped": "locked"}
    try:
        return run_once(dry=False, **kwargs)
    finally:
        release_lock(lock)


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    state_dir = args.state_dir or default_state_dir(config)
    paths = state_paths(state_dir, config)
    report = _run_locked(args, config, paths)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
