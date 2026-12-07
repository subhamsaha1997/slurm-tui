#!/usr/bin/env bash
# Run serially to avoid pseudo-terminal startup contention; continue to report failures.
set -u
cd "$(dirname "$0")/.." || exit 1
export TERM=xterm-256color
failed=0
for test in tests/test.sh tests/*-test.sh tests/*-test.py tests/ui-actions.py; do
  printf '\n=== %s ===\n' "$test"
  if [[ $test == *.sh ]]; then bash "$test"; else python3 "$test"; fi
  rc=$?
  printf '=== exit %s: %s ===\n' "$rc" "$test"
  if ((rc)); then failed=1; fi
done
exit "$failed"
