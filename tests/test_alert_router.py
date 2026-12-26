"""Tests for the portable incident alert router."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from agent_harness.ops import alert_router as ar


NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


def make_cfg(**overrides):
    cfg = ar.default_config()
    cfg.update({
        "disk_path": None,
        "recipients": {"team-a": "target-a"},
        "default_owner": "team-a",
        "escalation_recipient": "target-esc",
        "send_command": ["true"],
    })
    cfg.update(overrides)
    return cfg


def write_jsonl(path, records):
    Path(path).write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8")


class FakeResponse:
    def __init__(self, code):
        self.code = code
        self.closed = False

    def getcode(self):
        return self.code

    def close(self):
        self.closed = True


class AlertRouterHelpersTest(unittest.TestCase):
    def test_time_iso_and_state_roundtrip(self):
        naive = ar.common.parse_time("2026-01-15T12:00:00")
        self.assertEqual(naive, NOW)
        zulu = ar.common.parse_time("2026-01-15T12:00:00Z")
        self.assertEqual(zulu, NOW)
        self.assertIsNone(ar.common.parse_time("not-a-time"))
        self.assertEqual(ar.common.iso(NOW), "2026-01-15T12:00:00+00:00")

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            ar.write_state(state_path, {
                "version": 1, "updated_at": ar.common.iso(NOW),
                "alerts": {"site:a": {"first_seen": ar.common.iso(NOW)}}})
            loaded = ar.load_state(state_path)
            self.assertEqual(loaded["alerts"]["site:a"]["first_seen"],
                             ar.common.iso(NOW))
            self.assertEqual(ar.load_state(Path(tmp) / "missing.json")["alerts"], {})

    def test_safe_excerpt_redacts_secrets_and_truncates(self):
        raw = "token" + "=" + "abc123 " + "word " * 30
        excerpt = ar.common.safe_excerpt(raw, limit=40)
        self.assertNotIn("abc123", excerpt)
        self.assertIn("<redacted>", excerpt)
        self.assertLessEqual(len(excerpt), 40)
        self.assertTrue(excerpt.endswith("…"))
        self.assertEqual(ar.common.safe_excerpt("   "), "")

    def test_normalize_and_alert_key_are_stable(self):
        first = ar.alert_key(
            "B_prod_data", "ops/job.py",
            "failed at 10:00 on 2026-01-15 request 123 id 12345678-1234-1234-1234-1234567890ab")
        second = ar.alert_key(
            "B_prod_data", "ops/job.py",
            "failed at 11:30 on 2026-01-16 request 999 id 87654321-4321-4321-4321-abcdefabcdef")
        self.assertEqual(first, second)
        self.assertEqual(ar.source_name(""), "unknown")
        self.assertEqual(ar.source_name("/some/dir/job.py"), "job.py")

    def test_default_config_has_no_private_targets(self):
        cfg = ar.default_config()
        self.assertEqual(cfg["recipients"], {})
        self.assertEqual(cfg["sites"], [])
        self.assertIsNone(cfg["escalation_recipient"])
        self.assertIsNone(cfg["default_recipient"])

    def test_load_config_file_and_env_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "router.json"
            cfg_path.write_text(json.dumps({
                "recipients": {"team-b": "target-b"},
                "sites": [{"host": "old.example", "owner": "team-b"}],
                "thresholds": {"dedup_seconds": 10},
                "owner_rules": [{"owner": "team-c", "keywords": ["billing"]}],
            }), encoding="utf-8")
            env = {
                "ALERT_ROUTER_CONFIG": str(cfg_path),
                "ALERT_ROUTER_ESCALATION_RECIPIENT": "target-esc",
                "ALERT_ROUTER_DEDUP_SECONDS": "99",
                "ALERT_ROUTER_SITES": json.dumps(
                    [{"host": "new.example", "owner": "team-b"}]),
                "ALERT_ROUTER_RECIPIENTS": json.dumps({"team-b": "target-b2"}),
                "ALERT_ROUTER_BACKUP_KINDS": "memory,db",
                "ALERT_ROUTER_SEND_CMD": "echo hello",
            }
            with patch.dict(os.environ, env, clear=True):
                cfg = ar.load_config()
        self.assertEqual(cfg["dedup_seconds"], 99)
        self.assertEqual(cfg["escalation_recipient"], "target-esc")
        self.assertEqual(cfg["sites"], [{"host": "new.example", "owner": "team-b"}])
        self.assertEqual(cfg["recipients"], {"team-b": "target-b2"})
        self.assertEqual(cfg["backup_kinds"], ["memory", "db"])
        self.assertEqual(cfg["send_command"], ["echo", "hello"])
        self.assertEqual(cfg["owner_rules"][0]["owner"], "team-c")
        self.assertEqual(ar.owner_for("x", "billing failed", cfg), "team-c")
        self.assertEqual(ar.owner_for("x", "other", cfg), "default")

    def test_parse_event_schemas_and_journal_window(self):
        cfg = make_cfg(backup_kinds=["memory"], alert_classes=["B_prod_data", "C_security"])
        event = ar.parse_event({
            "policy": {"status": "deduped", "class": "C_security", "source": "guard.py"},
            "caller": {"script": "ignored.py"},
            "ts": ar.common.iso(NOW), "text": "blocked secret",
        }, cfg)
        self.assertEqual(event["key"].split(":")[1], "C_security")
        self.assertEqual(event["source"], "guard.py")
        self.assertFalse(event["escalate_immediate"])
        self.assertIsNone(ar.parse_event({"status": "sent"}, cfg))
        self.assertIsNone(ar.parse_event({"status": "blocked", "class": "B_prod_data",
                                          "ts": "bad"}, cfg))

        backup_event = ar.parse_event({
            "status": "blocked", "class": "B_prod_data", "ts": ar.common.iso(NOW),
            "source": "backup_health.py", "text": "Backup memory failed",
        }, cfg)
        self.assertEqual(backup_event["key"], "backup:memory")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            write_jsonl(path, [
                {"status": "blocked", "class": "B_prod_data",
                 "ts": ar.common.iso(NOW - timedelta(hours=1)),
                 "source": "a.py", "text": "fresh failure 1"},
                {"status": "blocked", "class": "B_prod_data",
                 "ts": ar.common.iso(NOW - timedelta(hours=25)),
                 "source": "b.py", "text": "old failure"},
                {"status": "blocked", "class": "B_prod_data",
                 "ts": ar.common.iso(NOW - timedelta(minutes=30)),
                 "source": "c.py", "text": "fresh failure 2"},
            ])
            incidents = ar.journal_incidents([path], NOW, cfg)
            self.assertEqual(len(incidents), 2)
            self.assertTrue(any("fresh failure 1" in i["summary"]
                                for i in incidents.values()))
            self.assertEqual(len(ar.expired_journal_keys([path], NOW, cfg)), 1)
            self.assertEqual(ar.read_jsonl(Path(tmp) / "missing"), [])
            broken = Path(tmp) / "broken.jsonl"
            broken.write_text("not-json\n{\"status\": 1}\n", encoding="utf-8")
            self.assertEqual(len(ar.read_jsonl(broken)), 1)


class AlertRouterChecksTest(unittest.TestCase):
    def test_site_health_retries_and_success(self):
        calls = []

        def opener_fail_then_ok(request, timeout):
            calls.append((request.full_url, timeout))
            if len(calls) == 1:
                raise TimeoutError("slow")
            return FakeResponse(200)

        result = ar.site_health(
            "status.example", opener=opener_fail_then_ok, attempts=2, timeout=3)
        self.assertEqual(result, {"status": 200, "error": None})
        self.assertEqual(len(calls), 2)

        calls.clear()
        result = ar.site_health(
            "status.example",
            opener=lambda request, timeout: (calls.append(request), FakeResponse(503))[1],
            attempts=2, timeout=1)
        self.assertEqual(result["status"], 503)
        self.assertEqual(len(calls), 2)

        result = ar.site_health(
            "status.example",
            opener=lambda request, timeout: FakeResponse(404),
            attempts=3, timeout=1)
        self.assertEqual(result["status"], 404)

    def test_site_incidents_classification(self):
        cfg = make_cfg(sites=[
            {"host": "ok.example", "owner": "team-a"},
            {"host": "down.example", "owner": "team-b"},
            {"host": "broken.example", "owner": "team-b"},
            {"host": "missing.example", "owner": "team-c"},
            {"host": "odd.example"},
        ])
        responses = {
            "ok.example": {"status": 200},
            "down.example": {"status": 503},
            "broken.example": {"status": 404},
            "missing.example": {"status": None, "error": "timeout"},
            "odd.example": {"status": 302},
        }
        incidents = ar.site_incidents(lambda host: responses[host], cfg)
        self.assertEqual(set(incidents), {
            "site:down.example", "site:broken.example", "site:missing.example"})
        self.assertTrue(incidents["site:down.example"]["escalate_immediate"])
        self.assertEqual(incidents["site:down.example"]["escalation_reason"], "HTTP 503")
        self.assertFalse(incidents["site:broken.example"]["escalate_immediate"])
        self.assertEqual(incidents["site:broken.example"]["owner"], "team-b")
        self.assertIn("timeout", incidents["site:missing.example"]["escalation_reason"])

    def test_backup_and_disk_incidents(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "backup.jsonl"
            write_jsonl(journal, [
                {"result": "ok", "kind": "memory",
                 "ts": ar.common.iso(NOW - timedelta(hours=2))},
                {"result": "fail", "kind": "db",
                 "ts": ar.common.iso(NOW - timedelta(minutes=5))},
                {"result": "ok", "kind": "ignored",
                 "ts": ar.common.iso(NOW - timedelta(minutes=5))},
            ])
            cfg = make_cfg(backup_kinds=["memory", "db"],
                           backup_max_age_seconds=86400)
            incidents = ar.backup_incidents(journal, NOW, cfg)
            self.assertEqual(set(incidents), {"backup:db"})
            self.assertEqual(incidents["backup:db"]["owner"], "team-a")
            self.assertIn("Backup db", incidents["backup:db"]["summary"])
            fresh = ar.backup_incidents(
                journal, NOW, make_cfg(
                    backup_kinds=["memory"], backup_max_age_seconds=7200))
            self.assertEqual(fresh, {})

        cfg = make_cfg(disk_min_free_bytes=100, disk_path="/data")
        self.assertIsNone(ar.disk_incident(200, cfg))
        incident = ar.disk_incident(50, cfg)
        self.assertEqual(incident["key"], "disk:/data")
        self.assertTrue(incident["escalate_immediate"])
        self.assertIn("less than", incident["escalation_reason"])

    def test_build_incidents_and_messages(self):
        cfg = make_cfg(
            sites=[{"host": "down.example", "owner": "team-a"}],
            backup_kinds=["memory"], backup_max_age_seconds=60,
            disk_min_free_bytes=1000, disk_path="/data",
            action_hints={"job.py": "Check job.py logs."})
        with tempfile.TemporaryDirectory() as tmp:
            backup = Path(tmp) / "backup.jsonl"
            backup.write_text("", encoding="utf-8")
            journal = Path(tmp) / "journal.jsonl"
            write_jsonl(journal, [{
                "status": "blocked", "class": "C_security",
                "ts": ar.common.iso(NOW), "source": "job.py",
                "text": "denied request"}])
            incidents = ar.build_incidents(
                NOW, [journal], backup,
                lambda host: {"status": 503}, 50, cfg)
            self.assertIn("site:down.example", incidents)
            self.assertIn("backup:memory", incidents)
            self.assertIn("disk:/data", incidents)
            journal_key = next(k for k in incidents if k.startswith("journal:"))
            self.assertIn("Check job.py logs.",
                          ar.action_text(incidents[journal_key], cfg))
            site = incidents["site:down.example"]
            msg = ar.format_alert_message(site, NOW, NOW + timedelta(hours=1),
                                          config=cfg)
            self.assertIn("[alert-router] ALERT", msg)
            self.assertIn("What:", msg)
            self.assertIn("Action:", msg)
            esc = ar.format_alert_message(
                site, NOW, NOW, escalation=True,
                escalation_reason="HTTP 503", config=cfg)
            self.assertIn("[alert-router] ESCALATION", esc)
            self.assertIn("HTTP 503", esc)
            self.assertEqual(
                ar.escalation_reason(site, 0, cfg), "HTTP 503")
            self.assertIsNone(ar.escalation_reason(
                incidents[journal_key], 0, cfg))
            self.assertTrue(ar.is_due(None, NOW, 10))
            self.assertFalse(ar.is_due(NOW - timedelta(seconds=5), NOW, 10))
            self.assertEqual(ar.why_text(incidents["backup:memory"], cfg)[:6],
                             "No fre")
            self.assertIn("Free space", ar.action_text(incidents["disk:/data"], cfg))


class AlertRouterRunOnceTest(unittest.TestCase):
    def test_dry_run_does_not_send_or_write_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            calls = []
            report = ar.run_once(
                now=NOW, state_path=state_path, journal_paths=(),
                backup_journal=Path(tmp) / "missing.jsonl", dry=True,
                site_probe=lambda host: {"status": 503},
                disk_free_bytes=0,
                config=make_cfg(sites=[{"host": "down.example"}],
                                disk_path=None),
                sender=lambda target, text: calls.append((target, text)) or True)
            self.assertTrue(report["dry"])
            self.assertFalse(state_path.exists())
            self.assertEqual(calls, [])
            self.assertTrue(report["plan"])

    def test_dedup_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            journal = Path(tmp) / "journal.jsonl"
            backup = Path(tmp) / "backup.jsonl"
            write_jsonl(journal, [{
                "status": "blocked", "class": "B_prod_data",
                "ts": ar.common.iso(NOW), "source": "job.py",
                "text": "job failed"}])
            sent = []

            def sender(target, text):
                sent.append((target, text))
                return True

            base = dict(state_path=state_path, journal_paths=(journal,),
                        backup_journal=backup,
                        site_probe=lambda host: {"status": 200},
                        disk_free_bytes=10 ** 12,
                        config=make_cfg(dedup_seconds=6 * 3600,
                                        escalate_after_seconds=48 * 3600),
                        sender=sender)
            first = ar.run_once(now=NOW, **base)
            self.assertEqual(len(first["results"]), 1)
            self.assertEqual(len(sent), 1)
            key = first["active"][0]
            state = ar.load_state(state_path)["alerts"][key]
            self.assertEqual(state["first_seen"], ar.common.iso(NOW))
            self.assertEqual(state["last_sent"], ar.common.iso(NOW))

            second = ar.run_once(now=NOW + timedelta(hours=1), **base)
            self.assertEqual(second["plan"], [])
            self.assertEqual(len(sent), 1)

            third = ar.run_once(now=NOW + timedelta(hours=6), **base)
            self.assertEqual(len(third["results"]), 1)
            state = ar.load_state(state_path)["alerts"][key]
            self.assertEqual(state["first_seen"], ar.common.iso(NOW))
            self.assertEqual(state["last_sent"],
                             ar.common.iso(NOW + timedelta(hours=6)))

            journal.write_text("", encoding="utf-8")
            fourth = ar.run_once(now=NOW + timedelta(hours=7), **base)
            self.assertEqual(fourth["active"], [])
            self.assertEqual(ar.load_state(state_path)["alerts"], {})

    def test_failed_send_is_not_recorded_and_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            journal = Path(tmp) / "journal.jsonl"
            backup = Path(tmp) / "backup.jsonl"
            write_jsonl(journal, [{
                "status": "deduped", "class": "B_prod_data",
                "ts": ar.common.iso(NOW), "source": "job.py",
                "text": "job failed"}])
            attempts = []

            def failing_sender(target, text):
                attempts.append(target)
                if len(attempts) == 1:
                    return False
                raise RuntimeError("boom")

            cfg = make_cfg(escalate_after_seconds=48 * 3600)
            kwargs = dict(state_path=state_path, journal_paths=(journal,),
                          backup_journal=backup,
                          site_probe=lambda host: {"status": 200},
                          disk_free_bytes=10 ** 12, config=cfg,
                          sender=failing_sender)
            first = ar.run_once(now=NOW, **kwargs)
            self.assertFalse(first["results"][0]["sent"])
            key = first["active"][0]
            self.assertIsNone(
                ar.load_state(state_path)["alerts"][key]["last_sent"])
            second = ar.run_once(now=NOW + timedelta(minutes=5), **kwargs)
            self.assertFalse(second["results"][0]["sent"])
            self.assertIsNone(
                ar.load_state(state_path)["alerts"][key]["last_sent"])
            self.assertEqual(len(attempts), 2)

    def test_escalation_threshold_dedup_and_batching(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            backup = Path(tmp) / "backup.jsonl"
            cfg = make_cfg(
                sites=[{"host": "one.example", "owner": "team-a"},
                       {"host": "two.example", "owner": "team-a"}],
                escalate_after_seconds=2 * 3600,
                dedup_seconds=6 * 3600)
            sent = []

            def sender(target, text):
                sent.append((target, text))
                return True

            probe = lambda host: {"status": 404}
            kwargs = dict(state_path=state_path, journal_paths=(),
                          backup_journal=backup, site_probe=probe,
                          disk_free_bytes=10 ** 12, config=cfg, sender=sender)
            first = ar.run_once(now=NOW, **kwargs)
            self.assertEqual([item["action"] for item in first["plan"]], ["alert", "alert"])
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], "target-a")

            sent.clear()
            esc_time = NOW + timedelta(hours=2, seconds=1)
            escalated = ar.run_once(now=esc_time, **kwargs)
            self.assertEqual(len(escalated["results"]), 1)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], "target-esc")
            self.assertIn("one.example", sent[0][1])
            self.assertIn("two.example", sent[0][1])
            self.assertIn("batch: 2 item(s)", sent[0][1])
            for key in escalated["active"]:
                entry = ar.load_state(state_path)["alerts"][key]
                self.assertEqual(entry["last_escalated"], ar.common.iso(esc_time))

            sent.clear()
            again = ar.run_once(now=esc_time + timedelta(hours=1), **kwargs)
            self.assertEqual(again["plan"], [])
            self.assertEqual(sent, [])

    def test_immediate_escalation_batch_and_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            backup = Path(tmp) / "backup.jsonl"
            cfg = make_cfg(disk_min_free_bytes=100, disk_path="/data")
            sent = []
            report = ar.run_once(
                now=NOW, state_path=state_path, journal_paths=(),
                backup_journal=backup,
                site_probe=lambda host: {"status": 200},
                disk_free_bytes=50, config=cfg,
                sender=lambda target, text: sent.append((target, text)) or True)
            self.assertEqual(len(sent), 2)
            actions = {item["action"] for item in report["plan"]}
            self.assertEqual(actions, {"alert", "escalation"})

            old_key = "journal:B_prod_data:job.py:old failure"
            ar.write_state(state_path, {
                "version": 1,
                "updated_at": ar.common.iso(NOW),
                "alerts": {old_key: {"first_seen": ar.common.iso(NOW)}},
            })
            journal = Path(tmp) / "journal.jsonl"
            write_jsonl(journal, [{
                "status": "blocked", "class": "B_prod_data",
                "ts": ar.common.iso(NOW - timedelta(hours=25)),
                "source": "job.py", "text": "old failure"}])
            dry_cfg = make_cfg(disk_path=None)
            resolved_report = ar.run_once(
                now=NOW, state_path=state_path, journal_paths=(journal,),
                backup_journal=backup, dry=True, resolve=True, config=dry_cfg,
                site_probe=lambda host: {"status": 200}, disk_free_bytes=10 ** 12)
            self.assertIn(old_key, resolved_report["resolved"])
            # dry keeps state untouched
            self.assertIn(old_key, ar.load_state(state_path)["alerts"])
            clean = ar.run_once(
                now=NOW, state_path=state_path, journal_paths=(journal,),
                backup_journal=backup, dry=False, config=dry_cfg,
                site_probe=lambda host: {"status": 200},
                disk_free_bytes=10 ** 12, sender=lambda target, text: True,
                resolve=True)
            self.assertIn(old_key, clean["resolved"])
            self.assertEqual(ar.load_state(state_path)["alerts"], {})

    def test_explicit_resolve_key_suppresses_same_event_and_reappears_on_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            journal = Path(tmp) / "journal.jsonl"
            backup = Path(tmp) / "backup.jsonl"
            cfg = make_cfg(disk_path=None)
            key = ar.alert_key("B_prod_data", "job.py", "fresh failure")
            event = {"status": "blocked", "class": "B_prod_data",
                     "ts": ar.common.iso(NOW), "source": "job.py",
                     "text": "fresh failure"}
            write_jsonl(journal, [event])
            sent = []

            def sender(target, text):
                sent.append((target, text))
                return True

            first = ar.run_once(
                now=NOW, state_path=state_path, journal_paths=(journal,),
                backup_journal=backup, config=cfg, sender=sender,
                site_probe=lambda host: {"status": 200},
                disk_free_bytes=10 ** 12)
            self.assertIn(key, first["active"])
            self.assertEqual(len(sent), 1)
            sent.clear()

            closed_at = NOW + timedelta(hours=1)
            closed = ar.run_once(
                now=closed_at, state_path=state_path, journal_paths=(journal,),
                backup_journal=backup, config=cfg, resolve=key, sender=sender,
                site_probe=lambda host: {"status": 200},
                disk_free_bytes=10 ** 12)
            self.assertIn(key, closed["resolved"])
            self.assertNotIn(key, closed["active"])
            self.assertEqual(closed["plan"], [])
            state = ar.load_state(state_path)
            self.assertEqual(state["alerts"], {})
            self.assertEqual(state["closed"][key], ar.common.iso(closed_at))
            sent.clear()

            suppressed = ar.run_once(
                now=NOW + timedelta(hours=2), state_path=state_path,
                journal_paths=(journal,), backup_journal=backup, config=cfg,
                sender=sender, site_probe=lambda host: {"status": 200},
                disk_free_bytes=10 ** 12)
            self.assertEqual(suppressed["active"], [])
            self.assertEqual(sent, [])

            newer = dict(event, ts=ar.common.iso(NOW + timedelta(hours=3)))
            write_jsonl(journal, [newer])
            recurrence = ar.run_once(
                now=NOW + timedelta(hours=3, seconds=1), state_path=state_path,
                journal_paths=(journal,), backup_journal=backup, config=cfg,
                sender=sender, site_probe=lambda host: {"status": 200},
                disk_free_bytes=10 ** 12)
            self.assertIn(key, recurrence["active"])
            self.assertEqual(len(sent), 1)
            self.assertIn(key, ar.load_state(state_path)["alerts"])


class AlertRouterCliTest(unittest.TestCase):
    def test_cli_dry_run_and_resolve_and_locked(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "router.json"
            cfg_path.write_text(json.dumps({
                "disk_path": None, "sites": [], "backup_kinds": [],
                "recipients": {}}), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = ar.main([
                    "--dry-run", "--state-dir", tmp, "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            report = json.loads(out.getvalue())
            self.assertTrue(report["dry"])
            self.assertEqual(report["active"], [])

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = ar.main([
                    "--once", "--resolve", "--state-dir", tmp,
                    "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            report = json.loads(out.getvalue())
            self.assertFalse(report["dry"])
            self.assertIn("resolved", report)

            lock = ar.acquire_lock(Path(tmp) / "alert_router.lock")
            self.assertIsNotNone(lock)
            try:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = ar.main([
                        "--once", "--state-dir", tmp, "--config", str(cfg_path)])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out.getvalue())["skipped"], "locked")
            finally:
                ar.release_lock(lock)

    def test_parse_args_defaults(self):
        args = ar.parse_args(["--once", "--resolve"])
        self.assertTrue(args.once)
        self.assertEqual(args.resolve, "*")
        self.assertFalse(args.dry_run)
        self.assertIsNone(args.config)
        keyed = ar.parse_args(["--once", "--resolve",
                               "journal:B_prod_data:job.py:fresh failure"])
        self.assertEqual(keyed.resolve,
                         "journal:B_prod_data:job.py:fresh failure")


if __name__ == "__main__":
    unittest.main()
