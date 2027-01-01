#!/usr/bin/env bash
# hooks/run without python3: a project with no pipeline.toml passes (nothing to guard); one with
# a pipeline.toml, or with SCRAPE_HARNESS_PIPELINE set, still fails closed (exit 2).
set -uo pipefail
run="$(cd "$(dirname "$0")/.." && pwd)/hooks/run"
S=$(mktemp -d "${TMPDIR:-/tmp}/sh-entry.XXXX")
mkdir -p "$S/bin" "$S/plain" "$S/pipeline"
: >"$S/pipeline/pipeline.toml"
fail=0; n=0
check() { # want label env...
  local want=$1 label=$2; shift 2
  n=$((n + 1))
  echo '{}' | env -i PATH="$S/bin" "$@" /bin/sh "$run" bash >/dev/null 2>&1
  local rc=$?
  [ "$rc" = "$want" ] || { fail=$((fail + 1)); echo "FAIL $label: want $want, got $rc"; }
}
check 0 "no pipeline, no python3" CLAUDE_PROJECT_DIR="$S/plain"
check 2 "pipeline.toml, no python3" CLAUDE_PROJECT_DIR="$S/pipeline"
check 2 "SCRAPE_HARNESS_PIPELINE set to a missing file, no python3" CLAUDE_PROJECT_DIR="$S/plain" SCRAPE_HARNESS_PIPELINE="$S/nope.toml"
echo "$((n - fail))/$n scrape-harness entry cases pass"
[ "$fail" = 0 ]
