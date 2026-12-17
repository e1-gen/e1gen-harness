#!/usr/bin/env bash
# Container smoke test for agent-harness in a clean Ubuntu environment.
#
# Usage: ./tests/container-smoke.sh [path-to-repo]
# Requires: docker, network access.
set -Eeuo pipefail

REPO_DIR=$(cd "${1:-$(dirname "${BASH_SOURCE[0]}")/..}" && pwd)
IMAGE=${IMAGE:-ubuntu:24.04}
NAME="agent-harness-smoke-$$"
DOCKER=${DOCKER:-docker}

cleanup() {
  $DOCKER rm -f "$NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

$DOCKER run -d --name "$NAME" -v "$REPO_DIR:/src:ro" "$IMAGE" sleep infinity >/dev/null

run() {
  $DOCKER exec "$NAME" bash -lc "$*"
}

run_as_tester() {
  $DOCKER exec -u tester -e HOME=/home/tester "$NAME" bash -lc "$*"
}

echo "== prerequisites =="
run 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq git python3 python3-pip curl ca-certificates cron sudo >/dev/null'

echo "== test user =="
run 'id tester >/dev/null 2>&1 || useradd -m -s /bin/bash tester'

echo "== setup bare memory repository =="
run_as_tester 'git init --bare --initial-branch=main ~/memory-origin.git'

echo "== clone agent-harness and install =="
run_as_tester 'git config --global --add safe.directory "*"'
run_as_tester 'git clone /src ~/agent-harness'
run_as_tester 'cd ~/agent-harness && MEMORY_GIT_URL=file:///home/tester/memory-origin.git ./install.sh'

echo "== idempotency: repeated install =="
run_as_tester 'cd ~/agent-harness && MEMORY_GIT_URL=file:///home/tester/memory-origin.git ./install.sh'

echo "== verification =="
run_as_tester 'cd ~/agent-harness && ./install.sh --check'
run_as_tester 'cd ~/agent-harness && python3 -m unittest discover -s tests'
run_as_tester 'cd ~/agent-harness && python3 -m agent_harness.cli doctor'

echo "agent-harness container smoke test passed"
