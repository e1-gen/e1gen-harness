#!/usr/bin/env bash
# Install the agent harness into the current user's home directory.
#
# Idempotent: existing files are never overwritten silently; JSON configs are merged.
# WSL-aware: uses a systemd user timer when systemd works, otherwise a cron entry.
set -Eeuo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CHECK_ONLY=0
NO_TIMER=0

HOME=${HOME:?HOME is not set}
GITHUB_ORG=${GITHUB_ORG:-}
MEMORY_REPO=${MEMORY_REPO:-agent-memory}
MEMORY_BRANCH=${MEMORY_BRANCH:-}
DEFAULT_BRANCH=main
MEMORY_GIT_URL=${MEMORY_GIT_URL:-}
INSTALL_PACKAGES=${INSTALL_PACKAGES:-auto}
AGENT_HARNESS_GIT_NAME=${AGENT_HARNESS_GIT_NAME:-Agent Harness}
AGENT_HARNESS_GIT_EMAIL=${AGENT_HARNESS_GIT_EMAIL:-agent-harness@example.com}

slug="-$(printf '%s' "${HOME#/}" | tr '/' '-')"
MEMORY_DIR=${MEMORY_DIR:-"$HOME/.claude/projects/$slug/memory"}

say() { printf '%s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage: ./install.sh [--check] [--no-timer]

Environment:
  GITHUB_ORG                  GitHub user/org for the memory repository
  MEMORY_REPO                 memory repository name (default: agent-memory)
  MEMORY_DIR                  explicit memory path
  MEMORY_BRANCH               sync branch (default: current branch)
  MEMORY_GIT_URL              full clone URL; overrides the derived URL
  INSTALL_PACKAGES            auto | never (default: auto)
  AGENT_HARNESS_GIT_NAME      commit name if Git has none
  AGENT_HARNESS_GIT_EMAIL     commit email if Git has none
EOF
}

parse_args() {
  while (($#)); do
    case "$1" in
      --check) CHECK_ONLY=1 ;;
      --no-timer) NO_TIMER=1 ;;
      -h|--help) usage; exit 0 ;;
      *) die "unknown argument: $1" ;;
    esac
    shift
  done
}

is_wsl() {
  [[ -r /proc/version ]] && grep -qi microsoft /proc/version 2>/dev/null
}

