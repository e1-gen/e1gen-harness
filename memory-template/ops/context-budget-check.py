#!/usr/bin/env python3
"""Check the size of always-loaded memory files.

Exit codes:
  0 - everything within the soft limits
  1 - a soft limit is exceeded (warning)
  2 - a hard limit is exceeded
"""
import os
import sys

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.environ.get("MEMORY_DIR") or os.path.dirname(SELF_DIR)
HOME = os.path.expanduser("~")

LIMITS = {
    "master": (12 * 1024, 16 * 1024),
    "index": (10 * 1024, 14 * 1024),
    "leaf": (12 * 1024, 20 * 1024),
    "total": (30 * 1024, 40 * 1024),
}


def size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def human(value):
    return "%.1f KB" % (value / 1024.0)


def check(name, path, kind):
    soft, hard = LIMITS[kind]
    value = size(path)
    if value >= hard:
        return 2, "%s: %s (hard limit %s)" % (name, human(value), human(hard))
    if value >= soft:
        return 1, "%s: %s (soft limit %s)" % (name, human(value), human(soft))
    return 0, None


def _check_single_core_file(name, path, kind, status, problems):
    code, message = check(name, path, kind)
    new_status = max(status, code)
    if message:
        problems.append(message)
    return new_status


def _check_core(master, index):
    status, problems = 0, []
    for name, path, kind in (("CLAUDE.md", master, "master"), ("MEMORY.md", index, "index")):
        status = _check_single_core_file(name, path, kind, status, problems)
    return status, problems


def _is_leaf_file(entry):
    if not entry.endswith(".md"):
        return False
    if entry in ("MEMORY.md", "CLAUDE.md"):
        return False
    return entry.startswith(("user_", "feedback_", "project_", "ref_"))


def _scan_leaf_entries(mem_dir):
    if not os.path.isdir(mem_dir):
        return []
    return [e for e in sorted(os.listdir(mem_dir)) if _is_leaf_file(e)]


def _check_single_leaf(mem_dir, entry, status, problems, leaf_sizes):
    path = os.path.join(mem_dir, entry)
    code, message = check(entry, path, "leaf")
    new_status = max(status, code)
    if message:
        problems.append(message)
    leaf_sizes.append(size(path))
    return new_status


def _check_leaves(mem_dir):
    status, problems, leaf_sizes = 0, [], []
    for entry in _scan_leaf_entries(mem_dir):
        status = _check_single_leaf(mem_dir, entry, status, problems, leaf_sizes)
    return status, problems, leaf_sizes


def _check_total(total):
    soft, hard = LIMITS["total"]
    if total >= hard:
        return 2, "always-loaded total: %s (hard limit %s)" % (human(total), human(hard))
    if total >= soft:
        return 1, "always-loaded total: %s (soft limit %s)" % (human(total), human(soft))
    return 0, None


def _print_report(mem_dir, total, problems):
    print("memory: %s" % mem_dir)
    print("always-loaded total: %s" % human(total))
    for problem in problems:
        print("WARN " + problem, file=sys.stderr)
    if not problems:
        print("OK: all always-loaded files are within limits")


def run_check(home_dir=None, memory_dir_path=None):
    h = home_dir or HOME
    m = memory_dir_path or MEMORY_DIR
    master = os.path.join(h, "CLAUDE.md")
    index = os.path.join(m, "MEMORY.md")

    s1, p1 = _check_core(master, index)
    s2, p2, leaf_sizes = _check_leaves(m)

    total = size(master) + size(index) + sum(leaf_sizes)
    s3, p3 = _check_total(total)

    problems = p1 + p2 + ([p3] if p3 else [])
    _print_report(m, total, problems)
    return max(s1, s2, s3)


def main():
    return run_check()


if __name__ == "__main__":
    sys.exit(main())
