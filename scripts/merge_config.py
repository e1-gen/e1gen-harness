#!/usr/bin/env python3
"""Merge harness settings into an existing JSON config without discarding user keys.

Modes:
  opencode        add memory instruction paths to instructions[]
  claude-settings add the context-guard UserPromptSubmit hook and the compaction window
"""
import argparse
import json
import sys


def load(path):
    with open(path) as handle:
        return json.load(handle)


def save(path, data):
    with open(path, "w") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")


def merge_opencode(config, home, memory_dir):
    instructions = config.setdefault("instructions", [])
    for path in (home + "/CLAUDE.md", memory_dir + "/MEMORY.md", memory_dir + "/feedback_logging_hierarchy.md"):
        if path not in instructions:
            instructions.append(path)
    return config


def merge_claude(config, memory_dir):
    env = config.setdefault("env", {})
    env.setdefault("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "200k")

    command = 'python3 "%s/ops/context-guard.py"' % memory_dir
    hooks = config.setdefault("hooks", {})
    entries = hooks.setdefault("UserPromptSubmit", [])
    for entry in entries:
        for hook in entry.get("hooks", []):
            if hook.get("command") == command:
                return config
    entries.append({"hooks": [{"type": "command", "command": command}]})
    return config


def apply_merge(mode, config, home, memory_dir):
    if mode == "opencode":
        return merge_opencode(config, home, memory_dir)
    return merge_claude(config, memory_dir)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["opencode", "claude-settings"])
    parser.add_argument("path")
    parser.add_argument("--home", required=True)
    parser.add_argument("--memory-dir", required=True)
    args = parser.parse_args()

    try:
        config = load(args.path)
        config = apply_merge(args.mode, config, args.home, args.memory_dir)
        save(args.path, config)
        return 0
    except (OSError, TypeError, ValueError, AttributeError) as exc:
        print("merge failed for %s: %s" % (args.path, exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
