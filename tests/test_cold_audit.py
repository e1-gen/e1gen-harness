"""Cold-audit guard for the public repo.

Fast checks for:
  * references to missing paths in docs and CLI defaults;
  * drift between model catalog multipliers and BudgetGuard prices;
  * internal markers, public IPs, and secret values outside test fixtures;
  * adversarial edge cases for the audited guards.
"""
import ast
import importlib.util
import ipaddress
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_harness.guards.budget_guard import BudgetGuard, DEFAULT_RATES
from agent_harness.guards.context_guard import ContextGuard
from agent_harness.guards.secret_guard import find_secrets, scan_file
from agent_harness.policies.models import DEFAULT_MODELS
from agent_harness.quality.ub_mode import _check_single_file_complexity
from agent_harness.scout.engine import verify_citation

ROOT = Path(__file__).resolve().parents[1]


def _load_script(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hi = _load_script("ops/harness_improve.py", "cold_audit_harness_improve")
he = _load_script("ops/harness_eval.py", "cold_audit_harness_eval")

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".metrics", "state",
             ".venv", "venv", "node_modules", "target"}
PATH_PREFIXES = ("ops/", "scripts/", "templates/", "agent_harness/", "bb/",
                 "config/", "memory-template/", "tests/", "pi-ext/", "docs/")
PATH_RE = re.compile(
    r"(?<![\w./-])((?:" + "|".join(re.escape(p) for p in PATH_PREFIXES)
    + r")[A-Za-z0-9_./-]*\.[A-Za-z0-9]+)"
)
CONSUMER_DOC_PATHS = {
    "docs/PRODUCT.md", "docs/DESIGN.md", "docs/SECURITY.md",
    "docs/PRODUCT_history.md", "docs/DESIGN_history.md", "docs/SECURITY_history.md",
    "templates/verify/SKILL_history.md",
}
OPTIONAL_MARKERS = ("optional", "external", "not shipped", "опционально",
                    "внешн", "не поставляется")
MARKERS = (
    "E1" + "GEN-",
    "PRA" + "VO-",
    "US" + "A-",
    "hh-" + "storage",
    "VP" + "S1",
    "we" + "tzoek",
    "recht" + "zoek",
    "pravo" + r"\.help",
    "e1gen" + r"\.tech",
    r"\bI" + "gor" + r"\b",
)
FORBIDDEN = re.compile("|".join(
    [re.escape(m) for m in MARKERS[:-1]] + [MARKERS[-1]]
))
IPV4_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
def _doc_net(*parts: int) -> ipaddress.IPv4Network:
    return ipaddress.ip_network(".".join(str(part) for part in parts) + "/24")


ALLOWED_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    _doc_net(192, 0, 2, 0),
    _doc_net(198, 51, 100, 0),
    _doc_net(203, 0, 113, 0),
)


def _repo_files():
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        yield path, rel.as_posix()


def _markdown_files():
    for path, rel in _repo_files():
        if rel.endswith(".md"):
            yield path, rel


def _missing_doc_paths() -> list[str]:
    missing = []
    for path, rel in _markdown_files():
        for line_no, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            lower = line.lower()
            for match in PATH_RE.finditer(line):
                ref = match.group(1).rstrip(".")
                if ref in CONSUMER_DOC_PATHS or ref.startswith("state/"):
                    continue
                if (ROOT / ref).exists() or (path.parent / ref).exists():
                    continue
                if any(marker in lower for marker in OPTIONAL_MARKERS):
                    continue
                missing.append(f"{rel}:{line_no}: {ref}")
    return missing


def _argparse_path_defaults(source: Path) -> list[str]:
    problems = []
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"):
            continue
        for keyword in node.keywords:
            if keyword.arg != "default" or not isinstance(keyword.value, ast.Constant):
                continue
            value = keyword.value.value
            if not isinstance(value, str) or not value:
                continue
            if value.startswith(("state/", "/tmp/")) or value in CONSUMER_DOC_PATHS:
                continue
            if "/" in value and not Path(value).is_absolute() and not (ROOT / value).exists():
                problems.append(f"{source.name}: default {value!r} does not exist")
    return problems


def _public_ips(text: str) -> list[str]:
    found = []
    for match in IPV4_RE.finditer(text):
        try:
            addr = ipaddress.ip_address(match.group(1))
        except ValueError:
            continue
        if any(addr in net for net in ALLOWED_NETS):
            continue
        if addr.is_private or addr.is_loopback or addr.is_link_local:
            continue
        found.append(match.group(1))
    return found