systemd_available() {
  [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null 2>&1 \
    && systemctl --user show-environment >/dev/null 2>&1
}

run_apt() {
  if ((EUID == 0)); then
    apt-get "$@"
  else
    sudo -n apt-get "$@"
  fi
}

ensure_packages() {
  local missing=""
  local need_cron=0
  command -v git >/dev/null 2>&1 || missing="$missing git"
  command -v python3 >/dev/null 2>&1 || missing="$missing python3"
  if ((NO_TIMER == 0)) && ! systemd_available; then
    need_cron=1
    command -v crontab >/dev/null 2>&1 || missing="$missing cron"
  fi
  if [[ -z "$missing" ]]; then
    return 0
  fi
  warn "missing packages:$missing"
  if [[ "$INSTALL_PACKAGES" == "never" ]]; then
    return 1
  fi
  if ! command -v apt-get >/dev/null 2>&1; then
    warn "no apt-get; install these packages with your package manager:$missing"
    return 1
  fi
  if ((EUID != 0)) && ! { command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; }; then
    warn "cannot install packages without root or passwordless sudo; install:$missing"
    return 1
  fi
  say "installing packages:$missing"
  # Word splitting is intentional: this is a package list.
  # shellcheck disable=SC2086
  run_apt update -qq
  # shellcheck disable=SC2086
  run_apt install -y $missing
  if ((need_cron)); then
    command -v crontab >/dev/null 2>&1 || return 1
  fi
  return 0
}

copy_tree_no_clobber() {
  local src=$1
  local dst=$2
  local file rel dest
  while IFS= read -r -d '' file; do
    rel=${file#"$src"/}
    dest="$dst/$rel"
    if [[ -e "$dest" || -L "$dest" ]]; then
      continue
    fi
    mkdir -p "$(dirname "$dest")"
    cp -p "$file" "$dest"
  done < <(find "$src" -type f -print0)
}

render() {
  local src=$1
  local dst=$2
  python3 "$SCRIPT_DIR/scripts/render.py" "$src" "$dst" "$HOME" "$MEMORY_DIR"
}

ensure_memory_repo() {
  if [[ -d "$MEMORY_DIR/.git" ]]; then
    say "memory repository exists: $MEMORY_DIR"
  else
    mkdir -p "$(dirname "$MEMORY_DIR")"
    local url=""
    if [[ -n "$MEMORY_GIT_URL" ]]; then
      url=$MEMORY_GIT_URL
    elif [[ -n "$GITHUB_ORG" ]]; then
      url="https://github.com/$GITHUB_ORG/$MEMORY_REPO.git"
    fi
    if [[ -n "$url" ]] && GIT_TERMINAL_PROMPT=0 git ls-remote "$url" >/dev/null 2>&1; then
      say "cloning memory repository: $url"
      git clone --quiet "$url" "$MEMORY_DIR"
    else
      if [[ -n "$url" ]]; then
        warn "remote is not reachable yet; creating a local repository with origin set"
      fi
      mkdir -p "$MEMORY_DIR"
      local init_branch=${MEMORY_BRANCH:-$DEFAULT_BRANCH}
      if ! git init --quiet --initial-branch="$init_branch" "$MEMORY_DIR" 2>/dev/null; then
        git init --quiet "$MEMORY_DIR"
        git -C "$MEMORY_DIR" symbolic-ref HEAD "refs/heads/$init_branch"
      fi
      if [[ -n "$url" ]]; then
        git -C "$MEMORY_DIR" remote add origin "$url"
      fi
    fi
  fi

  copy_tree_no_clobber "$SCRIPT_DIR/memory-template" "$MEMORY_DIR"
  copy_tree_no_clobber "$SCRIPT_DIR/bb" "$MEMORY_DIR/bb"
  copy_tree_no_clobber "$SCRIPT_DIR/templates" "$MEMORY_DIR/templates"

  # An empty remote may default to another branch name. Keep that name unless the user
  # explicitly asked for a different branch with MEMORY_BRANCH.
  if ! git -C "$MEMORY_DIR" rev-parse --verify HEAD >/dev/null 2>&1 && [[ -n "$MEMORY_BRANCH" ]]; then
    git -C "$MEMORY_DIR" symbolic-ref HEAD "refs/heads/$MEMORY_BRANCH"
  fi

  if [[ -z "$(git -C "$MEMORY_DIR" config user.email 2>/dev/null || true)" ]]; then
    git -C "$MEMORY_DIR" config user.name "$AGENT_HARNESS_GIT_NAME"
    git -C "$MEMORY_DIR" config user.email "$AGENT_HARNESS_GIT_EMAIL"
  fi

  if ! git -C "$MEMORY_DIR" rev-parse --verify HEAD >/dev/null 2>&1; then
    git -C "$MEMORY_DIR" add -A
    git -C "$MEMORY_DIR" commit --quiet -m "memory: initial template"
  fi
}

ensure_links() {
  if [[ -L "$HOME/CLAUDE.md" ]]; then
    if [[ "$(readlink "$HOME/CLAUDE.md")" != "$MEMORY_DIR/CLAUDE.md" ]]; then
      warn "$HOME/CLAUDE.md points elsewhere; leaving it alone"
    fi
  elif [[ -e "$HOME/CLAUDE.md" ]]; then
    warn "$HOME/CLAUDE.md already exists; leaving it alone"
  else
    ln -s "$MEMORY_DIR/CLAUDE.md" "$HOME/CLAUDE.md"
    say "linked $HOME/CLAUDE.md -> $MEMORY_DIR/CLAUDE.md"
  fi

  if [[ -e "$HOME/AGENTS.md" || -L "$HOME/AGENTS.md" ]]; then
    say "$HOME/AGENTS.md exists; leaving it alone"
  else
    ln -s "$HOME/CLAUDE.md" "$HOME/AGENTS.md"
    say "linked $HOME/AGENTS.md -> $HOME/CLAUDE.md"
  fi
}

merge_json() {
  local mode=$1
  local file=$2
  if ! python3 -m json.tool "$file" >/dev/null 2>&1; then
    warn "$file is not valid JSON; leaving it alone"
    return 0
  fi
  local backup
  backup="$file.bak.$(date +%Y%m%d%H%M%S)"
  cp -p "$file" "$backup"
  if ! python3 "$SCRIPT_DIR/scripts/merge_config.py" "$mode" "$file" --home "$HOME" --memory-dir "$MEMORY_DIR"; then
    cp -p "$backup" "$file"
    warn "merge failed for $file; original restored; add the memory paths/hook by hand"
    return 1
  fi
  if cmp -s "$file" "$backup"; then
    rm -f "$backup"
  else
    say "updated $file (backup: $backup)"
  fi
}

install_claude() {
  mkdir -p "$HOME/.claude"
  if [[ -e "$HOME/.claude/CLAUDE.md" ]]; then
    say "$HOME/.claude/CLAUDE.md exists; leaving it alone"
  else
    render "$SCRIPT_DIR/config/claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md"
    say "created $HOME/.claude/CLAUDE.md"
  fi

  if [[ -e "$HOME/.claude/settings.json" ]]; then
    merge_json claude-settings "$HOME/.claude/settings.json" || warn "Claude settings were not changed; merge the hook manually"
  else
    render "$SCRIPT_DIR/config/claude/settings.json" "$HOME/.claude/settings.json"
    say "created $HOME/.claude/settings.json"
  fi
}

install_opencode() {
  mkdir -p "$HOME/.config/opencode"
  if [[ -e "$HOME/.config/opencode/opencode.json" ]]; then
    merge_json opencode "$HOME/.config/opencode/opencode.json" || warn "opencode config was not changed; add the instructions manually"
  elif [[ -e "$HOME/.config/opencode/opencode.jsonc" ]]; then
    warn "opencode.jsonc exists; add these paths to its instructions[] yourself:"
    warn "  $HOME/CLAUDE.md, $MEMORY_DIR/MEMORY.md, $MEMORY_DIR/feedback_logging_hierarchy.md"
  else
    render "$SCRIPT_DIR/config/opencode/opencode.json" "$HOME/.config/opencode/opencode.json"
    say "created $HOME/.config/opencode/opencode.json"
  fi
}

install_skills() {
  mkdir -p "$HOME/.claude/skills" "$HOME/.agents/skills"
  local name src dst link
  for name in ub-mode agent-memory-audit; do
    src="$SCRIPT_DIR/config/skills/$name"
    dst="$HOME/.claude/skills/$name"
    if [[ -e "$dst" ]]; then
      say "skill exists: $dst"
    else
      cp -R "$src" "$dst"
      say "installed skill: $dst"
    fi
    link="$HOME/.agents/skills/$name"
    if [[ -e "$link" || -L "$link" ]]; then
      say "skill link exists: $link"
    else
      ln -s "$dst" "$link"
      say "linked skill: $link -> $dst"
    fi
  done
}

configure_git() {
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    gh auth setup-git >/dev/null 2>&1 || true
  fi
  if [[ -z "$(git config --global --get-all credential.helper 2>/dev/null || true)" ]]; then
    git config --global credential.helper store
    say "configured Git credential.helper=store"
    say "after 'gh auth login' run 'gh auth setup-git' to use the GitHub helper instead"
  fi
  say "memory remote: $(git -C "$MEMORY_DIR" remote get-url origin 2>/dev/null || printf 'none (local only)')"
}

write_unit() {
  local path=$1
  local tmp
  tmp=$(mktemp)
  cat > "$tmp"
  if [[ -f "$path" ]] && cmp -s "$tmp" "$path"; then
    rm -f "$tmp"
  else
    mv "$tmp" "$path"
  fi
}

install_systemd_timer() {
  local dir="$HOME/.config/systemd/user"
  mkdir -p "$dir"
  write_unit "$dir/agent-memory-sync.service" <<EOF
[Unit]
Description=Sync the agent memory repository
After=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash "$MEMORY_DIR/ops/memory-sync.sh"
EOF
  write_unit "$dir/agent-memory-sync.timer" <<EOF
[Unit]
Description=Sync the agent memory repository every 30 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=30min
Persistent=true

[Install]
WantedBy=timers.target
EOF
  systemctl --user daemon-reload >/dev/null 2>&1 || return 1
  systemctl --user enable --now agent-memory-sync.timer >/dev/null 2>&1 || return 1
  loginctl enable-linger "$(id -un)" >/dev/null 2>&1 || true
  say "installed systemd user timer: agent-memory-sync.timer"
  return 0
}

install_cron() {
  command -v crontab >/dev/null 2>&1 || return 1
  local logdir="$HOME/.local/state/agent-harness"
  mkdir -p "$logdir"
  local line
  line="*/30 * * * * /bin/bash \"$MEMORY_DIR/ops/memory-sync.sh\" >> \"$logdir/sync.log\" 2>&1 # agent-harness-memory-sync"
  local tmp
  tmp=$(mktemp)
  crontab -l 2>/dev/null | grep -v 'agent-harness-memory-sync' > "$tmp" || true
  printf '%s\n' "$line" >> "$tmp"
  crontab "$tmp"
  rm -f "$tmp"
  say "installed cron entry: agent-harness-memory-sync (every 30 minutes)"
  if ((EUID == 0)); then
    service cron start >/dev/null 2>&1 || true
  elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    sudo -n service cron start >/dev/null 2>&1 || true
  fi
  if is_wsl; then
    say "WSL without systemd: start cron with 'sudo service cron start' (see README)"
  fi
  return 0
}

install_schedule() {
  if ((NO_TIMER)); then
    say "timer disabled by --no-timer"
    say "run manually: /bin/bash \"$MEMORY_DIR/ops/memory-sync.sh\""
    return 0
  fi
  if systemd_available && install_systemd_timer; then
    return 0
  fi
  if install_cron; then
    return 0
  fi
  warn "no timer installed; run the sync manually or add a scheduler entry:"
  warn "  /bin/bash \"$MEMORY_DIR/ops/memory-sync.sh\""
}

check_file() {
  local name=$1
  local path=$2
  if [[ -e "$path" || -L "$path" ]]; then
    say "OK   $name: $path"
    return 0
  fi
  warn "MISS $name: $path"
  return 1
}

check_json() {
  local name=$1
  local path=$2
  if [[ ! -e "$path" ]]; then
    warn "MISS $name: $path"
    return 1
  fi
  if python3 -m json.tool "$path" >/dev/null 2>&1; then
    say "OK   $name: valid JSON"
    return 0
  fi
  warn "BAD  $name: invalid JSON ($path)"
  return 1
}

check_all() {
  local failures=0
  say "home: $HOME"
  say "memory: $MEMORY_DIR"
  if is_wsl; then say "WSL: yes"; else say "WSL: no"; fi
  if systemd_available; then say "systemd user manager: available"; else say "systemd user manager: not available (cron fallback)"; fi

  check_file "master map" "$HOME/CLAUDE.md" || failures=$((failures + 1))
  check_file "agents link" "$HOME/AGENTS.md" || failures=$((failures + 1))
  check_file "memory index" "$MEMORY_DIR/MEMORY.md" || failures=$((failures + 1))
  check_file "logging rule" "$MEMORY_DIR/feedback_logging_hierarchy.md" || failures=$((failures + 1))
  check_file "sync script" "$MEMORY_DIR/ops/memory-sync.sh" || failures=$((failures + 1))
  check_file "context guard" "$MEMORY_DIR/ops/context-guard.py" || failures=$((failures + 1))
  check_file "claude memory" "$HOME/.claude/CLAUDE.md" || failures=$((failures + 1))
  check_json "claude settings" "$HOME/.claude/settings.json" || failures=$((failures + 1))
  if [[ -e "$HOME/.config/opencode/opencode.json" ]]; then
    check_json "opencode config" "$HOME/.config/opencode/opencode.json" || failures=$((failures + 1))
  elif [[ -e "$HOME/.config/opencode/opencode.jsonc" ]]; then
    say "OK   opencode config: opencode.jsonc (add the memory paths to instructions[] manually)"
  else
    warn "MISS opencode config: $HOME/.config/opencode/opencode.json"
    failures=$((failures + 1))
  fi
  check_file "ub-mode skill" "$HOME/.claude/skills/ub-mode/SKILL.md" || failures=$((failures + 1))
  check_file "memory-audit skill" "$HOME/.claude/skills/agent-memory-audit/SKILL.md" || failures=$((failures + 1))
  check_file "product template" "$MEMORY_DIR/templates/PRODUCT.md" || failures=$((failures + 1))
  check_file "verify template" "$MEMORY_DIR/templates/verify/SKILL.md" || failures=$((failures + 1))

  if [[ -d "$MEMORY_DIR/.git" ]]; then
    say "OK   memory git: branch $(git -C "$MEMORY_DIR" symbolic-ref --short HEAD 2>/dev/null || printf 'detached')"
    say "OK   memory remote: $(git -C "$MEMORY_DIR" remote get-url origin 2>/dev/null || printf 'none (local only)')"
    if [[ -f "$HOME/.local/state/agent-harness/memory-sync.state" ]]; then
      say "last sync: $(cat "$HOME/.local/state/agent-harness/memory-sync.state")"
    fi
  else
    warn "MISS memory git repository: $MEMORY_DIR"
    failures=$((failures + 1))
  fi

  if systemd_available && [[ -f "$HOME/.config/systemd/user/agent-memory-sync.timer" ]]; then
    say "OK   timer: systemd user timer installed"
  elif command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q 'agent-harness-memory-sync'; then
    say "OK   timer: cron entry installed"
  else
    warn "MISS timer: no systemd timer and no cron entry"
    failures=$((failures + 1))
  fi

  for cmd in bb opencode claude; do
    if command -v "$cmd" >/dev/null 2>&1; then
      say "OK   command: $cmd"
    else
      warn "command not installed: $cmd (see README)"
    fi
  done

  if ((failures)); then
    warn "$failures check(s) failed"
    return 1
  fi
  say "all checks passed"
  return 0
}

main() {
  parse_args "$@"
  say "agent harness installer"
  say "source: $SCRIPT_DIR"
  say "memory: $MEMORY_DIR"

  if ((CHECK_ONLY)); then
    check_all
    return
  fi

  if ! ensure_packages; then
    die "install the prerequisites first (git, python3, cron) or set INSTALL_PACKAGES=auto"
  fi

  ensure_memory_repo
  ensure_links
  install_claude
  install_opencode
  install_skills
  configure_git
  install_schedule

  say ""
  say "done. next steps:"
  say "  1. run: /bin/bash \"$MEMORY_DIR/ops/memory-sync.sh\""
  say "  2. configure your agent runner environment (Claude Code, OpenCode, or BB)"
  say "  3. install agents: npm install -g @anthropic-ai/claude-code opencode-ai"
  say "  4. verify: ./install.sh --check"
}

main "$@"
