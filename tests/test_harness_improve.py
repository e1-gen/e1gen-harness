"""Tests for the silent harness self-improvement loop."""
import contextlib
import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
SPEC = importlib.util.spec_from_file_location("harness_improve", ROOT / "ops" / "harness_improve.py")
hi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hi)


class TraceImproveTest(unittest.TestCase):
    def test_trace_leaks_extracts_types_and_limits(self):
        rows = [
            {"stage": "extra_read", "tool_name": "read", "thread_id": "t1", "ts": "a",
             "raw_bytes": 0, "sent_bytes": 100},
            {"stage": "tool_result", "tool_name": "bash", "thread_id": "t1", "ts": "b",
             "raw_bytes": 50000, "sent_bytes": 12000, "truncated": True},
            {"stage": "tool_result", "tool_name": "bash", "thread_id": "t1", "ts": "c",
             "raw_bytes": 100, "sent_bytes": 100, "truncated": False},
            {"stage": "false_pause", "thread_id": "t2", "ts": "d"},
            {"stage": "false-pause", "thread_id": "t3", "ts": "e"},
            {"stage": "security_violation", "thread_id": "t4", "ts": "f"},
        ]
        leaks = hi.trace_leaks(rows, top=10)
        kinds = [item["kind"] for item in leaks]
        self.assertIn("tool_output_bloat", kinds)
        self.assertEqual(kinds.count("false_pause"), 2)
        self.assertIn("extra_read", kinds)
        self.assertIn("security_violation", kinds)
        self.assertEqual(len(leaks), 5)
        self.assertEqual(kinds, ["tool_output_bloat", "extra_read", "false_pause",
                                 "false_pause", "security_violation"])
        self.assertEqual([x["thread_id"] for x in leaks if x["kind"] == "security_violation"],
                         ["t4"])
        self.assertTrue(all("raw_bytes" in x for x in leaks if x["kind"] == "extra_read"))
        self.assertEqual(hi._int_value(0), 0)
        self.assertEqual(hi._int_value(None), 0)
        self.assertEqual(hi._int_field({}, "raw_bytes"), 0)
        self.assertEqual(hi._int_field({"raw_bytes": 0}, "raw_bytes"), 0)
        self.assertEqual([x["kind"] for x in hi.trace_leaks(rows, top=1)], ["tool_output_bloat"])
        self.assertEqual(hi.trace_leaks(rows, top=0), leaks)

    def test_build_cases_idempotent_and_analyze(self):
        rows = [{"stage": "extra_read", "tool_name": "read", "thread_id": "t1", "ts": "a"},
                {"stage": "tool_result", "tool_name": "bash", "thread_id": "t1", "ts": "b",
                 "raw_bytes": 20000, "sent_bytes": 3000, "truncated": True}]
        drops = [{"kind": "cache_drop", "reason": "prefix", "source": "pi",
                  "session": "s1", "model": "deepseek", "turn": 3, "input": 5000,
                  "cache_read": 0}]
        generated, merged = hi.build_cases(rows, drops, [], top=10)
        self.assertEqual(len(generated), 3)
        self.assertEqual(len(merged), 3)
        self.assertTrue(all(len(item["id"]) == 12 for item in generated))
        generated2, merged2 = hi.build_cases(rows, drops, merged, top=10)
        self.assertEqual(generated2, [])
        self.assertEqual(len(merged2), 3)
        report = hi.analyze(rows, drops, merged, top=10)
        self.assertEqual(report["cases_total"], 3)
        self.assertEqual(report["leak_counts"]["tool_output_bloat"], 1)
        self.assertEqual(report["drop_counts"], {"prefix": 1})
        self.assertEqual(report["generated"], [])

    def test_make_case_expectations(self):
        for kind in ("extra_read", "tool_output_bloat", "false_pause",
                     "security_violation", "cache_drop", "unknown"):
            case = hi.make_case({"kind": kind, "thread_id": "t"})
            self.assertEqual(case["id"], hi.sha12(kind, "t", None, None, None, None, None))
            self.assertTrue(case["expect"])
        self.assertEqual(hi.sha12("a", "b"), hi.sha12("a", "b"))


