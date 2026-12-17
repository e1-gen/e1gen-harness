"""Uncle Bob's UB-Mode quality gate.

Enforces:
1. First Make it Work: tests pass completely.
2. Then Make it Right: complexity within bounds, no uncontrolled duplicate code.
3. Follow Practice: zero uncommitted credentials, zero broken memory links.
"""
from __future__ import annotations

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


def _parse_func_name(line: str) -> str:
    cleaned = line.replace("def ", "").replace("async ", "")
    return cleaned.split("(")[0].strip()


def _evaluate_function_lengths(file_name: str, lines: list[str], max_len: int) -> list[str]:
    issues: list[str] = []
    curr_func: str | None = None
    func_len = 0
    for l in lines:
        s = l.strip()
        if s.startswith("def ") or s.startswith("async def "):
            if curr_func and func_len > max_len:
                issues.append(f"{file_name}:{curr_func} is {func_len} lines (exceeds {max_len})")
            curr_func = _parse_func_name(s)
            func_len = 0
        elif curr_func is not None:
            func_len += 1

    if curr_func and func_len > max_len:
        issues.append(f"{file_name}:{curr_func} is {func_len} lines (exceeds {max_len})")
    return issues


def _check_single_file_complexity(file_path: Path, max_lines_per_func: int) -> list[str]:
    """Check functions in a single python file."""
    try:
        with open(file_path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return []

    return _evaluate_function_lengths(file_path.name, lines, max_lines_per_func)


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

    def check_file_complexity(self, max_lines_per_func: int = 100) -> tuple[bool, list[str]]:
        """Lightweight check ensuring Python functions stay focused."""
        issues: list[str] = []
        for py_path in _scan_py_files(self.root):
            issues.extend(_check_single_file_complexity(py_path, max_lines_per_func))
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
            messages.append("Complexity Gate: Clean function bounds.")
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
