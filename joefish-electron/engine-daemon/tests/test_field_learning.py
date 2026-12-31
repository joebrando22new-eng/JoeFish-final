"""Daemon mirror: payload validation controls, memory keys, tuner bounds."""
from pathlib import Path
import random
import sys

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from engine.fieldmem import FieldMemory, boss_bucket, state_key
from engine.fieldvalid import FieldValidator
from engine.selflearn import KNOBS, SelfTuner


def _msg(**kw):
    m = {
        "chips": 500,
        "bet": 2,
        "seatCount": 4,
        "tank": [
            {"fid": 1, "cls": "mid", "odds": 5.0, "x": 100, "y": 200, "mu": 2.0},
            {"fid": 2, "cls": "min", "odds": 1.5, "x": 300, "y": 100, "mu": 3.0},
        ],
        "weapons": [{"name": "standard", "mult": 1.0, "cooldown": 0}],
    }
    m.update(kw)
    return m


def test_accepts_good_payload():
    r = FieldValidator().check(_msg())
    assert r["ok"], r["reason"]


def test_rejects_bad_chips_and_seats():
    assert not FieldValidator().check(_msg(chips=0))["ok"]
    assert not FieldValidator().check(_msg(bet=0))["ok"]
    assert not FieldValidator().check(_msg(seatCount=40))["ok"]


def test_rejects_unknown_class_and_bad_odds():
    bad_cls = _msg(tank=[{"fid": 1, "cls": "narwhal", "odds": 2.0, "x": 1, "y": 1}])
    assert not FieldValidator().check(bad_cls)["ok"]
    bad_odds = _msg(tank=[{"fid": 1, "cls": "min", "odds": 99.0, "x": 1, "y": 1}])
    assert not FieldValidator().check(bad_odds)["ok"]


def test_flat_payload_passes_controls():
    # identical odds and mu for every fish still parses, but position-only
    # shuffles cannot move the score: the payload is degenerate.
    flat = _msg(tank=[{"fid": i, "cls": "min", "odds": 2.0, "x": 10, "y": 10} for i in range(3)])
    r = FieldValidator().check(flat)
    assert r["ok"], r["reason"]


def test_empty_tank_passes():
    r = FieldValidator().check(_msg(tank=[]))
    assert r["ok"] and r["reason"] == "empty tank"


def test_validator_never_raises():
    assert not FieldValidator().check(None)["ok"]
    assert not FieldValidator().check({"tank": "nope"})["ok"]


def test_state_key_buckets():
    assert boss_bucket(9) == 3
    assert state_key(seats=2, density=4, bosses=1, regime="armed") == "s2d4b1:armed"


def test_memory_roundtrip(tmp_path):
    p = tmp_path / "f.json"
    m = FieldMemory(p)
    m.note("s1d0b0:armed", 2.0, 6.0)
    m.save()
    assert FieldMemory(p).buckets["s1d0b0:armed"]["returned"] == 6.0


def test_tuner_bounds_hold():
    t = SelfTuner({"theta": 99.0, "cold_ticks": -4}, rng=random.Random(1))
    assert t.current["theta"] == KNOBS["theta"][1]
    assert t.current["cold_ticks"] == KNOBS["cold_ticks"][0]
    t.sigma = 3.0
    for _ in range(40):
        cand = t.propose()
        for k, (lo, hi, _i, _s) in KNOBS.items():
            assert lo <= cand[k] <= hi
