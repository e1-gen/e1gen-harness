# Test report

Date: 2026-11-09. Image: `ubuntu:24.04` (no systemd), fresh container. This is the same
environment class as Windows WSL2 with systemd disabled.

## What was tested

0. A literal walkthrough of README steps 1-6 in a clean `ubuntu:24.04` container. Container-only
   substitutions: a local bare repository instead of `gh repo create` (no GitHub credentials in
   the test), `MEMORY_GIT_URL=file://...` instead of `GITHUB_ORG/MEMORY_REPO`, and no sign-in for
   the CLIs. All other commands are the README commands.


1. `./install.sh` as a new user (`tester`) with an empty local bare repository as the memory remote.
2. A second `./install.sh` run: no duplicate cron entry, no overwritten files.
3. `memory-sync.sh`: commit and push to the local bare origin; sync state reports `OK`.
4. `./install.sh --check`: all file/config/timer checks pass.
5. `opencode debug config`: `instructions[]` contains `CLAUDE.md`, `MEMORY.md` and the logging rule.
6. `opencode debug skill`: lists `ub-mode` and `agent-memory-audit`.
7. `claude doctor`: Claude Code starts, reads settings, reports the installation as healthy apart from
   a container-specific npm-global permission warning.
8. Agent CLI integration tests pass and status check works.
9. `crontab -l` contains exactly one `agent-harness-memory-sync` entry.
10. `shellcheck` on `install.sh`, `memory-sync.sh`, `container-smoke.sh`: no findings.
11. Python syntax check on all Python scripts; JSON validity check on all JSON templates.
12. Review fixes: the hook command is quoted (a home directory with spaces works), a failed JSON
    merge restores the original file and lets the installer continue, the README clone directory
    matches, the sync path in the README uses the leading-dash slug, and the smoke test is executable.

## Result

Passed. Reproduce with:

```bash
./tests/container-smoke.sh
```

The script needs Docker and network access (it installs Node.js 22 and the three CLIs inside the
container). It uses a local bare repository, so no GitHub credentials are required.

## Known limitations

- The systemd timer path is implemented but was not exercised in a container; the container has no
  systemd. On a WSL machine with `[boot] systemd=true`, `install.sh` uses the timer, otherwise cron.
- The test installs the CLIs as root, which makes `claude doctor` warn that the npm global folder is
  not writable by the user. A real user should install them with a user-level npm prefix or nvm.
- `claude doctor` cannot show the prompt text without credentials; the test proves that the files
  are installed, JSON is valid and the binary runs. Claude Code loads `~/.claude/CLAUDE.md` and the
  hook from `~/.claude/settings.json` by design.