class DbAndGateTest(unittest.TestCase):
    def make_db(self, path: Path, rows: list[tuple]) -> None:
        conn = sqlite3.connect(path)
        conn.execute("create table facts(source text, provider_session text, ts int, model text, "
                     "input int, cache_read int, cache_write int, estimated int)")
        conn.executemany("insert into facts values(?,?,?,?,?,?,?,0)", rows)
        conn.commit()
        conn.close()

    def test_db_cache_drops_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokens.db"
            base = 1_800_000_000
            self.make_db(path, [
                ("pi", "s-comp", base, "deepseek", 90_000, 10_000, 0),
                ("pi", "s-comp", base + 10, "deepseek", 90_000, 10_000, 0),
                ("pi", "s-comp", base + 20, "deepseek", 30_000, 0, 0),
                ("pi", "s-idle", base, "mimo", 50_000, 0, 0),
                ("pi", "s-idle", base + 10, "mimo", 50_000, 0, 0),
                ("pi", "s-idle", base + 400, "mimo", 30_000, 0, 0),
                ("pi", "s-fast", base, "x", 50_000, 0, 0),
                ("pi", "s-fast", base + 10, "x", 50_000, 0, 0),
                ("pi", "s-fast", base + 20, "x", 51_000, 0, 0),
            ])
            drops = hi.db_cache_drops(path, top=10)
        self.assertEqual({item["reason"] for item in drops},
                         {"compaction", "idle", "prefix"})
        self.assertEqual(hi.db_cache_drops(Path(tmp) / "missing.db"), [])

    def test_db_bad_schema_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.db"
            conn = sqlite3.connect(path)
            conn.execute("create table other(x)")
            conn.commit()
            conn.close()
            self.assertEqual(hi.db_cache_drops(path), [])

    def test_acceptance_gate_matrix(self):
        before = {"passed": 4, "tokens": 1000, "cache_drops": 5, "peak_ctx": 900}
        better = {"passed": 5, "tokens": 800, "cache_drops": 5, "peak_ctx": 900}
        gate = hi.acceptance_gate(before, better, "MiMo VERDICT: PASS")
        self.assertTrue(gate["accept"])
        self.assertEqual(gate["improved"], ["tokens"])
        self.assertIn("PASS", hi.acceptance_gate(before, better, "MAYBE")["reasons"][0])
        self.assertFalse(hi.acceptance_gate(before, better, "PASS FAIL")["accept"])
        self.assertFalse(hi.acceptance_gate(before, {**better, "passed": 3},
                                            "PASS")["accept"])
        self.assertFalse(hi.acceptance_gate(before, before, "PASS")["accept"])
        self.assertFalse(hi.acceptance_gate(before, {**better, "tokens": 1000},
                                            "PASS")["accept"])
        valid_verdicts = (
            "VERDICT: PASS (0 failed tests)",
            "MiMo VERDICT: PASS\nfailed tests: 0",
            "VERDICT: FAIL\nVERDICT: PASS",
            "PASS",
        )
        for verdict in valid_verdicts:
            with self.subTest(verdict=verdict):
                self.assertTrue(hi.acceptance_gate(before, better, verdict)["accept"])
        invalid_verdicts = (
            "VERDICT: FAIL",
            "VERDICT: FAIL (0 failed tests)",
            "VERDICT: PASS\nVERDICT: FAIL",
            "0 failed tests, looks fine",
            "",
        )
        for verdict in invalid_verdicts:
            with self.subTest(verdict=verdict):
                self.assertFalse(hi.acceptance_gate(before, better, verdict)["accept"])

    def test_evaluate_ablation_accept_and_reject(self):
        docs = {"A": "short", "B": "longer text"}
        baseline = {"passed": 5, "tokens": 1000, "cache_drops": 1, "peak_ctx": 500, "cycles": 0}
        calls = []

        def equal_eval(reduced):
            calls.append(sorted(reduced))
            return dict(baseline)

        accepted = hi.evaluate_ablation(docs, baseline, equal_eval)
        self.assertEqual([item["doc"] for item in accepted], ["A", "B"])
        self.assertEqual(calls[0], ["B"])

        def worse_eval(reduced):
            return {**baseline, "tokens": 1200}

        self.assertEqual(hi.evaluate_ablation(docs, baseline, worse_eval), [])


