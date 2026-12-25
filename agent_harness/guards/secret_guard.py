"""Secret and PII detection/redaction guard.

Finds credentials, private keys, API tokens, public IPv4 addresses, IBANs, card
PANs, BSNs, international phone numbers, personal email addresses, and custom
terms loaded from an optional local file. Values are never returned: every
finding carries a kind, span, and a 12-char SHA-256 digest.

Custom terms are case-insensitive, at least four characters long, one per line;
blank lines and lines starting with ``#`` are ignored. A terms file is optional
and should live outside version control.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Iterable, NamedTuple

PLACEHOLDER = "[REDACTED:{kind}:{digest}]"
MIN_TERM_LEN = 4
DEFAULT_MAX_BYTES = 4 * 1024 * 1024
BINARY_PROBE_BYTES = 8192


class SecretFinding(NamedTuple):
    kind: str
    start: int
    end: int
    digest: str


class _Rule(NamedTuple):
    kind: str
    pattern: re.Pattern
    needles: tuple[str, ...] = ()
    group: int = 0
    priority: int = 80


class _Candidate(NamedTuple):
    kind: str
    start: int
    end: int
    value: str
    priority: int


def _rx(pattern: str, flags: int = 0) -> re.Pattern:
    return re.compile(pattern, flags)


RULES: tuple[_Rule, ...] = (
    _Rule("private_key", _rx(
        r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----[\s\S]+?"
        r"-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
        ("-----BEGIN",), priority=100),
    _Rule("jwt", _rx(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
          ("eyJ",), priority=90),
    _Rule("telegram_bot_token", _rx(r"\b\d{7,10}:AA[A-Za-z0-9_-]{33}\b"), (":AA",),
          priority=90),
    _Rule("google_client_secret", _rx(r"\bGOCSPX-[A-Za-z0-9_-]{20,}\b"),
          ("GOCSPX-",), priority=85),
    _Rule("google_access_token", _rx(r"\bya29\.[A-Za-z0-9_-]{20,}\b"),
          ("ya29.",), priority=85),
    _Rule("google_refresh_token", _rx(r"\b1//0[A-Za-z0-9_-]{20,}\b"),
          ("1//",), priority=85),
    _Rule("openrouter_key", _rx(r"\bsk-or-v1-[0-9a-f]{32,}\b"), ("sk-or-",), priority=86),
    _Rule("openrouter_key", _rx(r"\bsk-or-[A-Za-z0-9_-]{20,}\b"), ("sk-or-",), priority=86),
    _Rule("anthropic_key", _rx(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"), ("sk-ant-",), priority=85),
    _Rule("openai_key", _rx(r"\bsk-(?!ant-)(?:proj-|live-)?[A-Za-z0-9_-]{24,}\b"),
          ("sk-",), priority=80),
    _Rule("xai_key", _rx(r"\bxai-[A-Za-z0-9]{40,}\b"), ("xai-",), priority=80),
    _Rule("github_pat", _rx(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b")),
    _Rule("github_fine_grained", _rx(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
          ("github_pat_",)),
    _Rule("aws_access_key", _rx(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    _Rule("aws_secret_key", _rx(
        r"(?i)aws[_-]?(?:secret[_-]?)?access[_-]?key[\"'\s:=]{0,16}"
        r"([A-Za-z0-9/+=]{40})"), ("access",), group=1, priority=75),
    _Rule("fal_key", _rx(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        r":[0-9a-f]{32}\b"), priority=80),
    _Rule("google_api_key", _rx(r"\bAIza[0-9A-Za-z_-]{35}\b"), ("AIza",), priority=75),
    _Rule("slack_token", _rx(
        r"\bxox[baprs]-[0-9]{10,13}-[0-9]{10,13}[a-zA-Z0-9-]*\b"), ("xox",), priority=75),
    _Rule("url_key", _rx(
        r"(?i)[?&](?:key|api_?key|apikey|token|access_?token|auth_?token|secret|"
        r"client_?secret|password|passwd|pwd)=([^&#\s'\"<>\\]{8,})"), group=1,
        priority=30),
    _Rule("url_userinfo", _rx(r"://([^\s:/@\\]{1,80}):([^\s/@\\]{4,200})@"),
          group=2, priority=60),
    _Rule("bearer_token", _rx(r"(?i)Bearer\s+([A-Za-z0-9._~+/=-]{16,})"),
          group=1, priority=40),
)

_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
_IPV4_DNS = frozenset(
    ".".join(str(part) for part in octets)
    for octets in ((1, 1, 1, 1), (8, 8, 8, 8), (8, 8, 4, 4)))
_IPV4_VER_PREFIX = re.compile(r"(?i)(?:\bversion\b|\bver\b|\bv)\s*[:=]?\s*$")
_IPV4_OID_PREFIX = re.compile(r"(?i)(?:\boid\b|iso(?:\.\d+)*\.)\s*[:=]?\s*$")
_IPV4_CMP = ("==", "!=", ">=", "<=", "~=", "===")

_IBAN = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z]{2}\d{2}[A-Z0-9]{11,30}|"
    r"[A-Z]{2}\d{2}[ -]?(?:[A-Z0-9]{4}[ -]){2,7}[A-Z0-9]{1,4})(?![A-Za-z0-9])")
_IBAN_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")

_PAN_GROUPED = re.compile(
    r"(?<![\dA-Za-z-])(?:\d{4}(?:[ -]\d{4}){2,3}(?:[ -]\d{1,3})?|"
    r"\d{4}[ -]\d{6}[ -]\d{5})(?![\dA-Za-z-])")
_PAN_CONTIG = re.compile(r"(?<![\dA-Za-z])\d{13,19}(?![\dA-Za-z])")
_PAN_CONTEXT = re.compile(
    r"(?i)\b(?:card|card[_ -]?number|cardno|pan|visa|mastercard|maestro|amex|"
    r"american\s+express|discover|jcb|unionpay|credit|debit)\b")

_BSN = re.compile(r"(?<![\dA-Za-z])\d{8,9}(?![\dA-Za-z])")
_BSN_MARKER = re.compile(r"(?i)(?:\bbsn\b|burgerservicenummer)")

_PHONE_INTL = re.compile(r"(?<![\w+])\+[1-9][0-9() -]{5,22}[0-9](?![\w])")
_PHONE_DATE = re.compile(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}")
_PHONE_BYTE_UNIT = re.compile(
    r"^[\s`'\")\]]*(?:[BbБб]\b|bytes?\b|байт\w*)", re.IGNORECASE)

_EMAIL = re.compile(
    r"(?<![\w.%+-])([A-Za-z0-9._%+-]{1,64})@"
    r"([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?![\w.-])")
_EMAIL_SERVICE_LOCALS = frozenset({
    "info", "support", "admin", "hello", "contact", "security", "abuse",
    "postmaster", "webmaster", "git", "bot", "actions", "noreply", "no-reply",
    "mailer-daemon", "notifications", "newsletter", "press", "sales", "billing",
    "legal", "privacy", "team", "office",
})
_EMAIL_ALLOWED_DOMAINS = frozenset({
    "example.com", "example.org", "example.net", "users.noreply.github.com",
})
_EMAIL_RESERVED_SUFFIXES = (
    ".test", ".example", ".invalid", ".localhost", ".local", ".home",
    ".service", ".internal",
)
_PLACEHOLDER_SPAN = re.compile(r"\[REDACTED:[a-z_]+:[0-9a-f]{12}\]")


def hash12(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()[:12]


def _clean_terms(terms: Iterable[str] | None) -> tuple[str, ...]:
    found: dict[str, str] = {}
    for term in terms or ():
        if not isinstance(term, str):
            continue
        value = term.strip()
        if len(value) < MIN_TERM_LEN:
            continue
        found.setdefault(value.lower(), value)
    return tuple(sorted(found.values(), key=lambda item: (-len(item), item.lower())))


def load_terms_file(path: str | os.PathLike | None) -> tuple[str, ...]:
    """Load custom case-insensitive terms from a text file; missing file -> ()."""
    if not path:
        return ()
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, TypeError, ValueError):
        return ()
    terms = [line.strip() for line in lines
             if line.strip() and not line.strip().startswith("#")]
    return _clean_terms(terms)


load_terms = load_terms_file


def _resolve_terms(terms: Iterable[str] | None,
                   terms_file: str | os.PathLike | None) -> tuple[str, ...]:
    merged = list(load_terms_file(terms_file))
    if terms:
        merged.extend(_clean_terms(terms))
    return _clean_terms(merged)


def _inside(span: tuple[int, int], ranges: Iterable[tuple[int, int]]) -> bool:
    return any(start <= span[0] and span[1] <= end for start, end in ranges)


def _overlaps(span: tuple[int, int], ranges: Iterable[tuple[int, int]]) -> bool:
    return any(not (span[1] <= start or span[0] >= end) for start, end in ranges)


def _ipv4_octets_ok(value: str) -> bool:
    parts = value.split(".")
    if any(len(part) > 1 and part.startswith("0") for part in parts):
        return False
    return all(0 <= int(part) <= 255 for part in parts)


def _ipv4_public(value: str) -> bool:
    a, b, _c, _d = (int(part) for part in value.split("."))
    if value in _IPV4_DNS or a in (0, 10, 127):
        return False
    if a == 192 and b == 168:
        return False
    if a == 172 and 16 <= b <= 31:
        return False
    return not (a == 169 and b == 254)


def _ipv4_skip_context(text: str, start: int) -> bool:
    before = text[max(0, start - 24):start].rstrip()
    if before.endswith("+") or any(before.endswith(cmp) for cmp in _IPV4_CMP):
        return True
    return bool(_IPV4_VER_PREFIX.search(before) or _IPV4_OID_PREFIX.search(before))


def _public_ipv4_hits(text: str, blocked: list[tuple[int, int]]) -> list[_Candidate]:
    hits: list[_Candidate] = []
    for match in _IPV4.finditer(text):
        value = match.group()
        if _overlaps(match.span(), blocked) or not _ipv4_octets_ok(value):
            continue
        if not _ipv4_public(value) or _ipv4_skip_context(text, match.start()):
            continue
        hits.append(_Candidate("public_ipv4", match.start(), match.end(), value, 65))
    return hits


def _iban_ok(raw: str) -> bool:
    value = re.sub(r"[\s-]", "", raw).upper()
    if not _IBAN_SHAPE.match(value):
        return False
    remainder = 0
    for char in value[4:] + value[:4]:
        digits = char if char.isdigit() else str(ord(char) - 55)
        for digit in digits:
            remainder = (remainder * 10 + int(digit)) % 97
    return remainder == 1


def _iban_hits(text: str, blocked: list[tuple[int, int]]) -> list[_Candidate]:
    hits: list[_Candidate] = []
    for match in _IBAN.finditer(text):
        if _overlaps(match.span(), blocked) or not _iban_ok(match.group()):
            continue
        hits.append(_Candidate("iban", match.start(), match.end(), match.group(), 75))
    return hits


def _luhn_ok(digits: str) -> bool:
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        digit = int(char)
        if index % 2 == parity:
            digit *= 2
            if digit >= 10:
                digit -= 9
        total += digit
    return total % 10 == 0


def _pan_ok(raw: str) -> bool:
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 13 or len(digits) > 19 or len(set(digits)) < 2:
        return False
    return _luhn_ok(digits)


def _card_pan_hits(text: str, blocked: list[tuple[int, int]]) -> list[_Candidate]:
    hits: list[_Candidate] = []
    for match in _PAN_GROUPED.finditer(text):
        if _overlaps(match.span(), blocked) or not _pan_ok(match.group()):
            continue
        hits.append(_Candidate("card_pan", match.start(), match.end(), match.group(), 70))
    for match in _PAN_CONTIG.finditer(text):
        if _overlaps(match.span(), blocked) or not _pan_ok(match.group()):
            continue
        window = text[max(0, match.start() - 40):match.end() + 40]
        if _PAN_CONTEXT.search(window):
            hits.append(_Candidate("card_pan", match.start(), match.end(), match.group(), 70))
    return hits


def _bsn_ok(digits: str) -> bool:
    value = digits.zfill(9)
    if len(value) != 9 or len(set(value)) < 2:
        return False
    weighted = sum(int(value[i]) * (9 - i) for i in range(8)) - int(value[8])
    return weighted % 11 == 0


def _bsn_hits(text: str, blocked: list[tuple[int, int]]) -> list[_Candidate]:
    hits: list[_Candidate] = []
    for match in _BSN.finditer(text):
        if _overlaps(match.span(), blocked) or not _bsn_ok(match.group()):
            continue
        window = text[max(0, match.start() - 60):match.end() + 60]
        if _BSN_MARKER.search(window):
            hits.append(_Candidate("bsn", match.start(), match.end(), match.group(), 70))
    return hits


def _phone_ok(raw: str) -> bool:
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 9 or len(digits) > 15:
        return False
    if _PHONE_DATE.search(raw):
        return False
    if digits.startswith("1") and len(digits) != 11:
        return False
    return raw.count("(") == raw.count(")")


def _phone_hits(text: str, blocked: list[tuple[int, int]]) -> list[_Candidate]:
    hits: list[_Candidate] = []
    for match in _PHONE_INTL.finditer(text):
        if _overlaps(match.span(), blocked) or not _phone_ok(match.group()):
            continue
        if _PHONE_BYTE_UNIT.match(text[match.end():match.end() + 20]):
            continue
        hits.append(_Candidate("phone_intl", match.start(), match.end(), match.group(), 60))
    return hits


def _email_allowed(local: str, domain: str,
                   extra_domains: Iterable[str] | None = None) -> bool:
    local_l, domain_l = local.lower(), domain.lower()
    allowed = _EMAIL_ALLOWED_DOMAINS | {d.lower().lstrip("@")
                                        for d in (extra_domains or ())}
    if domain_l in allowed:
        return True
    if any(domain_l.endswith(suffix) for suffix in _EMAIL_RESERVED_SUFFIXES):
        return True
    if domain_l.endswith(".example.com"):
        return True
    if local_l in _EMAIL_SERVICE_LOCALS:
        return True
    return local_l.startswith(("noreply", "no-reply"))


def _email_hits(text: str, blocked: list[tuple[int, int]],
                extra_domains: Iterable[str] | None = None) -> list[_Candidate]:
    hits: list[_Candidate] = []
    for match in _EMAIL.finditer(text):
        tld = match.group(2).rsplit(".", 1)[1]
        if len(tld) < 2 or not tld.isalpha():
            continue
        if _overlaps(match.span(), blocked):
            continue
        if _email_allowed(match.group(1), match.group(2), extra_domains):
            continue
        hits.append(_Candidate("personal_email", match.start(), match.end(),
                               match.group(), 55))
    return hits


def _term_hits(text: str, terms: tuple[str, ...],
               blocked: list[tuple[int, int]]) -> list[_Candidate]:
    if not terms:
        return []
    pattern = re.compile("|".join(re.escape(term) for term in terms), re.IGNORECASE)
    skip = list(blocked) + [m.span() for m in _PLACEHOLDER_SPAN.finditer(text)]
    hits: list[_Candidate] = []
    for match in pattern.finditer(text):
        if not _overlaps(match.span(), skip):
            hits.append(_Candidate("owner_pii", match.start(), match.end(),
                                   match.group(0), 50))
    return hits


def _rule_may_match(rule: _Rule, text: str, lowered: str | None) -> bool:
    if not rule.needles:
        return True
    if rule.pattern.flags & re.IGNORECASE:
        haystack = text.lower() if lowered is None else lowered
        return any(needle.lower() in haystack for needle in rule.needles)
    return any(needle in text for needle in rule.needles)


def _generic_hits(text: str) -> list[_Candidate]:
    hits: list[_Candidate] = []
    lowered: str | None = None
    for rule in RULES:
        if rule.needles and rule.pattern.flags & re.IGNORECASE and lowered is None:
            lowered = text.lower()
        if not _rule_may_match(rule, text, lowered):
            continue
        for match in rule.pattern.finditer(text):
            value = match.group(rule.group)
            if not value:
                continue
            start, end = match.span(rule.group)
            hits.append(_Candidate(rule.kind, start, end, value, rule.priority))
    return hits


def _select(candidates: list[_Candidate]) -> list[SecretFinding]:
    ordered = sorted(enumerate(candidates),
                     key=lambda item: (-item[1].priority, item[1].start,
                                       item[1].end, item[0]))
    chosen: list[_Candidate] = []
    occupied: list[tuple[int, int]] = []
    for _index, item in ordered:
        if _overlaps((item.start, item.end), occupied):
            continue
        chosen.append(item)
        occupied.append((item.start, item.end))
    chosen.sort(key=lambda item: (item.start, item.end))
    return [SecretFinding(item.kind, item.start, item.end, hash12(item.value))
            for item in chosen]


def find_secrets(
    text: str,
    terms: Iterable[str] | None = None,
    terms_file: str | os.PathLike | None = None,
    allowed_email_domains: Iterable[str] | None = None,
) -> list[SecretFinding]:
    """Scan text and return non-overlapping findings with safe digests."""
    if not isinstance(text, str):
        return []
    generic = _generic_hits(text)
    blocked = [(item.start, item.end) for item in generic]
    resolved_terms = _resolve_terms(terms, terms_file)
    candidates = list(generic)
    candidates.extend(_public_ipv4_hits(text, blocked))
    candidates.extend(_iban_hits(text, blocked))
    candidates.extend(_card_pan_hits(text, blocked))
    candidates.extend(_bsn_hits(text, blocked))
    candidates.extend(_phone_hits(text, blocked))
    candidates.extend(_email_hits(text, blocked, allowed_email_domains))
    candidates.extend(_term_hits(text, resolved_terms, blocked))
    return _select(candidates)


def redact(
    text: str,
    terms: Iterable[str] | None = None,
    terms_file: str | os.PathLike | None = None,
    allowed_email_domains: Iterable[str] | None = None,
) -> str:
    """Replace all findings in text with safe placeholders."""
    findings = find_secrets(text, terms=terms, terms_file=terms_file,
                            allowed_email_domains=allowed_email_domains)
    if not findings:
        return text
    parts: list[str] = []
    last_idx = 0
    for finding in findings:
        parts.append(text[last_idx:finding.start])
        parts.append(PLACEHOLDER.format(kind=finding.kind, digest=finding.digest))
        last_idx = finding.end
    parts.append(text[last_idx:])
    return "".join(parts)


def _read_text_limited(
    path: str | os.PathLike,
    max_bytes: int | None,
) -> str | None:
    """Read a text file up to max_bytes; return None for binary or oversized files."""
    try:
        if max_bytes is not None and os.path.getsize(path) > max_bytes:
            return None
        with open(path, "rb") as handle:
            data = handle.read(BINARY_PROBE_BYTES)
            if b"\x00" in data:
                return None
            if max_bytes is None:
                data += handle.read()
            else:
                remaining = max_bytes - len(data)
                if remaining > 0:
                    data += handle.read(remaining)
    except OSError:
        return None
    return data.decode("utf-8", errors="ignore")


def scan_file(
    path: str | os.PathLike,
    terms: Iterable[str] | None = None,
    terms_file: str | os.PathLike | None = None,
    allowed_email_domains: Iterable[str] | None = None,
    max_bytes: int | None = DEFAULT_MAX_BYTES,
) -> list[SecretFinding]:
    """Scan a single text file; binary and oversized files are skipped."""
    content = _read_text_limited(path, max_bytes)
    if content is None:
        return []
    return find_secrets(content, terms=terms, terms_file=terms_file,
                        allowed_email_domains=allowed_email_domains)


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
    exclude_dirs: tuple[str, ...] = (
        ".git", "__pycache__", ".venv", "venv", "node_modules", "target", ".metrics",
    ),
    terms: Iterable[str] | None = None,
    terms_file: str | os.PathLike | None = None,
    allowed_email_domains: Iterable[str] | None = None,
    max_bytes: int | None = DEFAULT_MAX_BYTES,
) -> dict[str, list[SecretFinding]]:
    """Scan a directory tree, returning file_path -> findings."""
    results: dict[str, list[SecretFinding]] = {}
    resolved_terms = _resolve_terms(terms, terms_file)
    for full_path in _collect_files_to_scan(root_path, exclude_dirs):
        findings = scan_file(full_path, terms=resolved_terms, max_bytes=max_bytes,
                             allowed_email_domains=allowed_email_domains)
        if findings:
            results[full_path] = findings
    return results
