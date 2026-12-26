"""Shared helpers for portable operational watchers.

Time is handled in UTC by default; callers may pass aware datetimes with any
offset. State files are written atomically and secrets are scrubbed from all
human-readable excerpts.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TZ = timezone.utc
DEFAULT_SEND_COMMAND = ("bb", "thread", "tell", "{target}", "--message-file", "-")
SUMMARY_LIMIT = 240
SEND_TIMEOUT = 60

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(?:bearer|token|api[_-]?key|password|secret)\s*[=:]\s*\S+"),
    re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
)
_UUID_RE = re.compile(
    r"(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}(?:-[0-9a-f]{0,4}){0,2}(?:-[0-9a-f]{0,12})?",
    re.IGNORECASE)
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[t ]\d{2}:\d{2}(?::\d{2})?)?\b")
_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_NUM_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def parse_time(value, tz=DEFAULT_TZ):
    """Parse ISO timestamps; naive values are treated as ``tz``."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)


def iso(stamp):
    return stamp.isoformat(timespec="seconds")


def load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, (dict, list)) else default


def write_json_atomic(path, payload):
    """Write JSON through a temp file in the same directory + os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def append_journal(path, lines):
    if not lines:
        return
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass


def safe_excerpt(text, limit=SUMMARY_LIMIT):
    """Collapse whitespace, scrub secrets and bound length for messages."""
    value = str(text or "")
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub("<redacted>", value)
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def normalize_text(text):
    """Normalize text for stable dedup keys without leaking values."""
    value = str(text or "").casefold().replace("ё", "е")
    value = _UUID_RE.sub(" <id> ", value)
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub(" <redacted> ", value)
    value = _TIME_RE.sub(" <time> ", value)
    value = _DATE_RE.sub(" <date> ", value)
    value = _NUM_RE.sub(" <num> ", value)
    return re.sub(r"\s+", " ", value).strip()


def parse_command(value, default=None):
    """Accept an argv list, JSON list string or shell-quoted command string."""
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if isinstance(value, str) and value.strip():
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        return shlex.split(stripped)
    return list(default) if default else None


def env_json(name, default=None):
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except ValueError:
        return default
    return value if value is not None else default


def env_int(name, default):
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return default


def env_list(name, default=None):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    stripped = raw.strip()
    if stripped.startswith("["):
        parsed = env_json(name, None)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if str(item).strip()]
    return [item.strip() for item in re.split(r"[,;\n]", stripped) if item.strip()]


def command_sender(command, timeout=SEND_TIMEOUT):
    """Build a sender(target, text) using an argv template and stdin text."""
    argv = parse_command(command)
    if not argv:
        return lambda _target, _text: False

    def send(target, text):
        cmd = [
            part.replace("{target}", str(target)).replace("{message}", str(text))
            for part in argv
        ]
        try:
            result = subprocess.run(
                cmd, input=text, capture_output=True, text=True,
                timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    return send