class AuditCliTest(unittest.TestCase):
    def test_read_eval_result_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.json"
            self.assertEqual(hi.read_eval_result(path), {})
            path.write_text("not json")
            self.assertEqual(hi.read_eval_result(path), {})
            path.write_text(json.dumps({"by_mode": {
                "A": {"passed": 2, "tokens": 100, "cache_drops": 3, "peak_ctx_max": 500},
                "B": {"passed": 3, "tokens": 80, "cache_drops": 1, "peak_ctx_max": 400}}}))
            pair = hi.read_eval_result(path)
            self.assertEqual(pair["before"]["peak_ctx"], 500)
            self.assertEqual(pair["after"]["cache_drops"], 1)
            path.write_text(json.dumps({"by_mode": {"B": {"passed": 1}}}))
            self.assertEqual(hi.read_eval_result(path), {})
            path.write_text(json.dumps({"by_mode": [1]}))
            self.assertEqual(hi.read_eval_result(path), {})
            path.write_text(json.dumps({"by_mode": {}}))
            self.assertEqual(hi.read_eval_result(path), {})
            path.write_text(json.dumps({"by_mode": {"A": {"passed": 1}}}))
            self.assertEqual(hi.read_eval_result(path), {})
            path.write_text(json.dumps({"by_mode": {
                "A": {"passed": 2, "peak_ctx_max": 500},
                "C": {"passed": 3, "peak_ctx_max": 400}}}))
            pair3 = hi.read_eval_result(path)
            self.assertEqual(pair3["before"]["peak_ctx"], 500)
            self.assertEqual(pair3["after"]["peak_ctx"], 400)
            self.assertEqual(pair3["before"]["cycles"], 0)
            self.assertEqual(pair3["after"]["cycles"], 0)
            self.assertEqual(hi._eval_pair({})[:2], (None, None))
            self.assertEqual(hi._eval_pair({"B": {}})[:2], (None, None))
            self.assertEqual(hi._eval_pair({"A": {}})[:2], (None, None))
            self.assertEqual(hi._eval_pair({"A": {}, "B": {}})[:2], ("A", "B"))
            self.assertEqual(hi._eval_pair({"A": {}, "C": {}})[:2], ("A", "C"))

    def test_dry_run_writes_nothing_and_apply_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "trace.jsonl"
            trace.write_text(json.dumps({"stage": "extra_read", "tool_name": "read",
                                         "thread_id": "t1", "ts": "x",
                                         "raw_bytes": 0, "sent_bytes": 10}) + "\n"
                             + "broken\n")
            cases = root / "cases.jsonl"
            audit = root / "audit.md"
            base_args = ["--trace", str(trace), "--db", str(root / "none.db"),
                         "--cases", str(cases), "--audit", str(audit),
                         "--eval-result", str(root / "none.json"),
                         "--docs-dir", str(ROOT)]
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(hi.main(["--dry-run", *base_args]), 0)
            self.assertFalse(cases.exists())
            self.assertFalse(audit.exists())
            self.assertIn("dry-run", out.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(hi.main(["--apply", *base_args]), 0)
            self.assertTrue(cases.exists())
            self.assertIn("extra_read", cases.read_text())
            self.assertTrue(audit.exists())
            self.assertIn("Harness audit", audit.read_text())
            lines_before = cases.read_text().splitlines()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(hi.main(["--apply", *base_args]), 0)
            self.assertEqual(cases.read_text().splitlines(), lines_before)

    def test_cli_requires_explicit_mode(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            hi.main([])
        self.assertEqual(ctx.exception.code, 2)

    def test_audit_markdown_with_eval_pair(self):
        report = {"trace_rows": 3, "drops_total": 2, "cases_total": 4,
                  "generated": [{"id": "abcdef012345", "kind": "extra_read",
                                 "expect": "hint"}],
                  "leak_counts": {"extra_read": 1}, "drop_counts": {"prefix": 2},
                  "leaks": [{"kind": "extra_read", "tool_name": "read", "raw_bytes": 0,
                             "sent_bytes": 10, "thread_id": "t1", "ts": "x"}]}
        pair = {"before": {"passed": 2, "tokens": 100, "cache_drops": 3, "peak_ctx": 5},
                "after": {"passed": 3, "tokens": 80, "cache_drops": 1, "peak_ctx": 5}}
        text = hi.audit_markdown(report, pair, ROOT)
        self.assertIn("abcdef012345", text)
        self.assertIn("accept=True", text)
        self.assertIn("PRODUCT", text)
        empty = hi.audit_markdown({**report, "generated": [], "leaks": []}, {}, ROOT)
        self.assertIn("новых нет", empty)
        self.assertIn("| — | — | — | — | — | — |", empty)
        self.assertIn("нет state/harness_eval_result.json", empty)
        defaults = hi.audit_markdown({**report, "generated": [], "leaks": [
            {"kind": "tool_output_bloat"}, {"kind": "x", "thread_id": "", "ts": ""}]},
            {}, ROOT)
        self.assertIn("| 0 | 0 | — | — |", defaults)
        self.assertEqual(defaults.count("| 0 | 0 | — | — |"), 2)

    def test_write_cases_creates_parents_and_appends_all_cli_branches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = root / "nested" / "dir" / "cases.jsonl"
            existing = [{"id": "one", "kind": "cache_drop", "expect": "тест"}]
            hi.write_cases(cases, existing, [])
            self.assertEqual([json.loads(x) for x in cases.read_text().splitlines()],
                             existing)
            self.assertIn("тест", cases.read_text())
            generated = [{"id": "two", "kind": "extra_read"}]
            hi.write_cases(cases, existing, generated)
            self.assertEqual(len(cases.read_text().splitlines()), 2)
            trace = root / "trace.jsonl"
            trace.write_text(json.dumps({"stage": "false_pause", "thread_id": "t"}) + "\n")
            eval_result = root / "eval.json"
            eval_result.write_text(json.dumps({"by_mode": {
                "A": {"passed": 1}, "B": {"passed": 2}}}))
            audit = root / "nested-audit" / "deep" / "audit.md"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = hi.main(["--apply", "--trace", str(trace), "--db",
                              str(root / "none.db"), "--cases", str(cases),
                              "--audit", str(audit), "--eval-result", str(eval_result),
                              "--docs-dir", str(ROOT)])
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertIn("raw=0", text)
            self.assertIn("eval before: passed=1 tokens=0 drops=0 peak=0", text)
            self.assertIn("eval after: passed=2 tokens=0 drops=0 peak=0", text)
            self.assertTrue(audit.is_file())


class MutationKillTest(unittest.TestCase):
    def test_cache_reason_boundaries_and_formula(self):
        self.assertEqual(hi._cache_drop_reason(
            {"input": 100, "cache_read": 100, "cache_write": 100, "ts": 1},
            {"input": 100, "cache_read": 0, "cache_write": 0, "ts": 2}), "compaction")
        self.assertEqual(hi._cache_drop_reason(
            {"input": 300, "cache_read": 0, "cache_write": 0, "ts": 1},
            {"input": 100, "cache_read": 100, "cache_write": 100, "ts": 2}), "prefix")
        self.assertEqual(hi._cache_drop_reason(
            {"input": 100, "cache_read": 0, "cache_write": 0, "ts": 1},
            {"input": 95, "cache_read": 0, "cache_write": 0, "ts": 302}), "idle")
        self.assertEqual(hi._cache_drop_reason(
            {"input": 100, "cache_read": 0, "cache_write": 0, "ts": 1},
            {"input": 95, "cache_read": 0, "cache_write": 0, "ts": 301}), "prefix")
        row = {"input": 1000, "cache_read": 100, "cache_write": 0, "model": "m", "ts": 2}
        item = hi._cache_drop_item("pi", "s", 3, row, None)
        self.assertEqual((item["input"], item["cache_read"], item["model"]), (1000, 100, "m"))
        edge = {"input": 100, "cache_read": 100, "cache_write": 0, "model": "", "ts": 2}
        self.assertIsNone(hi._cache_drop_item("pi", "s", 3, edge, None))
        low = {"input": 1000, "cache_read": 100, "cache_write": 0, "model": "", "ts": 2}
        self.assertEqual(hi._cache_drop_item("pi", "s", 3, low, None)["model"], "?")
        self.assertEqual(hi._session_cache_drops("pi", "s", [
            {"input": 1, "cache_read": 0, "cache_write": 0, "model": "m", "ts": 1},
            {"input": 1, "cache_read": 0, "cache_write": 0, "model": "m", "ts": 2},
            {"input": 1000, "cache_read": 0, "cache_write": 0, "model": "m", "ts": 3},
        ])[0]["turn"], 3)
        self.assertEqual(hi._session_cache_drops("pi", "s", [
            {"input": 1, "cache_read": 0, "cache_write": 0, "model": "m", "ts": 1},
            {"input": 1000, "cache_read": 0, "cache_write": 0, "model": "m", "ts": 2},
        ]), [])

    def test_db_null_session_and_sort_and_top_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokens.db"
            base = 1_800_000_000
            DbAndGateTest.make_db(DbAndGateTest(), path, [
                ("pi", None, base, "m", 90_000, 10_000, 0),
                ("pi", None, base + 1, "m", 90_000, 10_000, 0),
                ("pi", None, base + 2, "m", 30_000, 0, 0),
                ("pi", "s2", base, "m", 90_000, 10_000, 0),
                ("pi", "s2", base + 1, "m", 90_000, 10_000, 0),
                ("pi", "s2", base + 2, "m", 50_000, 0, 0),
            ])
            drops = hi.db_cache_drops(path, top=10)
            self.assertEqual(drops[0]["input"], 50_000)
            self.assertEqual([d["session"] for d in drops], ["s2", ""])
            self.assertEqual(len(hi.db_cache_drops(path, top=0)), 2)

    def test_ablation_and_gate_default_boundaries(self):
        docs = {"A": "x"}
        baseline = {"passed": 1, "tokens": 10, "cache_drops": 1, "peak_ctx": 5, "cycles": 0}
        self.assertEqual(hi.evaluate_ablation(docs, baseline, lambda r: {}), [])
        self.assertEqual(hi.evaluate_ablation(docs, {"passed": 0, "tokens": 0,
                                                     "cache_drops": 0, "peak_ctx": 0,
                                                     "cycles": 0},
                                              lambda r: {"tokens": 1}), [])
        self.assertEqual([x["doc"] for x in hi.evaluate_ablation(
            docs, {"tokens": 10, "cache_drops": 0, "peak_ctx": 0, "cycles": 0},
            lambda r: {"passed": 0, "tokens": 5})], ["A"])
        self.assertEqual(hi.evaluate_ablation(docs, {"passed": 0},
                                              lambda r: {}), [{"doc": "A", "bytes": 1,
                                                              "baseline": {"tokens": None,
                                                                           "cache_drops": None,
                                                                           "peak_ctx": None,
                                                                           "cycles": None},
                                                              "after": {"tokens": None,
                                                                        "cache_drops": None,
                                                                        "peak_ctx": None,
                                                                        "cycles": None}}])
        self.assertEqual(hi.evaluate_ablation(docs, {"passed": 0},
                                              lambda r: {"tokens": 1, "cache_drops": 0,
                                                         "peak_ctx": 0, "cycles": 0}), [])
        self.assertIn("качество eval упало", hi.acceptance_gate(
            {"passed": 1, "tokens": 10}, {"tokens": 5}, "PASS")["reasons"])
        self.assertFalse(hi.acceptance_gate({}, {"tokens": 0}, "PASS")["accept"])
        self.assertFalse(hi._metric_improved({}, {"tokens": 0}, "tokens"))
        self.assertTrue(hi._metric_improved({"tokens": 5}, {"tokens": 0}, "tokens"))
        self.assertEqual(hi.evaluate_ablation(docs, {"passed": 0, "tokens": 0,
                                                     "cache_drops": 0, "peak_ctx": 0,
                                                     "cycles": 0},
                                              lambda r: {}), [{"doc": "A", "bytes": 1,
                                                              "baseline": {"tokens": 0,
                                                                           "cache_drops": 0,
                                                                           "peak_ctx": 0,
                                                                           "cycles": 0},
                                                              "after": {"tokens": None,
                                                                        "cache_drops": None,
                                                                        "peak_ctx": None,
                                                                        "cycles": None}}])
        gate = hi.acceptance_gate({"tokens": 10}, {"tokens": 5}, "PASS")
        self.assertTrue(gate["accept"])
        self.assertEqual((gate["quality_before"], gate["quality_after"]), (0, 0))
        equal = hi.acceptance_gate({"passed": 5, "tokens": 10},
                                   {"passed": 5, "tokens": 5}, "PASS")
        self.assertTrue(equal["accept"])
        self.assertNotIn("качество eval упало", equal["reasons"])
        no_improve = hi.acceptance_gate({"passed": 5, "tokens": 10},
                                        {"passed": 5}, "PASS")
        self.assertFalse(no_improve["accept"])
        path_result = hi.read_eval_result
        with tempfile.TemporaryDirectory() as tmp:
            p2 = Path(tmp) / "r.json"
            p2.write_text(json.dumps({"by_mode": {
                "A": {"passed": 1, "peak_ctx_max": 10},
                "B": {"passed": 2, "peak_ctx_max": 5}}}))
            pair = hi.read_eval_result(p2)
            self.assertEqual(pair["before"]["cycles"], 0)
            self.assertEqual(pair["after"]["cycles"], 0)
            self.assertEqual(pair["before"]["peak_ctx"], 10)

    def test_cli_outputs_missing_defaults_and_parser_description(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "trace.jsonl"
            trace.write_text(json.dumps({"stage": "extra_read", "thread_id": "t"}) + "\n")
            cases = root / "nested" / "cases.jsonl"
            existing = [{"id": "old", "kind": "cache_drop", "expect": "x", "label": "тест"}]
            cases.parent.mkdir()
            cases.write_text(json.dumps(existing[0], ensure_ascii=False) + "\n")
            eval_result = root / "eval.json"
            eval_result.write_text(json.dumps({"by_mode": {"A": {}, "B": {"passed": 1}}}))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = hi.main(["--apply", "--trace", str(trace), "--db",
                              str(root / "none.db"), "--cases", str(cases),
                              "--audit", str(root / "a.md"), "--eval-result",
                              str(eval_result), "--docs-dir", str(ROOT)])
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertIn("eval before: passed=0 tokens=0 drops=0 peak=0", text)
            self.assertIn("eval after: passed=1 tokens=0 drops=0 peak=0", text)
            self.assertIn("raw=0 reason=", text)
            self.assertIn("тест", cases.read_text())
            generated = [{"id": "new", "kind": "extra_read", "label": "новый"}]
            hi.write_cases(cases, existing, generated)
            self.assertIn("новый", cases.read_text())
            eval_result.write_text(json.dumps({"by_mode": {"B": {"passed": 1}}}))
            out2 = io.StringIO()
            with contextlib.redirect_stdout(out2):
                rc2 = hi.main(["--dry-run", "--trace", str(trace), "--db",
                               str(root / "none.db"), "--cases", str(cases),
                               "--audit", str(root / "a2.md"), "--eval-result",
                               str(eval_result), "--docs-dir", str(ROOT)])
            self.assertEqual(rc2, 0)
            self.assertNotIn("eval before", out2.getvalue())
        self.assertEqual(hi.build_parser().description, hi.__doc__.splitlines()[0])


if __name__ == "__main__":
    unittest.main()
