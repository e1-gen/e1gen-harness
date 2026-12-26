"""Agent Harness Command-Line Interface.

Unified entry point for memory management, context budgets, scout reconnaissance,
security guards, and quality gates.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from agent_harness.guards.context_guard import ContextGuard, WINDOW_PROFILES
from agent_harness.guards.secret_guard import scan_directory, scan_file
from agent_harness.memory.router import MemoryRouter
from agent_harness.memory.sync import MemorySyncer
from agent_harness.ops import alert_router, cve_watch
from agent_harness.policies.models import ModelRotationPolicy
from agent_harness.quality.ub_mode import UBModeQualityGate
from agent_harness.scout.engine import extract_targeted_snippets, verify_citation


def cmd_init(args: argparse.Namespace) -> int:
    """Initialize a shared agent memory repository."""
    target = Path(args.path or Path.home() / ".agent-memory").resolve()
    target.mkdir(parents=True, exist_ok=True)
    (target / "ops").mkdir(parents=True, exist_ok=True)

    index_path = target / "MEMORY.md"
    if not index_path.exists():
        index_path.write_text(
            "# Agent Shared Memory Router\n\n"
            "Canonical short router. Full memory preserved in leaf files.\n\n"
            "## Rules\n"
            "- [feedback_logging_hierarchy](feedback_logging_hierarchy.md)\n\n"
            "## Projects\n"
            "- [project_example](project_example.md)\n",
            encoding="utf-8",
        )

    log_path = target / "feedback_logging_hierarchy.md"
    if not log_path.exists():
        log_path.write_text(
            "# Logging Hierarchy\n\n"
            "- Significant actions -> CHANGELOG.md\n"
            "- Reusable rules -> feedback_*.md\n"
            "- Project state -> project_*.md (replace, do not append)\n",
            encoding="utf-8",
        )

    proj_path = target / "project_example.md"
    if not proj_path.exists():
        proj_path.write_text(
            "# Project Example\n\n"
            "- Status: active\n"
            "- Description: Example project definition.\n",
            encoding="utf-8",
        )

    print(f"Initialized agent memory at: {target}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Audit health of environment, memory router, and tools."""
    print("Agent Harness Doctor\n" + "-" * 40)
    memory_path = Path(args.memory_dir or os.environ.get("MEMORY_DIR", Path.home() / ".agent-memory"))
    router = MemoryRouter(memory_path)

    issues = 0
    if router.is_initialized():
        print(f"OK   Memory Router: {router.index_path}")
        broken = router.find_broken_links()
        if broken:
            print(f"WARN Broken memory links: {', '.join(broken)}")
            issues += 1
        else:
            print("OK   Memory Links: all targets exist")
    else:
        print(f"INFO Memory directory not found or not initialized at {memory_path}")

    for tool in ("git", "python3"):
        found = bool(shutil.which(tool))
        print(f"{'OK  ' if found else 'WARN'} Tool: {tool}")
        if not found:
            issues += 1

    print("-" * 40)
    print("Status: HEALTHY" if issues == 0 else f"Status: {issues} issue(s) detected")
    return 0 if issues == 0 else 1


def _guard_file(target: Path, terms_file: str | None = None) -> int:
    findings = scan_file(target, terms_file=terms_file)
    if not findings:
        print(f"OK: No secrets in {target}")
        return 0
    print(f"ALERT: Found {len(findings)} secret(s) in {target}")
    for f in findings:
        print(f"  [{f.kind}] span {f.start}..{f.end} digest {f.digest}")
    return 2


def _guard_dir(target: Path, terms_file: str | None = None) -> int:
    results = scan_directory(target, terms_file=terms_file)
    if not results:
        print(f"OK: Scanned {target} — 0 secrets found.")
        return 0
    print(f"ALERT: Secrets detected in {len(results)} file(s):")
    for path, findings in results.items():
        print(f"  {path}: {len(findings)} secret(s)")
        for f in findings:
            print(f"    - {f.kind} ({f.digest})")
    return 2


def cmd_guard(args: argparse.Namespace) -> int:
    """Scan directory or file for credentials and PII."""
    target = Path(args.target or ".").resolve()
    terms_file = getattr(args, "terms_file", None)
    if target.is_file():
        return _guard_file(target, terms_file)
    return _guard_dir(target, terms_file)


def cmd_budget(args: argparse.Namespace) -> int:
    """Analyze context usage and evaluate warning thresholds."""
    if args.profile:
        guard = ContextGuard.from_profile(args.profile)
    else:
        guard = ContextGuard(
            save_threshold=args.save_threshold,
            hard_threshold=args.hard_threshold,
            window_limit=args.window_limit,
        )
    tokens = args.tokens
    status = guard.check_tokens(tokens)
    print(f"Context Tokens: {status.used_tokens:,} / {status.window_limit:,} ({status.percentage}%)")
    if status.is_hard_limit:
        print("STATUS: ROTATION THRESHOLD EXCEEDED (Checkpoint state and rotate session)")
        return 2
    if status.is_save_needed:
        print("STATUS: CHECKPOINT THRESHOLD REACHED (State persistence recommended)")
        return 1
    print("STATUS: NOMINAL")
    return 0


def _handle_scout_verify(file_path: Path, quote: str, line_hint: int | None) -> int:
    verified, start, end = verify_citation(file_path, quote, line_hint=line_hint)
    print(f"{'VERIFIED' if verified else 'NOT FOUND'}: {file_path} (lines {start}..{end})")
    return 0 if verified else 1


