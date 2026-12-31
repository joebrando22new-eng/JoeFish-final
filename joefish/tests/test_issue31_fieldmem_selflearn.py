"""Issue 31: field ROI memory, tuner clamping, and probe-free z."""
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fieldmem import FieldMemory, state_key, density_bucket, jackpot_bucket, state_key
from ledger import Ledger
from selflearn import KNOBS, SelfTuner


def test_state_key_is_low_cardinality():
    a = state_key(seats=3, density=5, jackpot_ratio=1.1, regime="play")
    b = state_key(seats=3, density=7, jackpot_ratio=1.2, regime="PLAY")
    assert a == b == "s3d4j0:play"
    assert density_bucket(0) == 0 and density_bucket(99) == 24
    assert jackpot_bucket(float("nan")) == 0 and jackpot_bucket(9.0) == 3


def test_unknown_bucket_is_neutral():
    m = FieldMemory()
    k = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")
    assert not m.known(k)
    assert m.mult(k) == 1.0


def test_winning_bucket_raises_multiplier():
    m = FieldMemory()
    k = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")
    for _ in range(200):
        m.note(k, 1.0, 2.0)
    assert m.known(k)
    assert m.mult(k) > 1.0
    assert m.mult(k, hi=1.2) <= 1.2


def test_memory_roundtrip(tmp_path):
    p = tmp_path / "f.json"
    m = FieldMemory(p)
    k = state_key(seats=1, density=0, jackpot_ratio=1.0, regime="play")
    m.note(k, 2.0, 4.0)
    m.save()
    again = FieldMemory(p)
    assert again.buckets[k]["n"] == 1
    assert again.buckets[k]["returned"] == 4.0


def test_zero_wager_ignored():
    m = FieldMemory()
    assert m.note("k", 0.0, 1.0) is None
    assert m.buckets == {}


def test_tuner_starts_clamped():
    t = SelfTuner({"ev_floor": 99.0, "max_per_sec": 0, "still_px": -5})
    assert t.current["ev_floor"] == KNOBS["ev_floor"][1]
    assert t.current["max_per_sec"] == KNOBS["max_per_sec"][0]
    assert t.current["still_px"] == 0.0


def test_tuner_rejects_worse_and_keeps_better():
    t = SelfTuner(rng=random.Random(7))
    assert t.observe(0.5) is None            # baseline
    t.propose()
    assert t.observe(0.4) is None            # worse -> reverted, no knobs returned
    t.propose()
    applied = t.observe(9.9)                 # better -> knobs returned
    assert applied is not None
    assert set(applied) == set(KNOBS)


def test_tuner_candidates_stay_in_range():
    t = SelfTuner(rng=random.Random(3))
    t.sigma = 3.0
    for _ in range(60):
        cand = t.propose()
        for k, (lo, hi, is_int, _s) in KNOBS.items():
            assert lo <= cand[k] <= hi
            if is_int:
                assert isinstance(cand[k], int)


def test_z_ignores_probes():
    led = Ledger("sig", 0.95, {}, 0)
    for _ in range(4):
        led.probe(1.0)
    assert led.n == 4
    assert led._modelled_n() == 0
    assert led.z() == 0.0
