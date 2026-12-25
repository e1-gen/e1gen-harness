#!/usr/bin/env python3
"""Synchronize bb task dispatch presets with presets.json."""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BB = os.environ.get("BB_BIN", "bb")
STATE = HERE / "presets.state.json"
ORDER = ["none", "low", "medium", "high", "xhigh", "max", "ultra"]


def _exec_bb(args):
    return subprocess.run([BB, *args, "--json"], capture_output=True, text=True, timeout=180)


def _parse_bb_output(result):
    try:
        return json.loads(result.stdout or "{}")
    except ValueError:
        msg = (result.stdout + result.stderr)[-300:]
        return {"ok": False, "error": {"message": msg}}


def bb(*args, check=True):
    result = _exec_bb(args)
    if not check:
        return {"ok": False}
    return _parse_bb_output(result)


def _extract_model_efforts(model):
    raw = model.get("supportedReasoningEfforts") or []
    return [e if isinstance(e, str) else e.get("reasoningEffort") for e in raw]


def _format_model_entry(model):
    return {
        "name": model.get("displayName") or model["id"],
        "efforts": _extract_model_efforts(model),
        "default": model.get("defaultReasoningEffort"),
    }


def _get_models_list(data):
    return data if isinstance(data, list) else data.get("models", [])


def catalog(provider):
    data = bb("provider", "models", provider)
    return {m["id"]: _format_model_entry(m) for m in _get_models_list(data)}


def effort(rule, model):
    if rule == "default":
        return model["default"] or (model["efforts"] or ["medium"])[0]
    if rule == "highest":
        return max(model["efforts"], key=ORDER.index) if model["efforts"] else (model["default"] or "medium")
    return rule


def permission_for(config, provider):
    perms = config.get("permission", {})
    return perms.get(provider, perms.get("default", "full"))


def _process_pinned(item, config, catalogs, wanted, skipped):
    prov = item["provider"]
    if prov not in catalogs:
        catalogs[prov] = catalog(prov)
    model = catalogs[prov].get(item["model"])
    if not model:
        skipped.append("%s: model %s is not in catalog" % (item.get("name", "?"), item["model"]))
        return
    eff = effort(item.get("reasoning", "default"), model)
    perm = item.get("permission") or permission_for(config, prov)
    wanted.append((item["name"], prov, item["model"], eff, perm))


def _clean_model_display_name(name):
    short = name.split("/", 1)[-1]
    return short.replace(" (free only)", "").replace(" Free", "")


def _build_auto_preset_entry(rule, prov, model_id, model, config):
    short = _clean_model_display_name(model["name"])
    eff = effort(rule.get("reasoning", "default"), model)
    name = "%s · %s · %s" % (rule["label"], short, eff)
    return (name, prov, model_id, eff, permission_for(config, prov))


def _ensure_catalog(prov, catalogs):
    if prov not in catalogs:
        catalogs[prov] = catalog(prov)
    return catalogs[prov]


def _process_auto(rule, config, catalogs, wanted):
    prov = rule["provider"]
    cat = _ensure_catalog(prov, catalogs)
    for model_id, model in cat.items():
        if re.search(rule["match"], model_id):
            wanted.append(_build_auto_preset_entry(rule, prov, model_id, model, config))


def wanted_presets(config):
    catalogs, wanted, skipped = {}, [], []
    for item in config.get("pinned", []):
        _process_pinned(item, config, catalogs, wanted, skipped)
    for rule in config.get("auto", []):
        _process_auto(rule, config, catalogs, wanted)
    return wanted, skipped


def load_state():
    try:
        return set(json.loads(STATE.read_text()))
    except Exception:
        return set()


def _is_preset_same(old, provider, model, level, permission, instructions):
    if not old:
        return False
    current = (
        old.get("providerId"),
        old.get("modelId"),
        old.get("reasoningLevel"),
        old.get("permissionMode"),
        (old.get("instructions") or "").strip(),
    )
    return current == (provider, model, level, permission, instructions)


def _handle_existing_preset(name, managed, args, skipped) -> bool:
    """Return True when an existing preset may be recreated after deletion."""
    if name not in managed and not args.adopt:
        skipped.append("%s: hand-made preset, skipping" % name)
        return False
    if args.dry_run:
        return True
    res = bb("tasks", "preset", "delete", name)
    if isinstance(res, dict) and res.get("ok") is False:
        skipped.append("%s: delete failed" % name)
        return False
    return True


def _create_preset(name, provider, model, level, permission, instructions, args, skipped):
    if not args.dry_run:
        res = bb(
            "tasks", "preset", "create",
            "--name", name,
            "--provider", provider,
            "--model", model,
            "--reasoning", level,
            "--permission", permission,
            "--instructions", instructions,
        )
        if res.get("ok") is False:
            skipped.append("%s: create failed" % name)
    return 1, 0


def _sync_single(name, provider, model, level, permission, instructions, have, managed, args, skipped):
    old = have.get(name)
    if _is_preset_same(old, provider, model, level, permission, instructions):
        return 0, 0
    if old and not _handle_existing_preset(name, managed, args, skipped):
        return 0, 0
    made, _ = _create_preset(name, provider, model, level, permission, instructions, args, skipped)
    return (0, made) if old else (made, 0)


def _parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--adopt", action="store_true")
    return parser.parse_args(argv)


def _load_config_and_instr(cfg_path):
    if not cfg_path.exists():
        return None, None
    config = json.loads(cfg_path.read_text())
    instr_file = config.get("instructions_file", "preset_instructions.md")
    instr = (HERE / instr_file).read_text().strip()
    return config, instr


def _execute_sync(wanted, instr, have, managed, args, skipped):
    made, changed = 0, 0
    for name, prov, mod, lvl, perm in wanted:
        m, c = _sync_single(name, prov, mod, lvl, perm, instr, have, managed, args, skipped)
        made += m
        changed += c
    return made, changed


def _persist_state(wanted, dry_run):
    if not dry_run:
        names = sorted(item[0] for item in wanted)
        STATE.write_text(json.dumps(names, ensure_ascii=False, indent=1) + "\n")


def run_sync(args, cfg_path=None):
    config, instr = _load_config_and_instr(cfg_path or (HERE / "presets.json"))
    if not config:
        return 0
    wanted, skipped = wanted_presets(config)
    managed = load_state()
    have = {p["name"]: p for p in bb("tasks", "preset", "list").get("presets", [])}
    _execute_sync(wanted, instr, have, managed, args, skipped)
    _persist_state(wanted, args.dry_run)
    return 0


def main():
    return run_sync(_parse_args())


if __name__ == "__main__":
    sys.exit(main())
