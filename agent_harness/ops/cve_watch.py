#!/usr/bin/env python3
"""Portable closed-loop CVE watcher.

Scans configured repository roots for lock/manifest files (Python, Node,
Dockerfile/compose), queries OSV.dev in batches with a file TTL cache, and
tracks active HIGH/CRITICAL findings with a closed lifecycle:

* ``first_seen_at`` is preserved while a finding remains active.
* Reminders are re-sent every 24h (configurable) while active.
* A deduplicated task hook fires for CRITICAL and patched HIGH findings in
  active repositories.
* Escalation fires for CRITICAL older than 24h and patched HIGH older than 72h.

Recipients, roots, active repositories, hook command, thresholds and the
delivery command are configured via JSON config and environment variables.
Secrets are never read: .env files, secret directories, private keys and
symlinks are skipped.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from agent_harness.ops import common

OSV_API = "https://api.osv.dev/v1"
DEFAULT_ROOTS = ()
MAX_BYTES = 2 * 1024 * 1024
BATCH_SIZE = 200
TIMEOUT = 15
RETRIES = 2
CACHE_NAME = "cve_watch.cache.json"
DETAIL_TTL = 24 * 60 * 60
ERR_LOG_MAX_BYTES = 1024 * 1024
SEND_TIMEOUT = 60
SERVICE_REPO = "services"
SERVICE_OSV = {
    "caddy": {"ecosystem": "Go", "name": "github.com/caddyserver/caddy/v2",
              "prefix": "v"},
}
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__", "target", "dist",
    "build", ".metrics", "vendor", ".secrets", ".ssh",
})
EXACT_KINDS = {
    "pyproject.toml": "pyproject",
    "poetry.lock": "poetry",
    "uv.lock": "uv",
    "Pipfile.lock": "pipfile",
    "package-lock.json": "package-lock",
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "package.json": "package-json",
}
ECOSYSTEMS = {
    "requirements": "PyPI", "pyproject": "PyPI", "poetry": "PyPI",
    "uv": "PyPI", "pipfile": "PyPI",
    "package-lock": "npm", "pnpm": "npm", "yarn": "npm", "package-json": "npm",
}
DOCKER_KINDS = ("dockerfile", "compose")
SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "MODERATE": 2, "HIGH": 3, "CRITICAL": 4}
SERVICES = (
    ("caddy", ["caddy", "version"]),
    ("nginx", ["nginx", "-v"]),
    ("python3", ["python3", "--version"]),
)
PRIVATE_KEY_RE = re.compile(
    r"^(?:id_(?:rsa|dsa|ecdsa|ed25519)(?:\..+)?|.+\.(?:pem|key|p12|pfx))$", re.I)
CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,}$")
VERSION_RE = re.compile(r"\d+\.\d+(?:\.\d+)?")
CVSS3_AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
CVSS3_AC = {"L": 0.77, "H": 0.44}
CVSS3_UI = {"N": 0.85, "R": 0.62}
CVSS3_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}
CVSS3_PR_U = {"N": 0.85, "L": 0.62, "H": 0.27}
CVSS3_PR_C = {"N": 0.85, "L": 0.68, "H": 0.5}

DEFAULT_CONFIG = {
    "roots": [],
    "recipients": {},
    "repo_owners": {},
    "default_owner": "default",
    "default_recipient": None,
    "escalation_recipient": None,
    "active_repos": None,
    "task_hook": None,
    "send_command": list(common.DEFAULT_SEND_COMMAND),
    "scan_services": False,
    "remind_seconds": 24 * 3600,
    "critical_escalate_seconds": 24 * 3600,
    "patched_high_escalate_seconds": 72 * 3600,
    "escalation_dedup_seconds": 24 * 3600,
    "state_path": None,
    "journal_path": None,
}
_NUMERIC_ENV = {
    "CVE_WATCH_REMIND_SECONDS": "remind_seconds",
    "CVE_WATCH_CRITICAL_ESCALATE_SECONDS": "critical_escalate_seconds",
    "CVE_WATCH_PATCHED_HIGH_ESCALATE_SECONDS": "patched_high_escalate_seconds",
    "CVE_WATCH_ESCALATION_DEDUP_SECONDS": "escalation_dedup_seconds",
}
_STRING_ENV = {
    "CVE_WATCH_DEFAULT_OWNER": "default_owner",
    "CVE_WATCH_DEFAULT_RECIPIENT": "default_recipient",
    "CVE_WATCH_ESCALATION_RECIPIENT": "escalation_recipient",
    "CVE_WATCH_STATE": "state_path",
    "CVE_WATCH_JOURNAL": "journal_path",
}


def default_config():
    return json.loads(json.dumps(DEFAULT_CONFIG))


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


def _apply_env_maps(config):
    for env_name, key in (
            ("CVE_WATCH_RECIPIENTS", "recipients"),
            ("CVE_WATCH_REPO_OWNERS", "repo_owners")):
        value = common.env_json(env_name)
        if isinstance(value, dict):
            config[key] = {str(k): str(v) for k, v in value.items()}


def _apply_env_lists(config):
    for env_name, key in (
            ("CVE_WATCH_ROOTS", "roots"),
            ("CVE_WATCH_ACTIVE_REPOS", "active_repos")):
        value = common.env_list(env_name)
        if value is not None:
            config[key] = value
    _apply_env_maps(config)
    for env_name, key in (
            ("CVE_WATCH_TASK_HOOK", "task_hook"),
            ("CVE_WATCH_SEND_CMD", "send_command")):
        raw = os.environ.get(env_name)
        if raw and raw.strip():
            parsed = common.parse_command(raw)
            if parsed:
                config[key] = parsed


def load_config(path=None):
    config = default_config()
    config_path = path or os.environ.get("CVE_WATCH_CONFIG")
    if config_path:
        data = common.load_json(config_path, {})
        if isinstance(data, dict):
            _merge_config_data(config, data)
    for env_name, key in _STRING_ENV.items():
        raw = os.environ.get(env_name)
        if raw is not None and raw.strip():
            config[key] = raw.strip()
    for env_name, key in _NUMERIC_ENV.items():
        config[key] = common.env_int(env_name, config[key])
    _apply_env_lists(config)
    return config


def resolve_state_path(state_path, config):
    raw = state_path or os.environ.get("CVE_WATCH_STATE") or config.get("state_path")
    return Path(raw) if raw else Path.cwd() / "state" / "cve_watch.json"


def resolve_journal_path(journal_path, config):
    raw = (journal_path or os.environ.get("CVE_WATCH_JOURNAL")
           or config.get("journal_path"))
    return Path(raw) if raw else Path.cwd() / "state" / "cve_watch.log"


def resolve_roots(roots, config):
    if roots is not None:
        return [Path(os.path.abspath(os.path.expanduser(str(root))))
                for root in roots]
    configured = config.get("roots") if config else None
    if isinstance(configured, list) and configured:
        return [Path(os.path.abspath(os.path.expanduser(str(root))))
                for root in configured]
    return [Path.cwd()]


# --- discovery and secret exclusion ---------------------------------------

def manifest_kind(name):
    if name in EXACT_KINDS:
        return EXACT_KINDS[name]
    if name.startswith("requirements") and name.endswith(".txt"):
        return "requirements"
    if name.startswith("Dockerfile"):
        return "dockerfile"
    if name.startswith("docker-compose") and name.endswith((".yml", ".yaml")):
        return "compose"
    return None


def is_forbidden_path(path):
    p = Path(os.path.abspath(os.path.expanduser(str(path))))
    parts = [part.lower() for part in p.parts]
    if ".secrets" in parts or ".ssh" in parts:
        return True
    if any(part == ".env" or part.startswith(".env.") or part.endswith(".env")
           for part in parts):
        return True
    if PRIVATE_KEY_RE.match(p.name):
        return True
    return p.is_symlink()


def _root_repo(root_path, path):
    if (root_path / ".git").exists():
        return root_path.name, root_path
    rel = path.relative_to(root_path)
    if len(rel.parts) > 1:
        return rel.parts[0], root_path / rel.parts[0]
    return root_path.name, root_path


def _walk_dirs(dirpath, dirnames):
    keep = []
    for name in sorted(dirnames):
        candidate = Path(dirpath) / name
        if name in SKIP_DIRS or is_forbidden_path(candidate):
            continue
        keep.append(name)
    return keep


def discover(root_paths):
    files, skipped = [], 0
    for raw in root_paths:
        root = Path(os.path.abspath(os.path.expanduser(str(raw))))
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = _walk_dirs(dirpath, dirnames)
            for fname in sorted(filenames):
                kind = manifest_kind(fname)
                if not kind:
                    continue
                path = Path(dirpath) / fname
                if is_forbidden_path(path) or not path.is_file():
                    skipped += 1
                    continue
                repo, repo_path = _root_repo(root, path)
                files.append({
                    "repo": repo, "repo_path": str(repo_path),
                    "path": str(path), "kind": kind})
    return files, skipped


def read_manifest(path, max_bytes=MAX_BYTES):
    try:
        p = Path(path)
        if is_forbidden_path(p) or p.stat().st_size > max_bytes:
            return None
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# --- manifest parsers ------------------------------------------------------

def _dep_pin(spec):
    m = re.match(
        r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([0-9][^;\s\"']*)",
        spec)
    return (m.group(1), m.group(2)) if m else None


def parse_requirements(text):
    out = set()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        m = re.match(
            r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([0-9][^\s;\\]*)",
            line)
        if m:
            out.add((m.group(1).lower(), m.group(2)))
    return sorted(out)


def _pyproject_strings(line, out):
    for match in re.finditer(r"[\"']([^\"']+)[\"']", line):
        pin = _dep_pin(match.group(1))
        if pin:
            out.add(pin)


def _pyproject_poetry_line(line, out):
    m = re.match(
        r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*=\s*[\"']([\^~=]?)([0-9][^\"']*)[\"']",
        line)
    if not m or m.group(1).lower() == "python":
        return
    if re.match(r"^[0-9]+(?:\.[0-9]+)*(?:[A-Za-z0-9.+-]*)$", m.group(3)):
        out.add((m.group(1), m.group(3)))


def parse_pyproject(text):
    out, section, array_mode = set(), "", False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section, array_mode = line.strip("[]").strip(), False
            continue
        if re.match(r"^dependencies\s*=\s*\[", line):
            array_mode = True
        if array_mode or "dependencies" in section:
            _pyproject_strings(line, out)
        if "dependencies" in section:
            _pyproject_poetry_line(line, out)
        if array_mode and "]" in line:
            array_mode = False
    return sorted(out)


def parse_toml_packages(text):
    out = set()
    for chunk in re.split(r"(?m)^\s*\[\[package\]\]\s*$", text)[1:]:
        name = re.search(r'(?m)^\s*name\s*=\s*"([^"]+)"', chunk)
        ver = re.search(r'(?m)^\s*version\s*=\s*"([^"]+)"', chunk)
        if name and ver:
            out.add((name.group(1), ver.group(1)))
    return sorted(out)


def parse_pipfile_lock(text):
    data = json.loads(text)
    out = set()
    if not isinstance(data, dict):
        return []
    for group in ("default", "develop"):
        for name, val in (data.get(group) or {}).items():
            if isinstance(val, dict) and isinstance(val.get("version"), str):
                out.add((name.lower(), val["version"].lstrip("=")))
    return sorted(out)


def _walk_npm_deps(deps, out):
    for name, val in deps.items():
        if not isinstance(val, dict):
            continue
        if val.get("version"):
            out.add((name, str(val["version"])))
        _walk_npm_deps(val.get("dependencies") or {}, out)


def parse_package_lock(text):
    data = json.loads(text)
    out = set()
    if not isinstance(data, dict):
        return []
    for key, val in (data.get("packages") or {}).items():
        if not key or not isinstance(val, dict) or not val.get("version"):
            continue
        name = val.get("name") or key.rsplit("node_modules/", 1)[-1]
        out.add((name, str(val["version"])))
    if not data.get("packages"):
        _walk_npm_deps(data.get("dependencies") or {}, out)
    return sorted(out)


def parse_pnpm_lock(text):
    out, section = set(), None
    for line in text.splitlines():
        if line and not line[0].isspace():
            section = line.split(":", 1)[0].strip()
            continue
        if section != "packages":
            continue
        m = re.match(
            r"^\s{2,}'?/?((?:@[^@/\s']+/)?[^@\s'(]+)[@/]([0-9][^\s'(:]*)", line)
        if m:
            out.add((m.group(1), m.group(2)))
    return sorted(out)


def parse_yarn_lock(text):
    out, names = set(), None
    for line in text.splitlines():
        if re.match(r"^\S.*:$", line) and not line.startswith("#"):
            names = set()
            for item in line[:-1].split(","):
                name = item.strip().replace('"', "").rsplit("@", 1)[0]
                if name:
                    names.add(name)
            continue
        m = re.match(r"^ {2}version:? \"?([^\"\s]+)\"?", line)
        if m and names:
            for name in names:
                out.add((name, m.group(1)))
            names = None
    return sorted(out)


def _normalize_npm_spec(spec):
    if not isinstance(spec, str):
        return None
    m = re.match(
        r"^[\^~=v><\s]*(\d+(?:\.\d+)*(?:[-+][A-Za-z0-9.-]+)?)$", spec.strip())
    return m.group(1) if m else None


def parse_package_json(text):
    data = json.loads(text)
    out = set()
    if not isinstance(data, dict):
        return []
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, spec in (data.get(group) or {}).items():
            version = _normalize_npm_spec(spec)
            if version:
                out.add((name, version))
    return sorted(out)


def parse_image_ref(image):
    img = str(image).strip().strip("'\"")
    if img.lower() == "scratch":
        return None
    name_part, _, digest = img.partition("@")
    last = name_part.rsplit("/", 1)[-1]
    if ":" in last:
        name, tag = name_part.rsplit(":", 1)
    else:
        name, tag = name_part, digest
    if not name or "$" in name:
        return None
    return name, tag.strip()


def parse_dockerfile(text):
    out, aliases = set(), set()
    text = re.sub(r"\\\s*\n", " ", text)
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        m = re.match(
            r"(?i)^FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line)
        if not m:
            continue
        image, alias = m.group(1), m.group(2)
        ref = parse_image_ref(image)
        if ref and image.lower() not in aliases:
            out.add(ref)
        if alias:
            aliases.add(alias.lower())
    return sorted(out)


def parse_compose(text):
    out = set()
    for raw in text.splitlines():
        m = re.match(r"^\s*image:\s*['\"]?([^'\"#\s]+)['\"]?\s*(?:#.*)?$", raw)
        if m:
            ref = parse_image_ref(m.group(1))
            if ref:
                out.add(ref)
    return sorted(out)


PARSERS = {
    "requirements": parse_requirements,
    "pyproject": parse_pyproject,
    "poetry": parse_toml_packages,
    "uv": parse_toml_packages,
    "pipfile": parse_pipfile_lock,
    "package-lock": parse_package_lock,
    "pnpm": parse_pnpm_lock,
    "yarn": parse_yarn_lock,
    "package-json": parse_package_json,
}


def parse_manifest(kind, text):
    try:
        if kind == "dockerfile":
            return parse_dockerfile(text)
        if kind == "compose":
            return parse_compose(text)
        parser = PARSERS.get(kind)
        return parser(text) if parser else []
    except (ValueError, TypeError, KeyError):
        return []


def scan_roots(roots, max_bytes=MAX_BYTES):
    files, skipped = discover(roots)
    packages, images, counts, errors = [], [], {}, []
    seen_pkg, seen_img = set(), set()
    for rec in files:
        text = read_manifest(rec["path"], max_bytes)
        if text is None:
            errors.append(f"read: {rec['repo']}/{Path(rec['path']).name}")
            continue
        entries = parse_manifest(rec["kind"], text)
        counts[rec["kind"]] = counts.get(rec["kind"], 0) + 1
        for name, version in entries:
            if rec["kind"] in DOCKER_KINDS:
                image = f"{name}:{version}" if version else name
                key = (rec["repo"], image)
                if key not in seen_img:
                    seen_img.add(key)
                    images.append({
                        "repo": rec["repo"], "repo_path": rec["repo_path"],
                        "image": image})
            else:
                eco = ECOSYSTEMS[rec["kind"]]
                key = (rec["repo"], eco, name, version)
                if key not in seen_pkg:
                    seen_pkg.add(key)
                    packages.append({
                        "repo": rec["repo"], "repo_path": rec["repo_path"],
                        "ecosystem": eco, "name": name, "version": version})
    return {
        "files": len(files), "skipped": skipped, "counts": counts,
        "packages": packages, "images": images, "errors": errors}


# --- services and optional Trivy ------------------------------------------

def service_versions(which=None, runner=None):
    which = shutil.which if which is None else which
    runner = subprocess.run if runner is None else runner
    out = {}
    for name, cmd in SERVICES:
        exe = which(cmd[0])
        if not exe:
            continue
        try:
            res = runner(
                [exe] + cmd[1:], capture_output=True, text=True, timeout=5)
            match = VERSION_RE.search(
                (res.stdout or "") + "\n" + (res.stderr or ""))
            out[name] = match.group(0) if match else "unknown"
        except (OSError, subprocess.SubprocessError):
            out[name] = "unknown"
    return out


def service_occurrences(services):
    out = []
    for service in sorted(services or {}):
        spec = SERVICE_OSV.get(service)
        raw = str((services or {}).get(service) or "").lstrip("v")
        if not spec or not VERSION_RE.fullmatch(raw):
            continue
        out.append({
            "name": spec["name"],
            "version": spec["prefix"] + raw,
            "repo": SERVICE_REPO,
            "repo_path": "",
            "ecosystem": spec["ecosystem"],
            "service": service,
        })
    return out


def _trivy_head(vuln):
    sev = str(vuln.get("Severity") or "").upper()
    vid = str(vuln.get("VulnerabilityID") or "")
    if sev not in ("HIGH", "CRITICAL") or not vid:
        return None
    return sev, vid


def _trivy_finding(vuln):
    if not isinstance(vuln, dict):
        return None
    head = _trivy_head(vuln)
    if not head:
        return None
    sev, vid = head
    fixed = vuln.get("FixedVersion") or None
    return {
        "cve_id": vid, "osv_id": None, "source": "trivy",
        "package": str(vuln.get("PkgName") or ""),
        "version": str(vuln.get("InstalledVersion") or ""),
        "severity": sev, "patched_version": fixed,
        "fixed": [fixed] if fixed else [],
        "classification": finding_classification(sev, fixed),
        "summary": str(vuln.get("Title") or "")[:300],
        "url": _osv_url(vid), "urls": finding_urls(vid, None),
    }


def parse_trivy_json(text):
    data = json.loads(text)
    out = []
    for result in data.get("Results") or []:
        if not isinstance(result, dict):
            continue
        for vuln in result.get("Vulnerabilities") or []:
            finding = _trivy_finding(vuln)
            if finding:
                out.append(finding)
    return out


def trivy_scan_images(images, runner=None, which=None):
    binary = (shutil.which if which is None else which)("trivy")
    if not binary:
        return {"status": "absent", "findings": [], "errors": []}
    runner = subprocess.run if runner is None else runner
    findings, errors = [], []
    for item in images:
        try:
            res = runner(
                [binary, "image", "--quiet", "--format", "json",
                 "--scanners", "vuln", item["image"]],
                capture_output=True, text=True, timeout=120)
            if res.returncode != 0:
                errors.append(f"trivy rc={res.returncode}")
                continue
            for finding in parse_trivy_json(res.stdout or "{}"):
                finding.update({
                    "repo": item["repo"], "repo_path": item.get("repo_path", "")})
                finding["key"] = finding_key(
                    finding["cve_id"], finding["package"], finding["repo"])
                findings.append(finding)
        except (OSError, subprocess.SubprocessError, ValueError):
            errors.append("trivy error")
    return {"status": "ran", "findings": findings, "errors": errors}


# --- OSV.dev API ----------------------------------------------------------

def _open_json(url, payload, opener, timeout):
    opener = urllib.request.urlopen if opener is None else opener
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"User-Agent": "agent-harness-cve-watch/1.0"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with opener(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_json(url, payload=None, opener=None, timeout=TIMEOUT, retries=RETRIES,
               sleep=time.sleep):
    for attempt in range(retries + 1):
        try:
            return _open_json(url, payload, opener, timeout)
        except (OSError, ValueError, urllib.error.URLError):
            if attempt < retries:
                sleep(0.5 * (attempt + 1))
    return None


def _fresh_cache_entry(vid, entry, now_ts, ttl):
    if not isinstance(entry, dict):
        return None
    vuln, at = entry.get("vuln"), entry.get("at")
    if not isinstance(vuln, dict) or not isinstance(at, (int, float)):
        return None
    age = now_ts - at
    if age < 0 or age > ttl:
        return None
    return str(vid), vuln, float(at)


def load_detail_cache(path, now_ts, ttl=DETAIL_TTL):
    data = common.load_json(path, {})
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return {}, {}
    cache, times = {}, {}
    for vid, entry in entries.items():
        fresh = _fresh_cache_entry(vid, entry, now_ts, ttl)
        if fresh:
            key, vuln, at = fresh
            cache[key] = vuln
            times[key] = at
    return cache, times


def save_detail_cache(path, cache, times, now_ts, ttl=DETAIL_TTL):
    entries = {}
    for vid, vuln in cache.items():
        if not isinstance(vuln, dict):
            continue
        at = times.get(vid, now_ts)
        if isinstance(at, (int, float)) and 0 <= now_ts - at <= ttl:
            entries[str(vid)] = {"at": at, "vuln": vuln}
    try:
        common.write_json_atomic(path, {"version": 1, "entries": entries})
    except OSError:
        return False
    return True


def _vuln_detail(vuln_id, item, opener, cache, sleep, errors=None):
    if vuln_id in cache:
        return cache[vuln_id]
    url = f"{OSV_API}/vulns/{urllib.parse.quote(vuln_id, safe='')}"
    detail = fetch_json(url, opener=opener, sleep=sleep)
    if isinstance(detail, dict):
        cache[vuln_id] = detail
        return detail
    if errors is not None:
        errors.append(f"OSV detail failed: {vuln_id}")
    return item if isinstance(item, dict) else {"id": vuln_id}


def _osv_batch(batch, opener, sleep):
    payload = {"queries": [
        {"package": {"ecosystem": eco, "name": name}, "version": ver}
        for eco, name, ver in batch
    ]}
    data = fetch_json(f"{OSV_API}/querybatch", payload, opener=opener, sleep=sleep)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return None
    return data["results"]


def _vulns_for_result(res, opener, cache, sleep, errors=None):
    out = []
    if not isinstance(res, dict):
        return out
    for item in res.get("vulns") or []:
        vid = item.get("id") if isinstance(item, dict) else None
        if vid:
            out.append(_vuln_detail(vid, item, opener, cache, sleep, errors))
    return out


def query_osv(queries, opener=None, cache=None, sleep=time.sleep):
    cache = {} if cache is None else cache
    results = {q: [] for q in queries}
    errors = []
    for start in range(0, len(queries), BATCH_SIZE):
        batch = list(queries[start:start + BATCH_SIZE])
        batch_results = _osv_batch(batch, opener, sleep)
        if batch_results is None:
            errors.append("OSV querybatch failed/timeout")
            continue
        for query, res in zip(batch, batch_results):
            results[query].extend(_vulns_for_result(
                res, opener, cache, sleep, errors))
    return results, errors


# --- CVSS, fixed versions and findings ------------------------------------

def cvss3_score(vector):
    metrics = {}
    for part in str(vector).split("/"):
        if ":" in part:
            key, value = part.split(":", 1)
            metrics[key] = value
    try:
        scope = metrics["S"]
        av = CVSS3_AV[metrics["AV"]]
        ac = CVSS3_AC[metrics["AC"]]
        ui = CVSS3_UI[metrics["UI"]]
        pr = (CVSS3_PR_C if scope == "C" else CVSS3_PR_U)[metrics["PR"]]
        cia = [CVSS3_CIA[metrics[k]] for k in ("C", "I", "A")]
    except KeyError:
        return None
    iss = 1 - (1 - cia[0]) * (1 - cia[1]) * (1 - cia[2])
    if scope == "U":
        impact = 6.42 * iss
    else:
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    impact = max(impact, 0.0)
    if impact == 0:
        return 0.0
    raw = min(impact + 8.22 * av * ac * pr * ui, 10)
    if scope == "C":
        raw = min(raw * 1.08, 10)
    return math.ceil((raw - 1e-10) * 10) / 10


def _numeric_score(score):
    if isinstance(score, (int, float)):
        return float(score)
    if not isinstance(score, str):
        return None
    text = score.strip()
    if text.upper().startswith("CVSS:"):
        return cvss3_score(text)
    try:
        return float(text)
    except ValueError:
        return None


def _max_cvss_score(vuln):
    score = None
    for item in vuln.get("severity") or []:
        if not isinstance(item, dict):
            continue
        value = _numeric_score(item.get("score"))
        if value is not None:
            score = value if score is None else max(score, value)
    return score


def _score_level(score):
    if score is None:
        return None
    if score >= 9.0:
        return "CRITICAL"
    if score >= 7.0:
        return "HIGH"
    return None


def _db_level(vuln):
    raw = vuln.get("database_specific")
    db = str(raw.get("severity") or "").upper() if isinstance(raw, dict) else ""
    return db if db in ("HIGH", "CRITICAL") else None


def severity_from_vuln(vuln):
    level = _score_level(_max_cvss_score(vuln))
    db_level = _db_level(vuln)
    if level == "CRITICAL" or db_level == "CRITICAL":
        return "CRITICAL"
    if level == "HIGH" or db_level == "HIGH":
        return "HIGH"
    return None


def normalize_package_name(ecosystem, name):
    low = str(name).lower()
    if str(ecosystem).lower() == "pypi":
        return re.sub(r"[-_.]+", "-", low)
    return low


def _affected_matches(affected, package, ecosystem):
    if not isinstance(affected, dict):
        return False
    pkg = affected.get("package")
    pkg_name = pkg.get("name", "") if isinstance(pkg, dict) else ""
    return normalize_package_name(ecosystem, pkg_name) == \
        normalize_package_name(ecosystem, package)


def _range_fixed(rng):
    out = set()
    if not isinstance(rng, dict):
        return out
    for event in rng.get("events") or []:
        if isinstance(event, dict) and event.get("fixed"):
            out.add(str(event["fixed"]))
    return out


def fixed_versions(vuln, package, ecosystem):
    fixed = set()
    for affected in vuln.get("affected") or []:
        if not _affected_matches(affected, package, ecosystem):
            continue
        for rng in affected.get("ranges") or []:
            fixed |= _range_fixed(rng)
    return sorted(fixed)


def primary_cve(vuln):
    for candidate in [vuln.get("id")] + list(vuln.get("aliases") or []):
        if CVE_RE.match(str(candidate or "")):
            return str(candidate)
    return str(vuln.get("id") or "")


def finding_key(cve_id, package, repo):
    return f"{cve_id}|{package}|{repo}"


def _osv_url(vuln_id):
    return f"https://osv.dev/vulnerability/{vuln_id}" if vuln_id else ""


def _direct_url(ident):
    if ident.startswith("GHSA-"):
        return f"https://github.com/advisories/{ident}"
    if CVE_RE.match(ident):
        return f"https://nvd.nist.gov/vuln/detail/{ident}"
    return None


def finding_urls(cve_id, osv_id, aliases=()):
    primary = osv_id or cve_id
    urls = [_osv_url(primary)] if primary else []
    for raw in [osv_id, cve_id, *(aliases or ())]:
        url = _direct_url(str(raw or ""))
        if url and url not in urls:
            urls.append(url)
    return urls


def item_urls(item):
    urls = item.get("urls")
    if isinstance(urls, list) and urls:
        return [str(url) for url in urls if isinstance(url, str)]
    aliases = item.get("aliases") or ()
    return finding_urls(item.get("cve_id", ""), item.get("osv_id"), aliases)


def finding_classification(severity, patched_version):
    if patched_version:
        return "patched"
    if str(severity).upper() == "HIGH":
        return "high_without_patch"
    return "no_patch"


def build_finding(vuln, occurrence, severity):
    fixed = fixed_versions(vuln, occurrence["name"], occurrence["ecosystem"])
    cve = primary_cve(vuln)
    vid = str(vuln.get("id") or cve)
    aliases = [str(alias) for alias in (vuln.get("aliases") or [])]
    patched = ", ".join(fixed) if fixed else None
    summary = str(vuln.get("summary") or vuln.get("details") or "")[:300]
    finding = {
        "key": finding_key(cve, occurrence["name"], occurrence["repo"]),
        "cve_id": cve, "osv_id": vid, "source": "osv",
        "package": occurrence["name"], "version": occurrence["version"],
        "repo": occurrence["repo"], "repo_path": occurrence.get("repo_path", ""),
        "ecosystem": occurrence["ecosystem"], "severity": severity,
        "fixed": fixed, "patched_version": patched,
        "classification": finding_classification(severity, patched),
        "aliases": aliases,
        "summary": summary,
        "url": _osv_url(vid), "urls": finding_urls(cve, vid, aliases),
    }
    if occurrence.get("service"):
        finding["service"] = occurrence["service"]
    return finding


def merge_finding(merged, finding):
    key = finding["key"]
    existing = merged.get(key)
    if existing is None:
        finding.setdefault("classification", finding_classification(
            finding.get("severity"), finding.get("patched_version")))
        merged[key] = finding
        return
    if SEVERITY_RANK.get(finding["severity"], 0) > SEVERITY_RANK.get(
            existing["severity"], 0):
        existing["severity"] = finding["severity"]
    fixed = sorted(set(existing.get("fixed") or []) | set(finding.get("fixed") or []))
    if fixed:
        existing["fixed"] = fixed
        existing["patched_version"] = ", ".join(fixed)
    existing["classification"] = finding_classification(
        existing.get("severity"), existing.get("patched_version"))


def findings_from_results(packages, results):
    merged = {}
    for pkg in packages:
        query = (pkg["ecosystem"], pkg["name"], pkg["version"])
        for vuln in results.get(query, []):
            severity = severity_from_vuln(vuln)
            if severity:
                merge_finding(merged, build_finding(vuln, pkg, severity))
    return sorted(merged.values(), key=lambda item: item["key"])


def unique_queries(packages):
    return sorted({
        (pkg["ecosystem"], pkg["name"], pkg["version"])
        for pkg in packages
        if pkg.get("ecosystem") and pkg.get("name") and pkg.get("version")
    })


# --- state, routing and closed-loop lifecycle -----------------------------

def empty_state():
    return {
        "version": 1, "updated_at": None, "active": {},
        "seen_keys": [], "task_hooks": {}, "summary": {},
    }


def _load_string_list(value):
    if not isinstance(value, list):
        return []
    return sorted({str(x) for x in value if isinstance(x, str)})


def _load_string_map(value):
    if not isinstance(value, dict):
        return {}
    return {
        str(k): str(v) for k, v in value.items() if isinstance(v, str)}


def load_state(path):
    data = common.load_json(path, {})
    if not isinstance(data, dict):
        return empty_state()
    state = empty_state()
    if isinstance(data.get("active"), dict):
        state["active"] = {
            str(k): v for k, v in data["active"].items() if isinstance(v, dict)}
    state["seen_keys"] = _load_string_list(data.get("seen_keys"))
    state["task_hooks"] = _load_string_map(data.get("task_hooks"))
    if isinstance(data.get("summary"), dict):
        state["summary"] = data["summary"]
    state["updated_at"] = data.get("updated_at")
    return state


def write_state(path, state):
    common.write_json_atomic(path, state)


def _iso_or_none(value):
    parsed = common.parse_time(value)
    return common.iso(parsed) if parsed else None


def prepare_active(findings, previous, now):
    prev_active = previous.get("active") or {}
    active = {}
    for item in findings:
        key = item["key"]
        prev = prev_active.get(key) or {}
        first = common.parse_time(prev.get("first_seen_at")) or now
        entry = dict(item)
        entry["first_seen_at"] = common.iso(first)
        entry["last_reminded_at"] = _iso_or_none(prev.get("last_reminded_at"))
        entry["last_escalated_at"] = _iso_or_none(prev.get("last_escalated_at"))
        if prev.get("task_created_at"):
            entry["task_created_at"] = _iso_or_none(prev.get("task_created_at"))
        active[key] = entry
    return active


def summarize_active(active):
    return {
        "active": len(active),
        "critical": sum(
            1 for item in active.values() if item.get("severity") == "CRITICAL"),
        "high": sum(
            1 for item in active.values() if item.get("severity") == "HIGH"),
    }


def diff_findings(findings, state):
    seen = set(state.get("seen_keys") or [])
    new = [item for item in findings if item["key"] not in seen]
    critical = [item for item in new if item.get("severity") == "CRITICAL"]
    return new, critical


def owner_for_repo(repo, config):
    owners = config.get("repo_owners") or {}
    if isinstance(owners, dict) and owners.get(repo):
        return str(owners[repo])
    return str(config.get("default_owner") or "default")


def target_for_repo(repo, config):
    recipients = config.get("recipients") or {}
    owner = owner_for_repo(repo, config)
    if isinstance(recipients, dict):
        for key in (repo, owner):
            if recipients.get(key):
                return str(recipients[key])
    target = config.get("default_recipient")
    return str(target) if target else None


def escalation_target_for(config):
    target = config.get("escalation_recipient")
    if target:
        return str(target)
    recipients = config.get("recipients") or {}
    if isinstance(recipients, dict) and recipients.get("escalation"):
        return str(recipients["escalation"])
    return None


def is_active_repo(repo, config):
    active = config.get("active_repos")
    if active is None:
        return True
    return str(repo) in {str(item) for item in active}


def _is_patched(finding):
    if finding.get("classification"):
        return finding.get("classification") == "patched"
    return bool(finding.get("patched_version"))


def task_worthy(finding, config):
    if not is_active_repo(finding.get("repo"), config):
        return False
    severity = str(finding.get("severity") or "").upper()
    if severity == "CRITICAL":
        return True
    return severity == "HIGH" and _is_patched(finding)


def task_payload(entry):
    fields = (
        "key", "cve_id", "osv_id", "source", "package", "version", "repo",
        "repo_path", "ecosystem", "severity", "patched_version",
        "classification", "first_seen_at", "url", "urls")
    payload = {field: entry[field] for field in fields if entry.get(field) is not None}
    severity = str(entry.get("severity") or "").upper()
    payload["reason"] = "critical" if severity == "CRITICAL" else "patched_high"
    return payload


def call_task_hook(hook, payload):
    if hook is None:
        return False
    if callable(hook):
        try:
            return bool(hook(payload))
        except Exception:
            return False
    argv = common.parse_command(hook)
    if not argv:
        return False
    try:
        result = subprocess.run(
            argv, input=json.dumps(payload, ensure_ascii=False),
            capture_output=True, text=True, timeout=SEND_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def run_task_hooks(active, hooks, now, config, task_hook):
    created = []
    for key in sorted(active):
        if key in hooks:
            continue
        entry = active[key]
        if not task_worthy(entry, config):
            continue
        if call_task_hook(task_hook, task_payload(entry)):
            stamp = common.iso(now)
            hooks[key] = stamp
            entry["task_created_at"] = stamp
            created.append({"key": key, "thread": target_for_repo(
                entry.get("repo"), config), "sent": True})
    return created


def _finding_line(entry):
    patch = entry.get("patched_version") or "-"
    links = " ".join(item_urls(entry))
    suffix = f" | {links}" if links else ""
    return (
        f"- [{entry.get('severity')}] {entry.get('cve_id')} "
        f"{entry.get('repo')} {entry.get('package')}={entry.get('version')} "
        f"-> {patch} [{entry.get('classification')}]{suffix}")


def format_reminder_message(entries, now):
    lines = [f"[cve-watch] active reminder: {len(entries)} finding(s)"]
    for entry in entries:
        first = common.parse_time(entry.get("first_seen_at")) or now
        age_hours = max(0.0, (now - first).total_seconds() / 3600)
        lines.append(f"{_finding_line(entry)} (first seen {age_hours:.1f}h ago)")
    return "\n".join(lines)


def format_escalation_message(items, now):
    lines = [f"[cve-watch] ESCALATION: {len(items)} finding(s)"]
    for entry, reason in items:
        first = common.parse_time(entry.get("first_seen_at")) or now
        age_hours = max(0.0, (now - first).total_seconds() / 3600)
        lines.append(
            f"{_finding_line(entry)} (active {age_hours:.1f}h; {reason})")
    return "\n".join(lines)


def _reminder_due(entry, now, config):
    last = common.parse_time(entry.get("last_reminded_at"))
    return last is None or (now - last).total_seconds() >= config["remind_seconds"]


def _send_reminders(active, now, config, sender):
    due_by_target = {}
    for key in sorted(active):
        entry = active[key]
        if not _reminder_due(entry, now, config):
            continue
        target = target_for_repo(entry.get("repo"), config)
        if not target:
            continue
        due_by_target.setdefault(target, []).append(entry)
    results = []
    for target in sorted(due_by_target):
        entries = due_by_target[target]
        text = format_reminder_message(entries, now)
        try:
            ok = bool(sender(target, text))
        except Exception:
            ok = False
        results.append({
            "thread": target, "keys": [entry["key"] for entry in entries],
            "sent": ok, "text": text})
        if not ok:
            continue
        stamp = common.iso(now)
        for entry in entries:
            entry["last_reminded_at"] = stamp
    return results


def _escalation_reason(entry, now, config):
    first = common.parse_time(entry.get("first_seen_at")) or now
    age = (now - first).total_seconds()
    severity = str(entry.get("severity") or "").upper()
    if severity == "CRITICAL":
        threshold = config["critical_escalate_seconds"]
        label = "CRITICAL"
    elif severity == "HIGH" and _is_patched(entry):
        threshold = config["patched_high_escalate_seconds"]
        label = "patched HIGH"
    else:
        return None
    if age <= threshold:
        return None
    return f"{label} active > {threshold / 3600:g}h"


def _escalation_due(entry, now, config):
    last = common.parse_time(entry.get("last_escalated_at"))
    if last is not None and \
            (now - last).total_seconds() < config["escalation_dedup_seconds"]:
        return None
    return _escalation_reason(entry, now, config)


def _send_escalations(active, now, config, sender):
    target = escalation_target_for(config)
    if not target:
        return []
    due = []
    for key in sorted(active):
        reason = _escalation_due(active[key], now, config)
        if reason is not None:
            due.append((active[key], reason))
    if not due:
        return []
    text = format_escalation_message(due, now)
    try:
        ok = bool(sender(target, text))
    except Exception:
        ok = False
    result = {
        "thread": target, "keys": [entry["key"] for entry, _ in due],
        "sent": ok, "text": text}
    if ok:
        stamp = common.iso(now)
        for entry, _ in due:
            entry["last_escalated_at"] = stamp
    return [result]


def _journal_lines(now, new, resolved):
    lines = [
        f"{common.iso(now)} NEW {item['severity']} {item['cve_id']} "
        f"{item['repo']} {item['package']}={item['version']} "
        f"patch={item.get('patched_version') or '-'}"
        for item in new
    ]
    lines.extend(f"{common.iso(now)} RESOLVED {key}" for key in resolved)
    return lines


def _empty_loop_report(now, dry, findings, new, active, resolved):
    return {
        "generated_at": common.iso(now), "dry": bool(dry),
        "state_written": False, "findings": findings, "new": new,
        "new_critical": [
            item for item in new if item.get("severity") == "CRITICAL"],
        "active": len(active), "resolved": resolved, "reminders": [],
        "escalations": [], "task_hooks": [], "alerts": [], "errors": [],
    }


def run_loop(findings, *, state_path, journal_path, now=None, dry=False,
             config=None, sender=None, task_hook=None, fatal=False):
    config = load_config() if config is None else config
    now = datetime.now(timezone.utc) if now is None else now
    previous = load_state(state_path)
    new, _ = diff_findings(findings, previous)
    active = prepare_active(findings, previous, now)
    resolved = sorted(set(previous["active"]) - set(active))
    if dry or fatal:
        return _empty_loop_report(now, dry, findings, new, active, resolved)
    state = {
        "version": 1, "updated_at": common.iso(now), "active": active,
        "seen_keys": sorted(set(previous["seen_keys"]) | set(active)),
        "task_hooks": dict(previous["task_hooks"]),
        "summary": summarize_active(active),
    }
    write_state(state_path, state)
    common.append_journal(journal_path, _journal_lines(now, new, resolved))
    send = sender if sender is not None else common.command_sender(
        config.get("send_command"))
    hooks_created = run_task_hooks(
        active, state["task_hooks"], now, config,
        task_hook if task_hook is not None else config.get("task_hook"))
    reminders = _send_reminders(active, now, config, send)
    escalations = _send_escalations(active, now, config, send)
    state["updated_at"] = common.iso(now)
    state["summary"] = summarize_active(active)
    write_state(state_path, state)
    return {
        "generated_at": common.iso(now), "dry": bool(dry),
        "state_written": True, "findings": findings, "new": new,
        "new_critical": [
            item for item in new if item.get("severity") == "CRITICAL"],
        "active": len(active), "resolved": resolved, "reminders": reminders,
        "escalations": escalations, "task_hooks": hooks_created,
        "alerts": reminders + escalations, "errors": [],
    }


# --- run, summary and CLI --------------------------------------------------

def _trivy_part(images, trivy_runner):
    if not images:
        return {"status": "absent", "findings": [], "errors": []}
    return trivy_scan_images(images, runner=trivy_runner)


def _collect(roots, max_bytes, opener, cache, trivy_runner, services=None):
    scan = scan_roots(roots, max_bytes=max_bytes)
    occurrences = list(scan["packages"]) + service_occurrences(services)
    results, osv_errors = query_osv(
        unique_queries(occurrences), opener=opener, cache=cache)
    findings = findings_from_results(occurrences, results)
    trivy = _trivy_part(scan["images"], trivy_runner)
    merged = {item["key"]: item for item in findings}
    for item in trivy["findings"]:
        merge_finding(merged, item)
    findings = sorted(merged.values(), key=lambda item: item["key"])
    return scan, findings, osv_errors, trivy


def _load_run_cache(state_path, cache, cache_path, cache_ttl, now_ts):
    cache_path = (state_path.with_name(CACHE_NAME) if cache_path is None
                  else Path(cache_path))
    if cache is None:
        cache, times = load_detail_cache(cache_path, now_ts, cache_ttl)
        return cache, times, cache_path
    return cache, {}, cache_path


def run_once(roots=None, state_path=None, journal_path=None, dry=False, opener=None,
             sender=None, now=None, max_bytes=MAX_BYTES, cache=None,
             trivy_runner=None, services=None, cache_path=None,
             cache_ttl=DETAIL_TTL, config=None, task_hook=None):
    config = load_config() if config is None else config
    now = datetime.now(timezone.utc) if now is None else now
    now_ts = now.timestamp()
    roots = resolve_roots(roots, config)
    state_path = resolve_state_path(state_path, config)
    journal_path = resolve_journal_path(journal_path, config)
    cache, times, cache_path = _load_run_cache(
        state_path, cache, cache_path, cache_ttl, now_ts)
    if services is None:
        services = service_versions() if config.get("scan_services") else {}
    scan, findings, osv_errors, trivy = _collect(
        roots, max_bytes, opener, cache, trivy_runner, services)
    if not dry and cache:
        save_detail_cache(cache_path, cache, times, now_ts, cache_ttl)
    report = run_loop(
        findings, state_path=state_path, journal_path=journal_path, now=now,
        dry=dry, config=config, sender=sender, task_hook=task_hook,
        fatal=bool(osv_errors))
    report.update({
        "roots": [str(root) for root in roots],
        "files_scanned": scan["files"],
        "skipped_forbidden": scan["skipped"],
        "manifest_counts": scan["counts"],
        "packages": len(scan["packages"]), "images": scan["images"],
        "services": services,
        "trivy": {
            "status": trivy["status"], "findings": len(trivy["findings"]),
            "errors": trivy["errors"]},
        "errors": list(scan["errors"]) + list(osv_errors) + list(trivy["errors"]),
    })
    return report


def render_summary(report):
    lines = [
        f"CVE watch: files {report['files_scanned']}, "
        f"packages {report['packages']}, images {len(report['images'])}, "
        f"active {report['active']} "
        f"(new {len(report['new'])}, new CRITICAL {len(report['new_critical'])})",
        f"state_written={report['state_written']} dry={report['dry']} "
        f"trivy={report['trivy']['status']} services={report['services']}",
        f"reminders={len(report['reminders'])} "
        f"escalations={len(report['escalations'])} "
        f"task_hooks={len(report['task_hooks'])} "
        f"resolved={len(report['resolved'])}",
    ]
    for item in report["findings"]:
        lines.append("  " + _finding_line(item))
    if report["errors"]:
        lines.append("Errors: " + "; ".join(
            str(error) for error in report["errors"][:5]))
    return "\n".join(lines)


def trim_error_log(path, max_bytes=ERR_LOG_MAX_BYTES):
    if max_bytes <= 0:
        return False
    try:
        with Path(path).open("r+b") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size <= max_bytes:
                return False
            keep = max(1, max_bytes // 2)
            handle.seek(size - keep)
            tail = handle.read(keep)
            handle.seek(0)
            handle.write(tail)
            handle.truncate(len(tail))
            return True
    except OSError:
        return False


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Portable closed-loop CVE watcher")
    parser.add_argument("--dry", action="store_true",
                        help="show report without writing state or sending alerts")
    parser.add_argument("--json", action="store_true", help="machine-readable JSON")
    parser.add_argument("--out", default="", help="write JSON preview to file")
    parser.add_argument("--root", action="append", default=[],
                        help="root directory to scan (repeatable)")
    parser.add_argument("--once", action="store_true",
                        help="single run (cron mode; always single-run)")
    parser.add_argument("--config", default=None, help="path to JSON config")
    parser.add_argument("--state", default=None, help="state JSON path")
    parser.add_argument("--journal", default=None, help="journal log path")
    parser.add_argument("--cache", default="", help="OSV detail cache path")
    parser.add_argument("--cache-ttl", type=int,
                        default=common.env_int("CVE_WATCH_CACHE_TTL", DETAIL_TTL))
    parser.add_argument("--err-log", default="", help="error log path")
    parser.add_argument("--err-log-max-bytes", type=int, default=ERR_LOG_MAX_BYTES)
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    args = parser.parse_args(argv)
    if not args.cache:
        args.cache = os.environ.get("CVE_WATCH_CACHE") or ""
    if not args.err_log:
        args.err_log = os.environ.get("CVE_WATCH_ERR_LOG") or ""
    return args


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    state_path = resolve_state_path(args.state, config)
    journal_path = resolve_journal_path(args.journal, config)
    cache_path = args.cache or str(state_path.with_name(CACHE_NAME))
    err_log = args.err_log or str(state_path.with_name("cve_watch.err"))
    trim_error_log(err_log, args.err_log_max_bytes)
    roots = args.root or None
    report = run_once(
        roots=roots, state_path=state_path, journal_path=journal_path,
        dry=args.dry, max_bytes=args.max_bytes, cache_path=cache_path,
        cache_ttl=args.cache_ttl, config=config)
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        out = Path(os.path.expanduser(args.out))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text if args.json else render_summary(report))
    return 0 if not report["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
