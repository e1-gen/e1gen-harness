"""Secret detection and redaction guard.

Identifies credentials, private keys, and API tokens in code and logs without
printing secret values. All findings are identified by kind, span, and a 12-char
digest of their SHA-256 hash.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Iterator, NamedTuple


class SecretFinding(NamedTuple):
    kind: str
    start: int
    end: int
    digest: str


class _Rule(NamedTuple):
    kind: str
    pattern: re.Pattern
    needles: tuple[str, ...] = ()


def _rx(pattern: str, flags: int = 0) -> re.Pattern:
    return re.compile(pattern, flags)


RULES: tuple[_Rule, ...] = (
    # Private Key PEM blocks
    _Rule("private_key", _rx(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----[\s\S]+?-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), ("-----BEGIN",)),
    # JWT tokens
    _Rule("jwt", _rx(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), ("eyJ",)),
    # Telegram Bot Token
    _Rule("telegram_bot_token", _rx(r"\b\d{7,10}:AA[A-Za-z0-9_-]{33}\b"), (":AA",)),
    # Anthropic API Key (must be checked before generic openai sk-)
    _Rule("anthropic_key", _rx(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"), ("sk-ant-",)),
    # OpenAI API Key (exclude sk-ant-)
    _Rule("openai_key", _rx(r"\bsk-(?!ant-)(?:proj-|live-)?[A-Za-z0-9_-]{24,}\b"), ("sk-",)),
    # GitHub Personal Access Token (classic and fine-grained)
    _Rule("github_pat", _rx(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b")),
    _Rule("github_fine_grained", _rx(r"\bgithub_pat_[A-Za-z0-9_]{82}\b"), ("github_pat_",)),
    # AWS Access Key ID & Secret Key
    _Rule("aws_access_key", _rx(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    # Google API Key / OAuth client secret
    _Rule("google_api_key", _rx(r"\bAIza[0-9A-Za-z-_]{35}\b"), ("AIza",)),
    _Rule("google_client_secret", _rx(r"\bGOCSPX-[A-Za-z0-9_-]{24,}\b"), ("GOCSPX-",)),
    # Slack Bot / User Token
    _Rule("slack_token", _rx(r"\bxox[baprs]-[0-9]{10,13}-[0-9]{10,13}[a-zA-Z0-9-]*\b"), ("xox",)),
)


def hash12(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()[:12]


def find_secrets(text: str) -> list[SecretFinding]:
    """Scan text and return detected secrets with safe 12-char digests."""
    findings: list[SecretFinding] = []
    occupied: list[tuple[int, int]] = []

    for rule in RULES:
        if rule.needles and not any(needle in text for needle in rule.needles):
            continue

        for match in rule.pattern.finditer(text):
            start, end = match.span()
            # Prevent overlapping hits
            if any(s <= start < e or s < end <= e for s, e in occupied):
                continue

            val = match.group(0)
            digest = hash12(val)
            findings.append(SecretFinding(kind=rule.kind, start=start, end=end, digest=digest))
            occupied.append((start, end))

    findings.sort(key=lambda x: x.start)
    return findings


def redact(text: str) -> str:
    """Replace all secrets in text with safe placeholders [REDACTED:kind:hash12]."""
    findings = find_secrets(text)
    if not findings:
        return text

    parts: list[str] = []
    last_idx = 0
    for f in findings:
        parts.append(text[last_idx:f.start])
        parts.append(f"[REDACTED:{f.kind}:{f.digest}]")
        last_idx = f.end
    parts.append(text[last_idx:])
    return "".join(parts)


def scan_file(path: str | os.PathLike) -> list[SecretFinding]:
    """Scan a single file for secrets."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        return find_secrets(content)
    except OSError:
        return []


def _collect_files_to_scan(
    root_path: str | os.PathLike,
    exclude_dirs: tuple[str, ...],
) -> list[str]:
    target_files: list[str] = []
    for root, dirs, files in os.walk(root_path):
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        for file_name in files:
            target_files.append(os.path.join(root, file_name))
    return target_files


def scan_directory(
    root_path: str | os.PathLike,
    exclude_dirs: tuple[str, ...] = (".git", "__pycache__", ".venv", "venv", "node_modules", "target", ".metrics"),
) -> dict[str, list[SecretFinding]]:
    """Scan an entire directory recursively, returning a map of file_path -> findings."""
    results: dict[str, list[SecretFinding]] = {}
    for full_path in _collect_files_to_scan(root_path, exclude_dirs):
        findings = scan_file(full_path)
        if findings:
            results[full_path] = findings
    return results
