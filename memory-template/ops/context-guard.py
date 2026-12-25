#!/usr/bin/env python3
"""UserPromptSubmit hook for Claude Code: save state before the context window compacts."""
import json
import os
import subprocess
import sys
import tempfile

# 1M frontier defaults; set CONTEXT_SAVE/CONTEXT_HARD/CONTEXT_WINDOW to 120000/185000/200000
# only for legacy 200k compact CLIs.
SAVE = int(os.environ.get("CONTEXT_SAVE", "250000"))
HARD = int(os.environ.get("CONTEXT_HARD", "800000"))
WINDOW = int(os.environ.get("CONTEXT_WINDOW", "1000000"))
STATE_DIR = os.environ.get(
    "CONTEXT_GUARD_STATE",
    os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(), "agent-ctxguard"),
)
HOME = os.path.expanduser("~")


def home_slug(path):
    return "-" + path.strip("/").replace("/", "-")


def memory_dir():
    explicit = os.environ.get("CLAUDE_MEMORY_DIR")
    if explicit:
        return explicit
    return os.path.join(HOME, ".claude", "projects", home_slug(HOME), "memory")


def output(message):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": message,
        }
    }))


def _is_master_title(title):
    t = (title or "").lower()
    has_master = "master" in t or "мастер" in t
    has_archive = "archive" in t or "архив" in t
    return has_master and not has_archive


def _get_thread_data(thread_id):
    try:
        res = subprocess.run(
            ["bb", "thread", "show", thread_id, "--json"],
            capture_output=True,
            text=True,
            cwd=tempfile.gettempdir(),
            timeout=15,
        )
        data = json.loads(res.stdout or "{}")
        return data.get("thread", data)
    except Exception:
        return {}


def master_notes(thread_id):
    """Return the notes path when this bb thread is a project master, else None."""
    if not thread_id:
        return None
    thread = _get_thread_data(thread_id)
    if _is_master_title(thread.get("title")):
        proj_id = thread.get("projectId") or "unknown"
        return os.path.join(memory_dir(), "masters", f"{proj_id}.md")
    return None


def notes_path(cwd):
    path = master_notes(os.environ.get("BB_THREAD_ID"))
    if path:
        return path
    return os.path.join(cwd or HOME, "HANDOFF.md")


def _parse_usage_tokens(line):
    try:
        usage = json.loads(line)["message"]["usage"]
        keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        return sum(usage.get(k) or 0 for k in keys)
    except Exception:
        return None


def _process_transcript_line(line, ctx, cycles):
    if '"compact_boundary"' in line:
        return 0, cycles + 1
    if '"usage"' in line:
        tokens = _parse_usage_tokens(line)
        if tokens is not None:
            return tokens, cycles
    return ctx, cycles


def read_context(transcript_path):
    """Return (last_context_tokens, compaction_count)."""
    ctx, cycles = 0, 0
    with open(transcript_path, errors="ignore") as handle:
        for line in handle:
            ctx, cycles = _process_transcript_line(line, ctx, cycles)
    return ctx, cycles


def load_state(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except Exception:
        return {"saved": -1, "reread": 0}


def save_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        json.dump(state, handle)


def _build_hard_message(ctx, target):
    return (
        "CONTEXT GUARD: context is ~%dk and the window is %dk. Before the next turn, write the "
        "working state to %s (goal, current state, decisions, exact next steps, key paths; "
        "replace, do not append; no logs; at most 3000 characters). Then tell the owner in one "
        "line to continue in a new thread. Do not keep working in this thread."
        % (ctx // 1000, WINDOW // 1000, target)
    )


def _build_reread_message(need_reread, notes, cycles, state):
    if not need_reread:
        return None
    state["reread"] = cycles
    return (
        "CONTEXT GUARD: this thread was just compacted. Re-read %s "
        "(if it exists) and the latest entry of the repository CHANGELOG.md before acting."
        % notes
    )


def _build_save_message(need_save, ctx, is_master, notes, cycles, state):
    if not need_save:
        return None
    state["saved"] = cycles
    extra = ", one line per running child process" if is_master else ""
    return (
        "CONTEXT GUARD: context is ~%dk; automatic compaction is near. "
        "After answering, save the working state to %s: goal, current state, decisions, exact next steps%s."
        % (ctx // 1000, notes, extra)
    )


def _build_soft_messages(need_reread, need_save, ctx, is_master, notes, cycles, state):
    msgs = []
    reread_msg = _build_reread_message(need_reread, notes, cycles, state)
    if reread_msg:
        msgs.append(reread_msg)
    save_msg = _build_save_message(need_save, ctx, is_master, notes, cycles, state)
    if save_msg:
        msgs.append(save_msg)
    return msgs


def _read_stdin():
    try:
        return json.load(sys.stdin)
    except Exception:
        return None


def _get_transcript_path(data):
    if not data:
        return None
    path = data.get("transcript_path") or ""
    return path if os.path.isfile(path) else None


def _init_state(state, cycles):
    if state.get("reread", 0) == 0 and state.get("saved", -1) == -1:
        state["reread"] = cycles
    return state


def _check_triggers(ctx, cycles, state):
    need_reread = cycles > state.get("reread", 0)
    need_save = ctx >= SAVE and state.get("saved", -1) < cycles
    hard = ctx >= HARD
    return need_reread, need_save, hard


def _resolve_notes(data):
    cwd = data.get("cwd") or os.getcwd()
    notes = notes_path(cwd)
    is_master = notes.startswith(os.path.join(memory_dir(), "masters"))
    return cwd, notes, is_master


def _resolve_hard_target(notes, is_master, cwd):
    if is_master:
        return notes
    base = cwd or HOME
    return os.path.join(base, "HANDOFF.md")


def _generate_messages(hard, ctx, cwd, notes, is_master, need_reread, need_save, cycles, state):
    if hard:
        target = _resolve_hard_target(notes, is_master, cwd)
        return [_build_hard_message(ctx, target)]
    return _build_soft_messages(need_reread, need_save, ctx, is_master, notes, cycles, state)


def _should_trigger_guard(need_reread, need_save, hard):
    return need_reread or need_save or hard


def _emit_guard_messages(messages):
    if messages:
        output(" ".join(messages))


def _get_state_path(data):
    sess_id = data.get("session_id") or "session"
    return os.path.join(STATE_DIR, f"{sess_id}.json")


def run_guard(data):
    transcript = _get_transcript_path(data)
    if not transcript:
        return
    ctx, cycles = read_context(transcript)
    state_path = _get_state_path(data)
    state = _init_state(load_state(state_path), cycles)
    need_reread, need_save, hard = _check_triggers(ctx, cycles, state)
    if not _should_trigger_guard(need_reread, need_save, hard):
        return
    cwd, notes, is_master = _resolve_notes(data)
    messages = _generate_messages(hard, ctx, cwd, notes, is_master, need_reread, need_save, cycles, state)
    save_state(state_path, state)
    _emit_guard_messages(messages)


def main():
    data = _read_stdin()
    if data:
        run_guard(data)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
