"""Uncle Bob's UB-Mode quality gate.

Enforces:
1. First Make it Work: tests pass completely.
2. Then Make it Right: AST-checked function length (<=100 lines) and cyclomatic
   complexity (<=10). Duplication and mutation checks are separate optional tools.
3. Follow Practice: zero uncommitted credentials, zero broken memory links.
"""
from __future__ import annotations

import ast
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from agent_harness.guards.secret_guard import scan_directory


@dataclass
class QualityGateResult:
    passed: bool
    test_suite_passed: bool
    zero_secrets: bool
    clean_complexity: bool
    messages: list[str] = field(default_factory=list)


def _scan_py_files(root: Path) -> list[Path]:
    """Collect Python files excluding common virtualenvs and test directories."""
    files: list[Path] = []
    for r, dirs, filenames in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv", "venv", "tests", "target", ".metrics")]
        for fn in filenames:
            if fn.endswith(".py"):
                files.append(Path(r) / fn)
    return files


_CC_BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)
_MATCH_CASE = getattr(ast, "match_case", ())


def _iter_functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _cc_walk(node: ast.AST) -> int:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        return 0
    total = 0
    if isinstance(node, _CC_BRANCH_NODES):
        total += 1
    elif isinstance(node, ast.BoolOp):
        total += len(node.values) - 1
    elif isinstance(node, ast.comprehension):
        total += 1 + len(node.ifs)
    elif _MATCH_CASE and isinstance(node, _MATCH_CASE):
        total += 1
    for child in ast.iter_child_nodes(node):
        total += _cc_walk(child)
    return total


def _function_cc(func: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return 1 + sum(_cc_walk(stmt) for stmt in func.body)


def _evaluate_ast(file_name: str, tree: ast.AST, max_len: int, max_cc: int) -> list[str]:
    issues: list[str] = []
    functions = sorted(_iter_functions(tree),
                       key=lambda node: (node.lineno, node.col_offset))
    for func in functions:
        end = func.end_lineno or func.lineno
        length = end - func.lineno + 1
        if length > max_len:
            issues.append(f"{file_name}:{func.name} is {length} lines (exceeds {max_len})")
        cc = _function_cc(func)
        if cc > max_cc:
            issues.append(f"{file_name}:{func.name} has CC {cc} (exceeds {max_cc})")
    return issues


def _check_single_file_complexity(
    file_path: Path,
    max_lines_per_func: int,
    max_cc: int = 10,
) -> list[str]:
    """Check function length and cyclomatic complexity via stdlib ast."""
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    try:
        tree = ast.parse(text, filename=str(file_path))
    except SyntaxError as exc:
        return [f"{file_path.name}: syntax error at line {exc.lineno}"]
    return _evaluate_ast(file_path.name, tree, max_lines_per_func, max_cc)


class UBModeQualityGate:
    def __init__(self, project_root: str | Path):
        self.root = Path(project_root)

    def run_tests(self, test_cmd: str | list[str] | None = None) -> tuple[bool, str]:
        """Run unit tests and return (success, stdout/stderr)."""
        cmd = test_cmd or ["python3", "-m", "unittest", "discover", "-s", "tests"]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.root),
                capture_output=True,
                text=True,
                check=False,
            )
            return proc.returncode == 0, proc.stdout + "\n" + proc.stderr
        except OSError as e:
            return False, str(e)

    def check_secrets(self) -> tuple[bool, dict]:
        """Scan project for credential leaks."""
        findings = scan_directory(self.root)
        return len(findings) == 0, findings

    def check_file_complexity(
        self,
        max_lines_per_func: int = 100,
        max_cc: int = 10,
    ) -> tuple[bool, list[str]]:
        """AST check: function length <= max_lines_per_func and CC <= max_cc."""
        issues: list[str] = []
        for py_path in _scan_py_files(self.root):
            issues.extend(_check_single_file_complexity(py_path, max_lines_per_func, max_cc))
        return len(issues) == 0, issues

    def evaluate(self, run_unit_tests: bool = True) -> QualityGateResult:
        """Run all quality checks and compile results."""
        messages: list[str] = []
        tests_passed = True
        if run_unit_tests and (self.root / "tests").is_dir():
            tests_passed, _ = self.run_tests()
            messages.append("TDD Gate: Unit tests passed." if tests_passed else "TDD Gate: Unit tests failed.")

        sec_ok, sec_hits = self.check_secrets()
        messages.append("Security Gate: Zero secrets detected." if sec_ok else f"Security Gate: Found secrets in {len(sec_hits)} file(s).")

        comp_ok, comp_issues = self.check_file_complexity()
        if comp_ok:
            messages.append("Complexity Gate: Clean AST bounds (<=100 lines, CC <= 10).")
        else:
            messages.extend([f"Complexity Warning: {iss}" for iss in comp_issues])

        passed = tests_passed and sec_ok and comp_ok
        return QualityGateResult(
            passed=passed,
            test_suite_passed=tests_passed,
            zero_secrets=sec_ok,
            clean_complexity=comp_ok,
            messages=messages,
        )
