#!/usr/bin/env python3
"""Harness self-improvement loop: trace + tokens DB -> regression cases + audit.

Silent and local-only (no chat/TG messages):
  --dry-run  read-only preview; writes nothing;
  --apply    append new regression cases to ops/harness_eval_cases.jsonl and
             refresh state/harness_audit.md.

Acceptance gate for any harness rule/doc change:
  MiMo VERDICT: PASS + eval quality not lower + at least one metric strictly better
  (tokens, cache drops, peak context or reviewer cycles); otherwise rollback.
Ablation mode proposes removing old MD rules when metrics do not get worse.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRACE_PATH = ROOT / "state" / "harness_trace.jsonl"
DB_PATH = ROOT / "state" / "tokens" / "tokens.db"
CASES_PATH = ROOT / "ops" / "harness_eval_cases.jsonl"
AUDIT_PATH = ROOT / "state" / "harness_audit.md"
EVAL_RESULT_PATH = ROOT / "state" / "harness_eval_result.json"
METRIC_KEYS = ("tokens", "cache_drops", "peak_ctx", "cycles")
_VERDICT_LINE = re.compile(
    r"(?im)^\s*[*_`]*(?:mimo\s+)?verdict\s*[*_`]*\s*:\s*[*_`]*(pass|fail)\b"
)


def sha12(*parts) -> str:
    raw = "|".join(str(part) for part in parts)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:12]


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    decoder = json.JSONDecoder()
    for raw in path.read_text(errors="replace").split("\n"):
        if not raw.strip():
            continue
        try:
            value = decoder.decode(raw)
        except ValueError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


def _text_field(row: dict, key: str) -> str:
    value = row.get(key)
    return "" if value is None else str(value)


def _int_field(row: dict, key: str) -> int:
    value = row.get(key)
    return int(value) if value else 0


def _int_value(value) -> int:
    return int(value) if value else 0


def _trace_plain_case(row: dict, kind: str, stage: str) -> dict:
    return {"kind": kind, "stage": stage, "thread_id": _text_field(row, "thread_id"),
            "ts": _text_field(row, "ts")}


def _trace_bytes_case(row: dict, kind: str, stage: str) -> dict:
    case = _trace_plain_case(row, kind, stage)
    case.update({"tool_name": _text_field(row, "tool_name"),
                 "raw_bytes": _int_field(row, "raw_bytes"),
                 "sent_bytes": _int_field(row, "sent_bytes")})
    return case


def _trace_case(row: dict) -> dict | None:
    stage = _text_field(row, "stage")
    if stage == "extra_read":
        return _trace_bytes_case(row, "extra_read", stage)
    if stage == "tool_result" and row.get("truncated"):
        return _trace_bytes_case(row, "tool_output_bloat", stage)
    if stage.lower() in ("false_pause", "false-pause"):
        return _trace_plain_case(row, "false_pause", stage)
    if stage == "security_violation":
        return _trace_plain_case(row, "security_violation", stage)
    return None


def trace_leaks(trace_rows: list[dict], top: int = 20) -> list[dict]:
    cases = [case for case in (_trace_case(row) for row in trace_rows) if case]
    cases.sort(key=lambda item: (-item.get("raw_bytes", 0), item["kind"], item.get("ts", "")))
    return cases[:top] if top else cases


def _recent_fact_rows(db_path: Path) -> list:
    if not db_path.exists():
        return []
    conn = None
    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "select source, provider_session, ts, model, input, cache_read, cache_write "
            "from facts where estimated=0 and ts >= (strftime('%s','now') - 7*86400) "
            "order by source, provider_session, ts").fetchall()
    except sqlite3.Error:
        return []
    finally:
        if conn is not None:
            conn.close()


def _cache_drop_reason(prev, row) -> str:
    if prev is None:
        return "prefix"
    prev_ctx = _int_value(prev["input"]) + _int_value(prev["cache_read"]) + _int_value(prev["cache_write"])
    ctx = _int_value(row["input"]) + _int_value(row["cache_read"]) + _int_value(row["cache_write"])
    gap = _int_value(row["ts"]) - _int_value(prev["ts"])
    if prev_ctx and (prev_ctx - ctx) / prev_ctx > 0.4:
        return "compaction"
    return "idle" if gap > 300 else "prefix"


def _cache_drop_item(source: str, session: str, turn: int, row, prev) -> dict | None:
    inp, cache_read = _int_value(row["input"]), _int_value(row["cache_read"])
    denom = inp + cache_read
    hit = cache_read / denom if denom else 0.0
    if hit >= 0.5:
        return None
    return {"kind": "cache_drop", "reason": _cache_drop_reason(prev, row), "source": source,
            "session": session, "model": str(row["model"] or "?"), "turn": turn,
            "input": inp, "cache_read": cache_read}


def _session_cache_drops(source: str, session: str, calls: list) -> list[dict]:
    out, prev = [], None
    for turn, row in enumerate(calls, 1):
        if turn >= 3:
            item = _cache_drop_item(source, session, turn, row, prev)
            if item:
                out.append(item)
        prev = row
    return out


def db_cache_drops(db_path: Path, top: int = 20) -> list[dict]:
    by_session: dict = defaultdict(list)
    for row in _recent_fact_rows(db_path):
        by_session[(row["source"], row["provider_session"] or "")].append(row)
    drops = []
    for (source, session), calls in by_session.items():
        drops.extend(_session_cache_drops(source, session, calls))
    drops.sort(key=lambda item: (-item["input"], item["session"]))
    return drops[:top] if top else drops


def make_case(raw: dict) -> dict:
    kind = raw["kind"]
    ident = sha12(kind, raw.get("thread_id"), raw.get("session"), raw.get("ts"),
                  raw.get("raw_bytes"), raw.get("reason"), raw.get("tool_name"))
    case = {"id": ident, **raw, "source": "trace" if "thread_id" in raw else "tokens_db",
            "created": datetime.now().astimezone().date().isoformat(),
            "expect": {
                "extra_read": "soft hint after >2 full reads; no full re-read",
                "tool_output_bloat": "truncate to head+tail with spill path",
                "false_pause": "auto-reverse false pause and log",
                "security_violation": "zero secret leaks; guard blocks",
                "cache_drop": "cache hit >=50% after turn 2 or explained exception",
            }.get(kind, "no regression")}
    return case


def build_cases(trace_rows: list[dict], drops: list[dict], existing: list[dict],
                top: int = 20) -> tuple[list[dict], list[dict]]:
    known = {str(item.get("id")) for item in existing}
    generated = []
    for raw in trace_leaks(trace_rows, top) + db_cache_drops_from_rows(drops, top):
        case = make_case(raw)
        if case["id"] not in known:
            known.add(case["id"])
            generated.append(case)
    return generated, existing + generated


def db_cache_drops_from_rows(drops: list[dict], top: int) -> list[dict]:
    return drops[:top] if top else drops


def analyze(trace_rows: list[dict], drops: list[dict], existing: list[dict],
            top: int = 20) -> dict:
    generated, merged = build_cases(trace_rows, drops, existing, top)
    leaks = trace_leaks(trace_rows, top)
    counts = Counter(item["kind"] for item in leaks)
    drop_counts = Counter(item["reason"] for item in drops)
    return {"generated": generated, "cases_total": len(merged), "leaks": leaks,
            "leak_counts": dict(counts), "drop_counts": dict(drop_counts),
            "drops": drops}


def evaluate_ablation(docs: dict[str, str], baseline: dict, eval_fn) -> list[dict]:
    """Try removing each MD doc in turn; accept only if quality/metrics do not worsen."""
    accepted = []
    for name, text in docs.items():
        reduced = {key: val for key, val in docs.items() if key != name}
        after = eval_fn(reduced)
        quality_ok = after.get("passed", 0) >= baseline.get("passed", 0)
        metrics_ok = all(after.get(key, baseline.get(key, 0)) <= baseline.get(key, 0)
                         for key in METRIC_KEYS)
        if quality_ok and metrics_ok:
            accepted.append({"doc": name, "bytes": len(text.encode("utf-8", "replace")),
                             "baseline": {k: baseline.get(k) for k in METRIC_KEYS},
                             "after": {k: after.get(k) for k in METRIC_KEYS}})
    return accepted


def _metric_improved(before: dict, after: dict, key: str) -> bool:
    return key in after and float(after[key]) < float(before.get(key, 0))


def _verdict_pass(raw: str) -> bool:
    text = str(raw or "").strip()
    if text.upper() in ("PASS", "FAIL"):
        return text.upper() == "PASS"
    matches = _VERDICT_LINE.findall(text)
    return bool(matches) and matches[-1].lower() == "pass"


def acceptance_gate(before: dict, after: dict, mimo_verdict: str) -> dict:
    reasons = []
    if not _verdict_pass(mimo_verdict):
        reasons.append("нет MiMo VERDICT: PASS")
    if int(after.get("passed", 0)) < int(before.get("passed", 0)):
        reasons.append("качество eval упало")
    improved = [key for key in METRIC_KEYS if _metric_improved(before, after, key)]
    if not improved:
        reasons.append("нет улучшения метрик: " + "/".join(METRIC_KEYS))
    return {"accept": not reasons, "reasons": reasons, "improved": improved,
            "quality_before": before.get("passed", 0), "quality_after": after.get("passed", 0)}


def _eval_pair(by_mode: dict):
    if not isinstance(by_mode, dict) or "A" not in by_mode:
        return None, None, {}, {}
    other = "B" if "B" in by_mode else next((key for key in by_mode if key != "A"), None)
    if other is None:
        return None, None, {}, {}
    return "A", other, by_mode.get("A", {}), by_mode.get(other, {})


def _eval_defaults(row: dict) -> dict:
    if not isinstance(row, dict):
        row = {}
    out = dict(row)
    out["peak_ctx"] = out.get("peak_ctx_max", out.get("peak_ctx", 0))
    out["cycles"] = out.get("cycles", 0)
    return out


def read_eval_result(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return {}
    by_mode = data.get("by_mode") if isinstance(data, dict) else None
    if not isinstance(by_mode, dict) or not by_mode:
        return {}
    key, _other, before, after = _eval_pair(by_mode)
    if key is None:
        return {}
    return {"before": _eval_defaults(before), "after": _eval_defaults(after)}


ABLATION_DOCS = {
    "PRODUCT": ("templates/PRODUCT.md", "docs/PRODUCT.md"),
    "DESIGN": ("templates/DESIGN.md", "docs/DESIGN.md"),
    "SECURITY": ("templates/SECURITY.md", "docs/SECURITY.md"),
    "verifies": ("templates/verify/SKILL.md", ".claude/skills/verify/SKILL.md"),
}


def _audit_top_lines(report: dict) -> list[str]:
    lines = ["| вид | тул | raw Б | sent Б | тред | когда |", "|---|---|---|---|---|---|"]
    for item in report["leaks"][:10]:
        lines.append(f"| {item['kind']} | {item.get('tool_name', '—')} | "
                     f"{item.get('raw_bytes', 0)} | {item.get('sent_bytes', 0)} | "
                     f"{item.get('thread_id') or '—'} | {item.get('ts') or '—'} |")
    if not report["leaks"]:
        lines.append("| — | — | — | — | — | — |")
    return lines


def _audit_case_lines(report: dict) -> list[str]:
    lines = ["", "## Новые регресс-кейсы", ""]
    for case in report["generated"][:20]:
        lines.append(f"- `{case['id']}` — {case['kind']}: {case['expect']}")
    if not report["generated"]:
        lines.append("- новых нет")
    return lines


def _audit_gate_lines(eval_pair: dict) -> list[str]:
    lines = ["", "## Гейт принятия", ""]
    if not eval_pair:
        lines.append("нет state/harness_eval_result.json — запустите ops/harness_eval.py")
        return lines
    gate = acceptance_gate(eval_pair["before"], eval_pair["after"], "PASS")
    lines.append(f"Авто-проверка A→B (без независимого вердикта): accept={gate['accept']}; "
                 f"улучшены {gate['improved']}; причины {gate['reasons']}")
    return lines


def _audit_doc_lines(docs_dir: Path) -> list[str]:
    lines = ["", "## Абляция MD", "",
             "Кандидаты (удалять только если quality не упала и метрики не хуже):"]
    for name, candidates in ABLATION_DOCS.items():
        path = next((docs_dir / rel for rel in candidates if (docs_dir / rel).is_file()), None)
        if path:
            lines.append(f"- {name}: {path.stat().st_size} Б ({path})")
    return lines


def audit_markdown(report: dict, eval_pair: dict, docs_dir: Path) -> str:
    lines = [
        f"# Harness audit — {datetime.now().astimezone().isoformat(timespec='seconds')}",
        "",
        "Тихий локальный аудит (0 сообщений в Telegram/чат). Источники: state/harness_trace.jsonl, "
        "state/tokens/tokens.db.",
        "",
        f"- строк трассы: {report['trace_rows']}; срывов кэша в БД: {report['drops_total']}; "
        f"новых регресс-кейсов: {len(report['generated'])}; всего кейсов: {report['cases_total']}",
        f"- проколы трассы: {report['leak_counts']}",
        f"- причины срывов кэша: {report['drop_counts']}",
        "",
        "## Топ проколов", "",
        *_audit_top_lines(report),
        *_audit_case_lines(report),
        *_audit_gate_lines(eval_pair),
        *_audit_doc_lines(docs_dir),
    ]
    return "\n".join(lines) + "\n"


def write_cases(path: Path, existing: list[dict], generated: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in existing),
                        encoding="utf-8")
    if generated:
        with path.open("a", encoding="utf-8") as handle:
            for item in generated:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")


def run(args) -> int:
    trace_rows = read_jsonl(Path(args.trace))
    drops = db_cache_drops(Path(args.db), args.top)
    cases_path = Path(args.cases)
    existing = read_jsonl(cases_path)
    report = analyze(trace_rows, drops, existing, args.top)
    report["trace_rows"] = len(trace_rows)
    report["drops_total"] = len(drops)
    eval_pair = read_eval_result(Path(args.eval_result))
    audit = audit_markdown(report, eval_pair, Path(args.docs_dir))
    print(f"harness_improve: trace={len(trace_rows)} drops={len(drops)} "
          f"new_cases={len(report['generated'])} total_cases={report['cases_total']} "
          f"mode={'apply' if args.apply else 'dry-run'}")
    for case in report["generated"][:args.top]:
        print(f"  + {case['id']} {case['kind']} {case.get('tool_name', '')} "
              f"raw={case.get('raw_bytes', 0)} reason={case.get('reason', '')}")
    if eval_pair:
        for label in ("before", "after"):
            row = eval_pair[label]
            print(f"  eval {label}: passed={row.get('passed', 0)} tokens={row.get('tokens', 0)} "
                  f"drops={row.get('cache_drops', 0)} peak={row.get('peak_ctx', 0)}")
    if args.apply:
        write_cases(cases_path, existing, report["generated"])
        audit_path = Path(args.audit)
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(audit, encoding="utf-8")
        print(f"  audit: {audit_path}")
    elif args.dry_run:
        print("  dry-run: изменения не записаны")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="только показать, ничего не писать")
    group.add_argument("--apply", action="store_true", help="записать кейсы и аудит")
    parser.add_argument("--trace", default=str(TRACE_PATH))
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--cases", default=str(CASES_PATH))
    parser.add_argument("--audit", default=str(AUDIT_PATH))
    parser.add_argument("--eval-result", default=str(EVAL_RESULT_PATH))
    parser.add_argument("--docs-dir", default=str(ROOT))
    parser.add_argument("--top", type=int, default=20)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
