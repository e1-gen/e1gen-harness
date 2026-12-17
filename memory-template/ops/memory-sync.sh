#!/usr/bin/env bash
# Safe, low-resource sync for the memory working tree.
#
# The script may live inside the memory repository (<memory>/ops/memory-sync.sh),
# so it derives its own default paths. Every path can be overridden with env vars.
set -Eeuo pipefail

SELF_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MEMORY_DIR=${MEMORY_DIR:-$(cd "$SELF_DIR/.." && pwd)}
MEMORY_BRANCH=${MEMORY_BRANCH:-}
MEMORY_STATE=${MEMORY_STATE:-${XDG_STATE_HOME:-$HOME/.local/state}/agent-harness/memory-sync.state}
MEMORY_LOCK=${MEMORY_LOCK:-${TMPDIR:-/tmp}/agent-memory-sync.lock}
MEMORY_SNAPSHOT_FILES=${MEMORY_SNAPSHOT_FILES:-"$HOME/CLAUDE.md:$HOME/AGENTS.md:$HOME/.claude/CLAUDE.md"}
PATH=${PATH:-/usr/local/bin:/usr/bin:/bin}
export PATH

log() {
  if command -v logger >/dev/null 2>&1; then
    logger -t agent-memory-sync -- "$*"
  else
    printf '%s\n' "$*" >&2
  fi
}

state_write() {
  mkdir -p "$(dirname "$MEMORY_STATE")"
  printf '%s\n' "$*" > "$MEMORY_STATE"
}

on_exit() {
  local rc=${1:-$?}
  if (( rc != 0 )); then
    state_write "FAIL $(date -u +%Y-%m-%dT%H:%M:%SZ) rc=$rc"
    log "FAILED rc=$rc; inspect: journalctl -t agent-memory-sync on systemd hosts"
  fi
}
trap 'on_exit' EXIT

# One sync at a time. Prefer flock; fall back to a lock directory on minimal systems.
if command -v flock >/dev/null 2>&1; then
  exec 9>"$MEMORY_LOCK"
  flock -n 9 || exit 0
else
  lockdir="${MEMORY_LOCK}.d"
  mkdir "$lockdir" 2>/dev/null || exit 0
  trap 'rc=$?; rmdir "$lockdir" 2>/dev/null || true; on_exit "$rc"' EXIT
fi

if [[ ! -d "$MEMORY_DIR/.git" ]]; then
  log "not a git repository: $MEMORY_DIR"
  exit 2
fi

cd "$MEMORY_DIR"

# Never let an automatic job turn an accidental local deletion into history.
if git status --porcelain | grep -Eq '^( D|D |DD|RD|UD|DU)'; then
  log "refusing automatic sync: tracked deletion detected"
  exit 3
fi

branch=$MEMORY_BRANCH
if [[ -z "$branch" ]]; then
  branch=$(git symbolic-ref --short HEAD 2>/dev/null || true)
fi
if [[ -z "$branch" ]]; then
  log "not on a branch; refusing to sync a detached HEAD"
  exit 2
fi

has_remote=0
if git remote get-url origin >/dev/null 2>&1; then
  has_remote=1
fi

if (( has_remote )); then
  git fetch --quiet origin "$branch" 2>/dev/null || true
fi

# Snapshot the always-loaded instruction files, if they are regular files.
# Symlinks point into this repository and are skipped on purpose.
if [[ -n "$MEMORY_SNAPSHOT_FILES" ]]; then
  host=$(hostname -s 2>/dev/null || printf 'host')
  ws="$MEMORY_DIR/workspace/$host"
  mkdir -p "$ws"
  IFS=':' read -r -a snapshots <<< "$MEMORY_SNAPSHOT_FILES"
  for f in "${snapshots[@]}"; do
    [[ -f "$f" && ! -L "$f" ]] || continue
    dest="$ws/$(printf '%s' "${f#/}" | tr '/' '_')"
    cmp -s "$f" "$dest" 2>/dev/null || cp -p "$f" "$dest"
  done
fi

if [[ -n "$(git status --porcelain)" ]]; then
  git add -A
  git commit -m "memory: snapshot $(date -u +%Y-%m-%dT%H:%MZ)"
fi

if (( has_remote == 0 )); then
  state_write "OK $(date -u +%Y-%m-%dT%H:%M:%SZ) $(git rev-parse HEAD) (local only, no remote)"
  log "OK $(git rev-parse HEAD) (local only)"
  trap - EXIT
  exit 0
fi

# Another machine may push between our fetch and push. Retry the whole
# fetch/merge/push cycle; never reset local memory.
push_ok=0
for attempt in 1 2 3 4 5; do
  git fetch --quiet origin "$branch" 2>/dev/null || true
  if git rev-parse --verify --quiet "refs/remotes/origin/$branch" >/dev/null; then
    if ! git merge-base --is-ancestor "origin/$branch" HEAD; then
      if ! git merge --no-edit "origin/$branch"; then
        git merge --abort || true
        log "merge conflict; local work preserved and push stopped"
        exit 4
      fi
    fi
  fi

  if git push --quiet -u origin "$branch"; then
    push_ok=1
    break
  fi
  log "push raced with another writer; retrying ($attempt/5)"
done

if (( push_ok == 0 )); then
  log "push still rejected after 5 attempts"
  exit 6
fi

git fetch --quiet origin "$branch" 2>/dev/null || true
local_head=$(git rev-parse HEAD)
remote_head=$(git rev-parse "origin/$branch")
if [[ "$local_head" != "$remote_head" ]]; then
  log "verification failed: local=$local_head remote=$remote_head"
  exit 5
fi

state_write "OK $(date -u +%Y-%m-%dT%H:%M:%SZ) $local_head"
log "OK $local_head"
trap - EXIT