class ColdAuditTest(unittest.TestCase):
    def test_docs_only_reference_existing_or_optional_paths(self):
        self.assertEqual(_missing_doc_paths(), [])

    def test_cli_path_defaults_exist_or_are_optional(self):
        for rel in ("ops/harness_eval.py", "ops/harness_improve.py"):
            with self.subTest(script=rel):
                self.assertEqual(_argparse_path_defaults(ROOT / rel), [])
        guard_default = he.build_parser().parse_args([]).tool_guard
        if guard_default is not None:
            self.assertTrue((Path(guard_default) / "index.ts").is_file())
        for task in he.task_map().values():
            model = task["model"].split("/", 1)[-1]
            self.assertIn(model, DEFAULT_MODELS)

    def test_model_catalog_and_budget_rates_stay_in_sync(self):
        for name, spec in DEFAULT_MODELS.items():
            with self.subTest(model=name):
                self.assertIn(name, DEFAULT_RATES)
                rate = DEFAULT_RATES[name]
                self.assertAlmostEqual(rate.input_cost_per_million,
                                       2.5 * spec.cost_multiplier)
                self.assertAlmostEqual(rate.output_cost_per_million,
                                       10.0 * spec.cost_multiplier)
        with self.assertRaises(ValueError):
            BudgetGuard().record_usage("t", 1, 1, model_name="unknown-cold-audit-model")

    def test_public_repo_has_no_internal_markers_or_public_ips(self):
        for path, rel in _repo_files():
            if path.suffix.lower() not in {".md", ".py", ".json", ".sh", ".toml",
                                           ".yaml", ".yml", ".txt", ".cfg", ".ini"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            match = FORBIDDEN.search(text)
            self.assertIsNone(match, f"{rel}: forbidden marker {match.group(0) if match else ''}")
            ips = _public_ips(text)
            self.assertEqual(ips, [], f"{rel}: public IP literal(s)")

    def test_non_test_files_have_no_secret_findings(self):
        for path, rel in _repo_files():
            if rel.startswith("tests/") or path.suffix.lower() == ".pyc":
                continue
            findings = find_secrets(path.read_text(encoding="utf-8", errors="ignore"))
            self.assertEqual(findings, [], f"{rel}: secret-like finding {[f.kind for f in findings]}")


class ColdAuditAdversarialTest(unittest.TestCase):
    def test_uppercase_aws_secret_and_binary_skip(self):
        secret = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/aB"
        text = "AWS_SECRET_" + "ACCESS_KEY=" + secret
        self.assertEqual([f.kind for f in find_secrets(text)], ["aws_secret_key"])
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "blob.bin"
            binary.write_bytes(b"\x00" + text.encode() + b"\x00")
            self.assertEqual(scan_file(binary), [])
            oversized = Path(tmp) / "big.txt"
            oversized.write_text(("x" * 50) + text, encoding="utf-8")
            self.assertEqual(scan_file(oversized, max_bytes=16), [])

    def test_verdict_prose_zero_failed_does_not_reject_pass(self):
        before = {"passed": 5, "tokens": 1000}
        after = {"passed": 5, "tokens": 900}
        self.assertTrue(hi.acceptance_gate(
            before, after, "VERDICT: PASS (0 failed tests)")["accept"])
        self.assertFalse(hi.acceptance_gate(before, after, "VERDICT: FAIL")["accept"])
        self.assertEqual(hi._eval_pair({"A": {"peak_ctx_max": 10}, "B": {"peak_ctx_max": 5}})[:2],
                         ("A", "B"))
        self.assertEqual(hi._eval_pair({"B": {"passed": 1}})[:2], (None, None))
        self.assertEqual(hi._eval_pair({"A": {"passed": 1}})[:2], (None, None))

    def test_scout_exact_span_for_def_return_if_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.py"
            path.write_text("def a():\n    return 1\n\nif True:\n    return 2\n",
                            encoding="utf-8")
            self.assertEqual(verify_citation(path, "return 1"), (True, 2, 2))
            self.assertEqual(verify_citation(path, "if True: return 2"), (True, 4, 5))
            self.assertEqual(verify_citation(path, "def a(): return 1"), (True, 1, 2))

    def test_explicit_context_profile_ignores_env_overrides(self):
        env = {"CONTEXT_SAVE": "1", "CONTEXT_HARD": "2", "CONTEXT_WINDOW": "3"}
        with patch.dict(os.environ, env, clear=False):
            guard = ContextGuard.from_profile("1m_frontier")
            self.assertEqual((guard.save_threshold, guard.hard_threshold, guard.window_limit),
                             (250_000, 800_000, 1_000_000))
            self.assertEqual(ContextGuard().save_threshold, 1)

    def test_ub_complexity_gate_uses_ast(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "complex.py"
            body = ["def f(x):"] + [f"    if x == {i}:\n        x += 1" for i in range(10)]
            path.write_text("\n".join(body) + "\n    return x\n", encoding="utf-8")
            issues = _check_single_file_complexity(path, max_lines_per_func=100, max_cc=5)
            self.assertTrue(any("has CC 11" in issue for issue in issues), issues)


if __name__ == "__main__":
    unittest.main()
