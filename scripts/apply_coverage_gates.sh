#!/usr/bin/env bash
# Tests and gates for the profit levers, plus eval properties and mutation CI.
# Adapted to this tree: decay/veto-rate tests already live in test_issue34
# (ISSUE-034/035), so boost is ISSUE-036 and the gates are ISSUE-037.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { printf '\nFAILED: %s\n' "$1" >&2; exit 1; }
[[ -f joefish/src/fieldmem.py ]] || die "run from repo root"

w() { [[ -f "$1" ]] && { echo "  = $1"; cat >/dev/null; return; }; mkdir -p "$(dirname "$1")"; cat > "$1"; echo "  + $1"; }

# Decay extras not already in test_issue34_veto_rate.py (marker-guarded append)
F=joefish/tests/test_issue34_veto_rate.py
if grep -q 'test_epoch_zero_stamp_ages' "$F"; then
  echo "  = $F (decay extras present)"
else
  cat >> "$F" <<'EOF'


def test_epoch_zero_stamp_ages():
    # Regression: a falsy-ts check would freeze ts=0.0 forever.
    m = FieldMemory()
    _bad(m, now=0.0)
    assert m.known(K, now=0.0)
    assert not m.known(K, now=fieldmem.HALF_LIFE_S * 6)


def test_ts_none_is_unstamped():
    m = FieldMemory()
    m.buckets[K] = {"n": 5, "wagered": 200.0, "returned": 50.0, "ts": None}
    assert m.known(K, now=fieldmem.HALF_LIFE_S * 99)


def test_roi_is_bounded_below_by_minus_one():
    m = FieldMemory()
    _bad(m, now=0.0, n=2000)
    assert m.roi(K, now=0.0) > -1.0


def test_roundtrip_preserves_ts(tmp_path):
    p = tmp_path / "f.json"
    m = FieldMemory(p)
    m.note(K, 2.0, 4.0, now=1234.0)
    m.save()
    assert FieldMemory(p).buckets[K]["ts"] == 1234.0


def test_good_bucket_boosts():
    m = FieldMemory()
    for _ in range(200):
        m.note(K, 1.0, 2.0, now=0.0)
    assert m.mult(K, now=0.0) > 1.15
EOF
  echo "  + decay extras appended to $F"
fi

w joefish/tests/test_issue36_boost.py <<'EOF'
"""Issue 36: a known-good bucket tightens pacing and skips the table throttle."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from controls import Controls
from engine import FIELD_BOOST


class _A:
    async def move(self, *a, **k): pass
    async def press(self, *a, **k): pass
    async def release(self, *a, **k): pass
    async def tap(self, *a, **k): pass
    async def click(self, *a, **k): pass


class _R:
    def random(self): return 0.99        # never take the hold branch
    def uniform(self, a, b): return a


class _Book:
    def get(self, k): return {"cadence_hz": 1.0}.get(k, 0)


def _ctl():
    return Controls(_A(), {"still_px": 1}, type("T", (), {"offset": lambda s: (0, 0)})())


def test_boost_constant_is_above_neutral():
    assert 1.0 < FIELD_BOOST < 2.0


@pytest.mark.asyncio
async def test_pace_multiplier_shortens_sleep():
    import time
    ctl = _ctl()
    t0 = time.monotonic()
    await ctl.pace(_Book(), _R(), 2.0)
    fast = time.monotonic() - t0
    t1 = time.monotonic()
    await ctl.pace(_Book(), _R(), 1.0)
    slow = time.monotonic() - t1
    assert fast < slow


@pytest.mark.asyncio
async def test_pace_multiplier_clamps():
    ctl = _ctl()
    await ctl.pace(_Book(), _R(), 99.0)     # clamps to 2.0, must not raise
    await ctl.pace(_Book(), _R(), 0.0)      # clamps to 0.5
EOF

w joefish/tests/test_issue37_overfire.py <<'EOF'
"""Issue 37: reconcile fails closed once, and the spend window is consumed."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from ledger import Ledger


def _led():
    return Ledger("sig", 0.95, {}, 0)


def _track():
    return type("T", (), {"id": 1, "cls": "min", "box": [0, 0, 1, 1], "shots": 0, "field_value": 1})()


def test_overfire_flags_and_counts():
    led = _led()
    led.shot(_track(), 1.0, 0.0)
    ok, reason = led.reconcile(100.0, 90.0)      # spent 10, fired 1
    assert not ok and "OVERFIRE" in reason
    assert led.overfire_events == 1
    assert led.unaccounted_spend == 9.0


