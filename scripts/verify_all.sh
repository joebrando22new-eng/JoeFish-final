#!/usr/bin/env bash
# Full verification runner: bot + daemon suites, Electron checks, A/B sweep.
# Usage: bash scripts/verify_all.sh [--fast]   (--fast skips the A/B sweep)
set -uo pipefail
cd "$(dirname "$0")/.."

FAST=0
[[ "${1:-}" == "--fast" ]] && FAST=1

PASS=0; FAIL=0; SKIP=0
note() { printf '%s\n' "$*"; }
ok()   { PASS=$((PASS+1)); note "PASS  $*"; }
bad()  { FAIL=$((FAIL+1)); note "FAIL  $*"; }
skip() { SKIP=$((SKIP+1)); note "SKIP  $*"; }

LOG="$(mktemp)"
trap 'rm -f "$LOG"' EXIT

# gate <label> <cmd...> : PASS/FAIL on exit code, tail of log on failure
gate() {
  local label="$1"; shift
  note "== $label =="
  if "$@" >"$LOG" 2>&1; then
    ok "$label"
  else
    bad "$label"
    tail -8 "$LOG" | sed 's/^/    /'
  fi
}

gate "compileall joefish" python3 -m compileall -q joefish/src joefish/tests
gate "compileall engine-daemon" python3 -m compileall -q joefish-electron/engine-daemon/src joefish-electron/engine-daemon/tests
gate "pytest joefish" python3 -m pytest -q joefish
gate "pytest engine-daemon" python3 -m pytest -q joefish-electron/engine-daemon

if command -v node >/dev/null; then
  gate "electron unit tests" node joefish-electron/tools/verify/unit_tests.js
else
  skip "electron unit tests (node absent)"
fi

gate "renderer pin check" python3 joefish-electron/tools/patch/patch_renderer.py --check
gate "version single-source" python3 joefish-electron/tools/build/check_version.py

note "== asyncio support =="
if python3 -c 'import pytest_asyncio' 2>/dev/null; then
  ok "pytest-asyncio importable"
  collected="$(python3 -m pytest --collect-only -q joefish/tests/test_issue32_field_repair.py 2>&1 | tail -1)"
  case "$collected" in
    *skipped*|*"no tests ran"*) bad "async tests collected as skipped: $collected" ;;
    *) ok "async tests collect cleanly" ;;
  esac
else
  bad "pytest-asyncio absent - async repair tests silently skip"
  note "  pip install pytest-asyncio"
fi

gate "tuner selfcheck" python3 joefish-electron/tools/verify/tuner_ab.py --selfcheck --ticks 1500

if [[ "$FAST" -eq 0 ]]; then
  note "== tuner A/B sweep (24 seeds x 1500 ticks per knob) =="
  for k in theta fresh_pk cost_cap_frac cold_ticks rearm; do
    out="$(python3 joefish-electron/tools/verify/tuner_ab.py --seeds 24 --ticks 1500 --knob "$k" 2>&1)"
    v="$(printf '%s' "$out" | sed -n 's/^verdict: //p')"
    p="$(printf '%s' "$out" | sed -n 's/.*sign test p=\([0-9.]*\).*/\1/p')"
    note "  $k: verdict=${v:-?} p=${p:-?}"
    case "$v" in
      harmful) bad "A/B $k harmful (p=$p)" ;;
      inert)   skip "A/B $k inert - no signal in this harness" ;;
      *)       ok "A/B $k -> $v (p=$p)" ;;
    esac
  done
else
  skip "tuner A/B sweep (--fast)"
fi

note ""
note "== summary: PASS=$PASS FAIL=$FAIL SKIP=$SKIP =="
[[ "$FAIL" -eq 0 ]]
