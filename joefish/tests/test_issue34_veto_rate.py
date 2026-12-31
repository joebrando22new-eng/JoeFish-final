"""Issue 34: windowed veto rate, session trace, and bucket decay."""
from collections import deque
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import fieldmem
from engine import push_trace, veto_rate
from fieldmem import FieldMemory, state_key

K = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")


def _bad(m, now=0.0, n=200):
    for _ in range(n):
        m.note(K, 1.0, 0.2, now=now)


def test_empty_is_zero():
    assert veto_rate(deque(maxlen=200)) == 0.0


def test_all_suppressed_is_one():
    assert veto_rate(deque([1] * 50, maxlen=200)) == 1.0


def test_mixed_is_exact():
    assert veto_rate(deque([1, 0, 1, 0])) == 0.5


def test_window_caps():
    h = deque(maxlen=200)
    for i in range(400):
        h.append(1 if i >= 200 else 0)
    assert len(h) == 200
    assert veto_rate(h) == 1.0


def test_denominator_counts_non_vetoed_ticks():
    # Three ordinary ticks and one veto is 25%, not 100%.
    assert veto_rate(deque([0, 0, 0, 1])) == 0.25


def test_trace_appends_and_caps():
    tr = []
    for i in range(700):
        push_trace(tr, i, i / 700)
    assert len(tr) == 600
    assert tr[-1][0] == 699.0


def test_trace_rounds():
    tr = []
    push_trace(tr, 12.3456, 0.12345)
    assert tr[0] == (12.3, 0.123)


def test_fresh_bad_bucket_vetoes():
    m = FieldMemory()
    _bad(m, now=1000.0)
    assert m.known(K, now=1000.0)
    assert m.mult(K, now=1000.0) < 0.85


def test_bucket_expires():
    m = FieldMemory()
    _bad(m, now=0.0)
    assert m.known(K, now=0.0)
    assert not m.known(K, now=fieldmem.HALF_LIFE_S * 6)      # 200 / 64 < MIN_WAGER


def test_mult_returns_to_neutral_with_age():
    m = FieldMemory()
    _bad(m, now=0.0)
    assert m.mult(K, now=0.0) < 0.85
    assert m.mult(K, now=fieldmem.HALF_LIFE_S * 8) == 1.0     # expired -> neutral


def test_roi_drifts_to_prior():
    # Net-ROI semantics: fresh ROI is negative and age drifts it toward 0.
    # (Under the old gross math this asserted values near 1.0 instead.)
    m = FieldMemory()
    _bad(m, now=0.0)
    assert m.roi(K, now=0.0) < -0.3
    assert abs(m.roi(K, now=fieldmem.HALF_LIFE_S * 20)) < 0.05


def test_note_restamps():
    m = FieldMemory()
    _bad(m, now=0.0, n=130)
    assert not m.known(K, now=fieldmem.HALF_LIFE_S * 4)
    m.note(K, 1.0, 2.0, now=fieldmem.HALF_LIFE_S * 4)
    assert m.known(K, now=fieldmem.HALF_LIFE_S * 4)


def test_legacy_bucket_without_ts_ageing(tmp_path):
    # Buckets saved before decay existed load with ts = load time, then age
    # normally from there. (Rebased on the stamp: epoch-relative `now` values
    # would clamp age to 0 against a real time.time() stamp.)
    p = tmp_path / "f.json"
    p.write_text('{"' + K + '": {"n": 500, "wagered": 500.0, "returned": 100.0}}', encoding="utf-8")
    m = FieldMemory(p)
    ts0 = m.buckets[K]["ts"]
    assert ts0 > 0
    assert m.known(K, now=ts0)
    assert not m.known(K, now=ts0 + fieldmem.HALF_LIFE_S * 6)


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


def test_rec_defaults_ts_to_now():
    # A bucket created in memory must not read as epoch-0 (fully decayed).
    import time
    m = FieldMemory()
    rec = m._rec(K)
    assert rec["ts"] > 0 and abs(rec["ts"] - time.time()) < 5


def test_good_bucket_boosts():
    m = FieldMemory()
    for _ in range(200):
        m.note(K, 1.0, 2.0, now=0.0)
    assert m.mult(K, now=0.0) > 1.15