def _handle_scout_query(file_path: Path, query: str, context: int) -> int:
    evidences = extract_targeted_snippets(file_path, query, context_lines=context)
    print(f"Found {len(evidences)} match(es) for '{query}' in {file_path}:\n")
    for idx, ev in enumerate(evidences, 1):
        print(f"--- Match {idx} (lines {ev.line_start}..{ev.line_end}) ---\n{ev.quote}\n")
    return 0


def cmd_scout(args: argparse.Namespace) -> int:
    """Perform targeted search or verify a citation."""
    file_path = Path(args.file)
    if not file_path.exists():
        print(f"ERROR: File {file_path} does not exist", file=sys.stderr)
        return 1

    if args.verify_quote:
        return _handle_scout_verify(file_path, args.verify_quote, args.line)
    if args.query:
        return _handle_scout_query(file_path, args.query, args.context)

    print("Please specify --query or --verify-quote")
    return 1


def cmd_sync(args: argparse.Namespace) -> int:
    """Sync shared memory git repository."""
    memory_path = Path(args.memory_dir or os.environ.get("MEMORY_DIR", Path.home() / ".agent-memory"))
    syncer = MemorySyncer(memory_path)
    res = syncer.sync(commit_message=args.message or "chore: sync agent memory state")
    print(f"Sync result: {res.message}")
    return 0 if res.success else 1


def cmd_rotate(args: argparse.Namespace) -> int:
    """Recommend model based on task type and context token load."""
    policy = ModelRotationPolicy()
    spec = policy.recommend_model(task_type=args.task_type, current_tokens=args.tokens)
    print(f"Recommended Model: {spec.name} ({spec.tier.value.upper()})")
    print(f"Provider:         {spec.provider}")
    print(f"Context Window:   {spec.context_window:,} tokens")
    print(f"Safe Budget:      {spec.safe_budget:,} tokens")
    print(f"Cost Multiplier:  {spec.cost_multiplier}x")
    return 0


def cmd_quality(args: argparse.Namespace) -> int:
    """Run UB-Mode quality gate evaluation."""
    gate = UBModeQualityGate(args.root or ".")
    result = gate.evaluate(run_unit_tests=not args.no_tests)
    print("UB-Mode Quality Gate Report\n" + "=" * 40)
    for msg in result.messages:
        print(f"- {msg}")
    print("=" * 40)
    print(f"Final Gate Status: {'PASSED' if result.passed else 'FAILED'}")
    return 0 if result.passed else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-harness",
        description="Autonomous Multi-Agent Engineering Framework CLI",
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="Initialize shared memory structure")
    p_init.add_argument("--path", help="Path to initialize memory in")

    p_doc = sub.add_parser("doctor", help="Audit memory and environment health")
    p_doc.add_argument("--memory-dir", help="Path to memory directory")

    p_guard = sub.add_parser("guard", help="Scan for secret leaks")
    p_guard.add_argument("target", nargs="?", default=".", help="File or directory to scan")
    p_guard.add_argument("--terms-file", "--terms", dest="terms_file",
                         help="Optional newline-separated custom terms file")

    p_bud = sub.add_parser("budget", help="Check token context budget")
    p_bud.add_argument("tokens", type=int, help="Current token count")
    p_bud.add_argument("--profile", choices=sorted(WINDOW_PROFILES), help="Named window profile (1m_frontier, 1m_workhorse, 200k_compact)")
    p_bud.add_argument("--save-threshold", type=int, default=None,
                       help="Checkpoint threshold (default: CONTEXT_SAVE or 250000)")
    p_bud.add_argument("--hard-threshold", type=int, default=None,
                       help="Rotation threshold (default: CONTEXT_HARD or 800000)")
    p_bud.add_argument("--window-limit", type=int, default=None,
                       help="Context window limit (default: CONTEXT_WINDOW or 1000000)")

    p_scout = sub.add_parser("scout", help="Perform targeted search or citation check")
    p_scout.add_argument("file", help="File to search")
    p_scout.add_argument("--query", "-q", help="Search query string")
    p_scout.add_argument("--verify-quote", help="Quote text to verify")
    p_scout.add_argument("--line", type=int, help="Optional line hint for verification")
    p_scout.add_argument("--context", type=int, default=3, help="Context lines around matches")

    p_sync = sub.add_parser("sync", help="Synchronize memory repository")
    p_sync.add_argument("--memory-dir", help="Path to memory directory")
    p_sync.add_argument("--message", "-m", help="Commit message")

    p_rot = sub.add_parser("rotate", help="Recommend optimal model for task")
    p_rot.add_argument("task_type", help="Task description or category (e.g. scout, testing, refactor)")
    p_rot.add_argument("--tokens", type=int, default=0, help="Current context token size")

    p_qual = sub.add_parser("quality", help="Run UB-Mode quality gate checks")
    p_qual.add_argument("--root", help="Project root to evaluate")
    p_qual.add_argument("--no-tests", action="store_true", help="Skip running unit tests")

    sub.add_parser("alerts", help="Run the portable incident alert router")
    sub.add_parser("cve-watch", help="Run the closed-loop CVE watcher")

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    if raw_argv and raw_argv[0] == "alerts":
        return alert_router.main(raw_argv[1:])
    if raw_argv and raw_argv[0] == "cve-watch":
        return cve_watch.main(raw_argv[1:])
    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    if not args.command:
        parser.print_help()
        return 0

    commands = {
        "init": cmd_init,
        "doctor": cmd_doctor,
        "guard": cmd_guard,
        "budget": cmd_budget,
        "scout": cmd_scout,
        "sync": cmd_sync,
        "rotate": cmd_rotate,
        "quality": cmd_quality,
    }
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
