"""Tests for the portable closed-loop CVE watcher."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from agent_harness.ops import cve_watch as cw


NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


def make_cfg(**overrides):
    cfg = cw.default_config()
    cfg.update({
        "roots": [],
        "recipients": {"team-a": "target-a", "escalation": "target-esc"},
        "repo_owners": {"repo-one": "team-a", "repo-archive": "team-a"},
        "default_owner": "team-a",
        "escalation_recipient": "target-esc",
        "send_command": ["true"],
    })
    cfg.update(overrides)
    return cfg


def make_finding(**overrides):
    finding = {
        "key": "CVE-2026-0001|pkg|repo-one",
        "cve_id": "CVE-2026-0001",
        "osv_id": "GHSA-aaaa-bbbb-cccc",
        "source": "osv",
        "package": "pkg",
        "version": "1.0.0",
        "repo": "repo-one",
        "repo_path": "/tmp/repo-one",
        "ecosystem": "PyPI",
        "severity": "HIGH",
        "fixed": [],
        "patched_version": None,
        "classification": "high_without_patch",
        "aliases": [],
        "summary": "example vulnerability",
        "url": "https://osv.dev/vulnerability/GHSA-aaaa-bbbb-cccc",
        "urls": ["https://osv.dev/vulnerability/GHSA-aaaa-bbbb-cccc"],
    }
    finding.update(overrides)
    return finding


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class CveScannerTest(unittest.TestCase):
    def test_manifest_kind_and_forbidden_paths(self):
        self.assertEqual(cw.manifest_kind("requirements-dev.txt"), "requirements")
        self.assertEqual(cw.manifest_kind("Dockerfile.prod"), "dockerfile")
        self.assertEqual(cw.manifest_kind("docker-compose.yml"), "compose")
        self.assertIsNone(cw.manifest_kind("README.md"))
        for path in (".env", "app/.env.local", "app/foo.env", ".secrets/key",
                     ".ssh/id_rsa", "id_rsa", "cert.pem", "cert.p12"):
            self.assertTrue(cw.is_forbidden_path(path), path)
        self.assertFalse(cw.is_forbidden_path("app/requirements.txt"))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "real.txt"
            target.write_text("x", encoding="utf-8")
            link = Path(tmp) / "link.txt"
            link.symlink_to(target)
            self.assertTrue(cw.is_forbidden_path(link))

    def test_parsers_and_manifest_errors(self):
        self.assertEqual(
            cw.parse_manifest("requirements", "requests==2.31.0\n# c\nFlask==3.0.0\n"),
            [("flask", "3.0.0"), ("requests", "2.31.0")])
        pyproject = (
            "[project]\ndependencies = [\n  \"requests==2.31.0\",\n]\n"
            "[tool.poetry.dependencies]\npython = \"^3.11\"\nDjango = \"^5.0.0\"\n")
        parsed = cw.parse_manifest("pyproject", pyproject)
        self.assertIn(("requests", "2.31.0"), parsed)
        self.assertIn(("Django", "5.0.0"), parsed)
        lock = {"packages": {"node_modules/a": {"name": "a", "version": "1.0.0"},
                             "node_modules/b": {"version": "2.0.0"}}}
        self.assertEqual(
            cw.parse_manifest("package-lock", json.dumps(lock)),
            [("a", "1.0.0"), ("b", "2.0.0")])
        v1 = {"dependencies": {"c": {"version": "3.0.0",
                                     "dependencies": {"d": {"version": "4.0.0"}}}}}
        self.assertEqual(
            cw.parse_manifest("package-lock", json.dumps(v1)),
            [("c", "3.0.0"), ("d", "4.0.0")])
        self.assertEqual(
            cw.parse_manifest("package-json", json.dumps({
                "dependencies": {"x": "^1.2.3", "y": "workspace:*"}})),
            [("x", "1.2.3")])
        self.assertEqual(
            cw.parse_manifest("dockerfile",
                              "FROM python:3.11-slim AS base\nFROM base\n"),
            [("python", "3.11-slim")])
        self.assertEqual(
            cw.parse_manifest("compose", "services:\n  a:\n    image: nginx:1.25\n"),
            [("nginx", "1.25")])
        self.assertEqual(cw.parse_manifest("package-json", "{bad"), [])
        self.assertEqual(cw.parse_manifest("unknown-kind", "x"), [])

    def test_discover_and_scan_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            app = root / "app-one"
            app.mkdir(parents=True)
            (app / "requirements.txt").write_text("demo-lib==1.2.3\n", encoding="utf-8")
            (app / ".env").write_text("X=1\n", encoding="utf-8")
            (app / "requirements-link.txt").symlink_to(app / "requirements.txt")
            nested = app / "sub"
            nested.mkdir()
            (nested / "package.json").write_text(
                json.dumps({"dependencies": {"widget": "2.0.0"}}), encoding="utf-8")
            scan = cw.scan_roots([root])
            self.assertEqual(scan["files"], 2)
            self.assertEqual(scan["skipped"], 1)
            self.assertEqual(scan["counts"],
                             {"requirements": 1, "package-json": 1})
            names = {(p["repo"], p["name"], p["version"]) for p in scan["packages"]}
            self.assertEqual(names, {
                ("app-one", "demo-lib", "1.2.3"), ("app-one", "widget", "2.0.0")})
            self.assertEqual(cw.read_manifest(app / ".env"), None)
            self.assertEqual(cw.discover([Path(tmp) / "missing"])[0], [])

    def test_cvss_severity_fixed_and_findings(self):
        vector = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"
        self.assertEqual(cw.cvss3_score(vector), 9.8)
        self.assertIsNone(cw.cvss3_score("not-a-vector"))
        self.assertEqual(cw.severity_from_vuln({
            "database_specific": {"severity": "CRITICAL"}}), "CRITICAL")
        self.assertEqual(cw.severity_from_vuln({
            "severity": [{"score": "7.5"}]}), "HIGH")
        self.assertIsNone(cw.severity_from_vuln({
            "severity": [{"score": 4.0}]}))
        vuln = {
            "id": "GHSA-demo", "aliases": ["CVE-2026-1111"],
            "affected": [{"package": {"name": "Demo_Lib", "ecosystem": "PyPI"},
                          "ranges": [{"events": [{"fixed": "1.2.4"}]}]}],
            "database_specific": {"severity": "HIGH"},
            "summary": "demo",
        }
        occurrence = {"ecosystem": "PyPI", "name": "demo-lib",
                      "version": "1.2.3", "repo": "repo-one"}
        finding = cw.build_finding(vuln, occurrence, "HIGH")
        self.assertEqual(finding["cve_id"], "CVE-2026-1111")
        self.assertEqual(finding["classification"], "patched")
        self.assertIn("https://nvd.nist.gov/vuln/detail/CVE-2026-1111",
                      finding["urls"])
        merged = {}
        cw.merge_finding(merged, finding)
        cw.merge_finding(merged, make_finding(
            key=finding["key"], severity="CRITICAL", fixed=[], patched_version=None))
        self.assertEqual(merged[finding["key"]]["severity"], "CRITICAL")
        results = cw.findings_from_results(
            [occurrence], {("PyPI", "demo-lib", "1.2.3"): [vuln]})
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["cve_id"], "CVE-2026-1111")
        self.assertEqual(cw.unique_queries([occurrence, occurrence]),
                         [("PyPI", "demo-lib", "1.2.3")])

    def test_osv_query_and_detail_cache(self):
        detail = {
            "id": "GHSA-demo", "aliases": ["CVE-2026-2222"],
            "affected": [{"package": {"name": "demo-lib", "ecosystem": "PyPI"},
                          "ranges": [{"events": [{"fixed": "1.2.4"}]}]}],
            "database_specific": {"severity": "HIGH"},
        }

        def opener(request, timeout):
            if "querybatch" in request.full_url:
                return FakeResponse({"results": [{"vulns": [{"id": "GHSA-demo"}]}]})
            return FakeResponse(detail)

        results, errors = cw.query_osv(
            [("PyPI", "demo-lib", "1.2.3")], opener=opener, sleep=lambda s: None)
        self.assertEqual(errors, [])
        self.assertEqual(results[("PyPI", "demo-lib", "1.2.3")][0]["id"], "GHSA-demo")

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.json"
            self.assertTrue(cw.save_detail_cache(
                cache_path, {"GHSA-demo": detail}, {"GHSA-demo": 100.0},
                now_ts=150.0, ttl=100))
            cache, times = cw.load_detail_cache(cache_path, now_ts=160.0, ttl=100)
            self.assertIn("GHSA-demo", cache)
            self.assertEqual(times["GHSA-demo"], 100.0)
            stale, _ = cw.load_detail_cache(cache_path, now_ts=1000.0, ttl=100)
            self.assertEqual(stale, {})

        failing = lambda request, timeout: FakeResponse({"unexpected": True})
        results, errors = cw.query_osv(
            [("PyPI", "demo-lib", "1.2.3")], opener=failing,
            sleep=lambda s: None)
        self.assertTrue(errors)
        self.assertEqual(results[("PyPI", "demo-lib", "1.2.3")], [])
        self.assertEqual(cw.fetch_json(
            "https://example.invalid",
            opener=lambda request, timeout: (_ for _ in ()).throw(
                TimeoutError("x")), retries=0), None)

    def test_service_and_trivy_helpers(self):
        services = {"caddy": "v2.7.6", "other": "1.0"}
        occurrences = cw.service_occurrences(services)
        self.assertEqual(len(occurrences), 1)
        self.assertEqual(occurrences[0]["package"] if "package" in occurrences[0]
                         else occurrences[0]["name"],
                         "github.com/caddyserver/caddy/v2")
        payload = {"Results": [{"Vulnerabilities": [{
            "VulnerabilityID": "CVE-2026-3333", "Severity": "HIGH",
            "PkgName": "demo", "InstalledVersion": "1.0",
            "FixedVersion": "1.1", "Title": "demo"}]}]}
        found = cw.parse_trivy_json(json.dumps(payload))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["classification"], "patched")
        self.assertEqual(cw.trivy_scan_images([], which=lambda name: None),
                         {"status": "absent", "findings": [], "errors": []})
        self.assertEqual(cw.render_summary({
            "files_scanned": 0, "packages": 0, "images": [],
            "active": 0, "new": [], "new_critical": [],
            "state_written": False, "dry": True,
            "trivy": {"status": "absent"}, "services": {},
            "reminders": [], "escalations": [], "task_hooks": [],
            "resolved": [], "findings": [], "errors": []}).splitlines()[0],
            "CVE watch: files 0, packages 0, images 0, active 0 "
            "(new 0, new CRITICAL 0)")


class CveClosedLoopTest(unittest.TestCase):
    def _paths(self, tmp):
        return Path(tmp) / "state.json", Path(tmp) / "journal.log"

    def test_first_seen_reminders_every_24h_and_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, journal_path = self._paths(tmp)
            sent = []
            finding = make_finding()
            cfg = make_cfg()
            first = cw.run_loop(
                [finding], state_path=state_path, journal_path=journal_path,
                now=NOW, config=cfg,
                sender=lambda target, text: sent.append((target, text)) or True)
            self.assertEqual(len(sent), 1)
            self.assertEqual(first["active"], 1)
            self.assertEqual(first["new"][0]["key"], finding["key"])
            state = cw.load_state(state_path)
            entry = state["active"][finding["key"]]
            self.assertEqual(entry["first_seen_at"], cw.common.iso(NOW))
            self.assertEqual(entry["last_reminded_at"], cw.common.iso(NOW))
            journal_text = journal_path.read_text(encoding="utf-8")
            self.assertIn("NEW HIGH", journal_text)

            sent.clear()
            same_day = cw.run_loop(
                [finding], state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(hours=1), config=cfg,
                sender=lambda target, text: sent.append((target, text)) or True)
            self.assertEqual(sent, [])
            self.assertEqual(same_day["new"], [])
            self.assertEqual(
                cw.load_state(state_path)["active"][finding["key"]]["first_seen_at"],
                cw.common.iso(NOW))

            next_day = cw.run_loop(
                [finding], state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(hours=24), config=cfg,
                sender=lambda target, text: sent.append((target, text)) or True)
            self.assertEqual(len(sent), 1)
            self.assertEqual(len(next_day["reminders"]), 1)
            entry = cw.load_state(state_path)["active"][finding["key"]]
            self.assertEqual(entry["first_seen_at"], cw.common.iso(NOW))
            self.assertEqual(entry["last_reminded_at"],
                             cw.common.iso(NOW + timedelta(hours=24)))

            resolved = cw.run_loop(
                [], state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(hours=25), config=cfg, sender=lambda t, m: True)
            self.assertEqual(resolved["resolved"], [finding["key"]])
            self.assertEqual(cw.load_state(state_path)["active"], {})
            self.assertIn("RESOLVED", journal_path.read_text(encoding="utf-8"))

    def test_failed_reminder_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, journal_path = self._paths(tmp)
            finding = make_finding()
            cfg = make_cfg()
            cw.run_loop([finding], state_path=state_path,
                        journal_path=journal_path, now=NOW, config=cfg,
                        sender=lambda target, text: False)
            entry = cw.load_state(state_path)["active"][finding["key"]]
            self.assertIsNone(entry["last_reminded_at"])
            report = cw.run_loop(
                [finding], state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(minutes=5), config=cfg,
                sender=lambda target, text: True)
            self.assertEqual(len(report["reminders"]), 1)
            entry = cw.load_state(state_path)["active"][finding["key"]]
            self.assertEqual(entry["last_reminded_at"],
                             cw.common.iso(NOW + timedelta(minutes=5)))

    def test_task_hook_dedup_active_repos_and_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, journal_path = self._paths(tmp)
            critical = make_finding(
                key="CVE-2026-0002|pkg|repo-one",
                cve_id="CVE-2026-0002", severity="CRITICAL",
                classification="no_patch")
            patched_high = make_finding(
                key="CVE-2026-0003|pkg|repo-one",
                cve_id="CVE-2026-0003", severity="HIGH",
                classification="patched", patched_version="1.0.1")
            unpatched_high = make_finding()
            archived = make_finding(
                key="CVE-2026-0004|pkg|repo-archive",
                cve_id="CVE-2026-0004", repo="repo-archive",
                severity="CRITICAL", classification="no_patch")
            hooked = []
            cfg = make_cfg(active_repos=["repo-one"], remind_seconds=10 ** 6)
            findings = [critical, patched_high, unpatched_high, archived]
            report = cw.run_loop(
                findings, state_path=state_path, journal_path=journal_path,
                now=NOW, config=cfg, sender=lambda target, text: True,
                task_hook=lambda payload: hooked.append(payload) or True)
            self.assertEqual({item["key"] for item in report["task_hooks"]},
                             {critical["key"], patched_high["key"]})
            self.assertEqual({item["reason"] for item in hooked},
                             {"critical", "patched_high"})
            state = cw.load_state(state_path)
            self.assertEqual(set(state["task_hooks"]),
                             {critical["key"], patched_high["key"]})
            self.assertIn("task_created_at",
                          state["active"][critical["key"]])

            hooked.clear()
            cw.run_loop(
                findings, state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(minutes=5), config=cfg,
                sender=lambda target, text: True,
                task_hook=lambda payload: hooked.append(payload) or True)
            self.assertEqual(hooked, [])

            retry_key = "CVE-2026-0005|pkg|repo-one"
            retry = make_finding(
                key=retry_key, cve_id="CVE-2026-0005", severity="HIGH",
                classification="patched", patched_version="2.0.0")
            attempts = []

            def flaky_hook(payload):
                attempts.append(payload["reason"])
                return len(attempts) > 1

            cw.run_loop(
                [retry], state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(minutes=10), config=cfg,
                sender=lambda target, text: True, task_hook=flaky_hook)
            self.assertNotIn(retry_key, cw.load_state(state_path)["task_hooks"])
            cw.run_loop(
                [retry], state_path=state_path, journal_path=journal_path,
                now=NOW + timedelta(minutes=15), config=cfg,
                sender=lambda target, text: True, task_hook=flaky_hook)
            self.assertIn(retry_key, cw.load_state(state_path)["task_hooks"])
            self.assertEqual(attempts, ["patched_high", "patched_high"])

    def test_escalation_thresholds_and_batching(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, journal_path = self._paths(tmp)
            critical = make_finding(
                key="CVE-2026-0010|pkg|repo-one",
                cve_id="CVE-2026-0010", severity="CRITICAL",
                classification="no_patch")
            patched_high = make_finding(
                key="CVE-2026-0011|pkg|repo-one",
                cve_id="CVE-2026-0011", severity="HIGH",
                classification="patched", patched_version="1.0.1")
            unpatched_high = make_finding()
            cfg = make_cfg(
                remind_seconds=100, critical_escalate_seconds=100,
                patched_high_escalate_seconds=300,
                escalation_dedup_seconds=100)
            sent = []

            def sender(target, text):
                sent.append((target, text))
                return True

            findings = [critical, patched_high, unpatched_high]
            cw.run_loop(findings, state_path=state_path,
                        journal_path=journal_path, now=NOW, config=cfg,
                        sender=sender)
            self.assertEqual([target for target, _ in sent], ["target-a"])
            sent.clear()

            at_101 = NOW + timedelta(seconds=101)
            report = cw.run_loop(findings, state_path=state_path,
                                 journal_path=journal_path, now=at_101,
                                 config=cfg, sender=sender)
            self.assertEqual(len(report["escalations"]), 1)
            self.assertEqual(report["escalations"][0]["keys"], [critical["key"]])
            self.assertIn("ESCALATION", report["escalations"][0]["text"])
            self.assertNotIn(patched_high["cve_id"],
                             report["escalations"][0]["text"])
            self.assertEqual(sorted(target for target, _ in sent),
                             ["target-a", "target-esc"])
            state = cw.load_state(state_path)
            self.assertEqual(state["active"][critical["key"]]["last_escalated_at"],
                             cw.common.iso(at_101))
            self.assertIsNone(
                state["active"][patched_high["key"]]["last_escalated_at"])
            sent.clear()

            at_301 = NOW + timedelta(seconds=301)
            later = cw.run_loop(findings, state_path=state_path,
                                journal_path=journal_path, now=at_301,
                                config=cfg, sender=sender)
            self.assertEqual(len(later["escalations"]), 1)
            self.assertEqual(
                set(later["escalations"][0]["keys"]),
                {critical["key"], patched_high["key"]})
            self.assertIn("ESCALATION: 2", later["escalations"][0]["text"])
            self.assertNotIn(unpatched_high["cve_id"],
                             later["escalations"][0]["text"])

            cfg_direct = make_cfg(
                critical_escalate_seconds=100,
                patched_high_escalate_seconds=300)
            entry = {"first_seen_at": cw.common.iso(NOW),
                     "severity": "CRITICAL", "classification": "no_patch"}
            self.assertIsNone(cw._escalation_reason(
                entry, NOW + timedelta(seconds=100), cfg_direct))
            self.assertIsNotNone(cw._escalation_reason(
                entry, NOW + timedelta(seconds=101), cfg_direct))
            entry_high = {"first_seen_at": cw.common.iso(NOW),
                          "severity": "HIGH", "classification": "patched"}
            self.assertIsNone(cw._escalation_reason(
                entry_high, NOW + timedelta(seconds=300), cfg_direct))
            self.assertIsNotNone(cw._escalation_reason(
                entry_high, NOW + timedelta(seconds=301), cfg_direct))

    def test_dry_and_fatal_do_not_write_or_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, journal_path = self._paths(tmp)
            calls = []
            finding = make_finding(severity="CRITICAL", classification="no_patch")
            cfg = make_cfg()
            dry = cw.run_loop(
                [finding], state_path=state_path, journal_path=journal_path,
                now=NOW, dry=True, config=cfg,
                sender=lambda target, text: calls.append(target) or True,
                task_hook=lambda payload: calls.append("hook") or True)
            self.assertFalse(dry["state_written"])
            self.assertFalse(state_path.exists())
            self.assertEqual(calls, [])
            fatal = cw.run_loop(
                [finding], state_path=state_path, journal_path=journal_path,
                now=NOW, fatal=True, config=cfg,
                sender=lambda target, text: calls.append(target) or True,
                task_hook=lambda payload: calls.append("hook") or True)
            self.assertFalse(fatal["state_written"])
            self.assertFalse(state_path.exists())
            self.assertEqual(calls, [])

    def test_run_once_scans_osv_and_updates_closed_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            repo = root / "repo-one"
            repo.mkdir(parents=True)
            (repo / "requirements.txt").write_text("demo-lib==1.2.3\n", encoding="utf-8")
            state_path = Path(tmp) / "state.json"
            journal_path = Path(tmp) / "journal.log"
            cache_path = Path(tmp) / "cache.json"
            detail = {
                "id": "GHSA-demo-1111", "aliases": ["CVE-2026-1111"],
                "affected": [{"package": {"name": "demo-lib", "ecosystem": "PyPI"},
                              "ranges": [{"events": [{"fixed": "1.2.4"}]}]}],
                "severity": [{"score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
                "summary": "critical demo",
            }

            def opener(request, timeout):
                if "querybatch" in request.full_url:
                    return FakeResponse({"results": [{
                        "vulns": [{"id": "GHSA-demo-1111"}]}]})
                return FakeResponse(detail)

            hooked = []
            sent = []
            cfg = make_cfg(active_repos=["repo-one"], scan_services=False)
            report = cw.run_once(
                roots=[root], state_path=state_path, journal_path=journal_path,
                now=NOW, opener=opener, config=cfg, cache_path=cache_path,
                sender=lambda target, text: sent.append((target, text)) or True,
                task_hook=lambda payload: hooked.append(payload) or True)
            self.assertEqual(report["files_scanned"], 1)
            self.assertEqual(report["packages"], 1)
            self.assertEqual(report["errors"], [])
            self.assertEqual(len(report["findings"]), 1)
            self.assertEqual(report["findings"][0]["severity"], "CRITICAL")
            self.assertEqual(len(report["task_hooks"]), 1)
            self.assertEqual(hooked[0]["repo"], "repo-one")
            self.assertEqual(len(sent), 1)
            self.assertTrue(cache_path.exists())
            self.assertIn("NEW CRITICAL",
                          journal_path.read_text(encoding="utf-8"))
            entry = cw.load_state(state_path)["active"][
                report["findings"][0]["key"]]
            self.assertEqual(entry["first_seen_at"], cw.common.iso(NOW))

    def test_run_once_osv_error_preserves_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            repo = root / "repo-one"
            repo.mkdir(parents=True)
            (repo / "requirements.txt").write_text("demo-lib==1.2.3\n", encoding="utf-8")
            state_path = Path(tmp) / "state.json"
            journal_path = Path(tmp) / "journal.log"
            failing = lambda request, timeout: (_ for _ in ()).throw(
                TimeoutError("offline"))
            with patch.object(cw, "fetch_json", return_value=None):
                report = cw.run_once(
                    roots=[root], state_path=state_path,
                    journal_path=journal_path, now=NOW, opener=failing,
                    config=make_cfg(),
                    cache_path=Path(tmp) / "cache.json")
            self.assertFalse(report["state_written"])
            self.assertTrue(report["errors"])
            self.assertFalse(state_path.exists())


class CveCliTest(unittest.TestCase):
    def test_cli_dry_json_and_out_and_error_log_trim(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            state_path = Path(tmp) / "state.json"
            journal_path = Path(tmp) / "journal.log"
            cache_path = Path(tmp) / "cache.json"
            out_path = Path(tmp) / "report.json"
            err_log = Path(tmp) / "err.log"
            err_log.write_bytes(b"x" * 100)
            self.assertTrue(cw.trim_error_log(err_log, 20))
            self.assertLessEqual(err_log.stat().st_size, 10 + 1)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cw.main([
                    "--dry", "--json", "--root", str(empty),
                    "--state", str(state_path), "--journal", str(journal_path),
                    "--cache", str(cache_path), "--out", str(out_path),
                    "--err-log", str(err_log)])
            self.assertEqual(rc, 0)
            report = json.loads(buf.getvalue())
            self.assertTrue(report["dry"])
            self.assertEqual(report["findings"], [])
            self.assertTrue(out_path.exists())
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8"))["dry"],
                             True)

    def test_default_config_has_no_private_defaults(self):
        cfg = cw.default_config()
        self.assertEqual(cfg["recipients"], {})
        self.assertEqual(cfg["roots"], [])
        self.assertIsNone(cfg["active_repos"])
        self.assertIsNone(cfg["task_hook"])
        self.assertIsNone(cfg["escalation_recipient"])
        self.assertEqual(cw.resolve_state_path(None, cfg).name, "cve_watch.json")

    def test_config_file_and_env_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "watch.json"
            cfg_path.write_text(json.dumps({
                "roots": ["/tmp/example-root"],
                "thresholds": {"remind_seconds": 123},
                "recipients": {"team-a": "target-a"},
            }), encoding="utf-8")
            env = {
                "CVE_WATCH_CONFIG": str(cfg_path),
                "CVE_WATCH_REMIND_SECONDS": "456",
                "CVE_WATCH_ACTIVE_REPOS": "repo-one,repo-two",
                "CVE_WATCH_REPO_OWNERS": json.dumps({"repo-one": "team-a"}),
                "CVE_WATCH_RECIPIENTS": json.dumps({"team-a": "target-b"}),
                "CVE_WATCH_TASK_HOOK": "echo hook",
                "CVE_WATCH_SEND_CMD": "echo send",
            }
            with patch.dict(os.environ, env, clear=True):
                cfg = cw.load_config()
        self.assertEqual(cfg["remind_seconds"], 456)
        self.assertEqual(cfg["active_repos"], ["repo-one", "repo-two"])
        self.assertEqual(cfg["repo_owners"], {"repo-one": "team-a"})
        self.assertEqual(cfg["recipients"], {"team-a": "target-b"})
        self.assertEqual(cfg["task_hook"], ["echo", "hook"])
        self.assertEqual(cfg["send_command"], ["echo", "send"])
        self.assertEqual(cw.target_for_repo("repo-one", cfg), "target-b")
        self.assertIsNone(cw.target_for_repo("unknown", cw.default_config()))
        self.assertTrue(cw.is_active_repo("any", cw.default_config()))
        self.assertFalse(cw.is_active_repo("other", cfg))

    def test_task_hook_command_and_paths(self):
        payload = {"key": "k", "severity": "CRITICAL"}
        self.assertFalse(cw.call_task_hook(None, payload))
        self.assertTrue(cw.call_task_hook(
            [sys.executable, "-c", "import sys; sys.stdin.read()"], payload))
        self.assertFalse(cw.call_task_hook(
            [sys.executable, "-c", "import sys; sys.exit(1)"], payload))
        with tempfile.TemporaryDirectory() as tmp:
            cfg = cw.default_config()
            state = cw.resolve_state_path(Path(tmp) / "s.json", cfg)
            self.assertEqual(state.name, "s.json")
            self.assertEqual(cw.resolve_journal_path(
                Path(tmp) / "j.log", cfg).name, "j.log")
            self.assertEqual(cw.resolve_roots([tmp], cfg)[0],
                             Path(tmp).resolve())


if __name__ == "__main__":
    unittest.main()