def test_window_is_consumed_so_second_read_passes():
    led = _led()
    led.shot(_track(), 1.0, 0.0)
    assert not led.reconcile(100.0, 90.0)[0]
    assert led.reconcile(90.0, 89.9)[0]          # nothing fired since


def test_exact_spend_passes():
    led = _led()
    led.shot(_track(), 2.0, 0.0)
    assert led.reconcile(100.0, 98.0)[0]


def test_probe_counts_as_spend():
    led = _led()
    led.probe(3.0)
    assert led.unreconciled_wager() == 3.0
    assert led.reconcile(100.0, 97.0)[0]
EOF

echo "== daemon property tests =="
w joefish-electron/engine-daemon/tests/test_eval_properties.py <<'EOF'
"""Properties of _eval: bet neutrality, monotonicity, sign."""
from pathlib import Path
import sys
import tempfile

from hypothesis import given, settings
from hypothesis import strategies as st

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from engine.rules_engine import Fish, RulesEngine, Weapon


def _eng():
    # Per-example temp dir instead of the tmp_path fixture: hypothesis does
    # not reset function-scoped fixtures between generated inputs.
    td = tempfile.TemporaryDirectory()
    eng = RulesEngine(log_path=td.name + "/l.jsonl", disabled_path=td.name + "/d.json")
    eng._td = td          # keep alive for the test's duration
    return eng


@settings(max_examples=40, deadline=None)
@given(bet=st.floats(1, 50), odds=st.floats(1.1, 300), mu=st.floats(0.2, 20))
def test_ratio_is_bet_neutral(bet, odds, mu):
    eng = _eng()
    f = Fish(1, "mid", odds, 10, 10)
    f.mu, f.sigma = mu, 0.2
    base = eng._eval(f, 1.0, 100_000, None)[:2]
    r1 = base[0] / base[1]
    e, c, _ = eng._eval(f, bet, 100_000, None)
    assert abs(e / c - r1) < 1e-9


@settings(max_examples=40, deadline=None)
@given(odds=st.floats(1.1, 300), mu=st.floats(0.2, 20))
def test_p_kill_monotone_in_budget(odds, mu):
    eng = _eng()
    f = Fish(1, "mid", odds, 10, 10)
    f.mu, f.sigma = mu, 0.2
    assert f.p_kill(0.0) <= f.p_kill(1.0) <= f.p_kill(50.0)


@settings(max_examples=40, deadline=None)
@given(odds=st.floats(1.1, 300))
def test_cost_always_positive(odds):
    eng = _eng()
    f = Fish(1, "mid", odds, 10, 10)
    _, cost, _ = eng._eval(f, 2.0, 1000, None)
    assert cost > 0


@settings(max_examples=30, deadline=None)
@given(mult=st.floats(1.0, 8.0))
def test_volley_cost_never_below_one(mult):
    eng = _eng()
    assert eng._volley_cost(1, Weapon("w", 0, mult, 1), 1) >= 1
EOF

echo "== gates =="
w SECURITY.md <<'EOF'
# Security

## Reporting

Open a private advisory on GitHub, or email the address in the repo profile.
Please do not open a public issue for a vulnerability.

## Scope that matters

- Synthetic input and IPC: `joefish-electron/app/electron/` (`validation.cjs` is the sanitiser boundary).
- Credentials: `VENICE_API_KEY` lives in `.env`, never in the repo.
- Distribution: installers and `run.exe` are hash-pinned in `joefish-electron/tools/bin/tool-hashes.json`.

## Supported versions

Only `main`. There are no backports.
EOF

w mypy.ini <<'EOF'
[mypy]
python_version = 3.11
warn_unused_ignores = True
warn_redundant_casts = True
ignore_missing_imports = True
# Ramp: money modules first, add files as they come clean.
files = joefish/src/ledger.py, joefish/src/budget.py, joefish/src/exam.py, joefish/src/costcal.py
EOF

w .github/workflows/mutation.yml <<'EOF'
name: mutation
on:
  schedule: [{ cron: "0 5 * * 3" }]
  workflow_dispatch:
permissions: { contents: read }
jobs:
  mutate:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      - run: pip install -r joefish-electron/engine-daemon/requirements.txt mutmut
      - name: mutate rules_engine
        working-directory: joefish-electron/engine-daemon
        run: |
          mutmut run --paths-to-mutate src/engine/rules_engine.py \
                     --tests-dir tests --runner "python -m pytest -x -q" || true
          mutmut results | tail -40
EOF

echo "== verify =="
python3 -m pytest -q joefish/tests/test_issue34_veto_rate.py joefish/tests/test_issue36_boost.py \
  joefish/tests/test_issue37_overfire.py
python3 -m pytest -q joefish-electron/engine-daemon/tests/test_eval_properties.py
