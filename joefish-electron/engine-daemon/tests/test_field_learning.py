"""Daemon mirror: payload validation controls, memory keys, tuner bounds."""
from collections import deque
from pathlib import Path
import random
import sys
from types import SimpleNamespace

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from daemon import TUNE_MIN_SHOTS, EngineDaemon
import engine.fieldmem as dm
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


def test_flat_payload_passes_all_controls():
    # Identical odds and mu everywhere still parses, and all three controls
    # hold: halving odds and doubling mu both move the score, position does not.
    flat = _msg(tank=[{"fid": i, "cls": "min", "odds": 2.0, "x": 10, "y": 10} for i in range(3)])
    r = FieldValidator().check(flat)
    assert r["ok"], r["reason"]
    assert r["controls"] == 3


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


def test_thin_window_is_not_scored():
    class _Eng:
        theta = 0.15
    d = SimpleNamespace(engine=_Eng(), tuner=object(), _tune_tick=0, _tune_every=10,
                        _tune_shots=0, _tune_profit=0.0, _applied=[])
    d._apply_tuning = lambda k: d._applied.append(k)
    EngineDaemon._maybe_tune(d, 500, 40)
    assert d._tune_tick == 0          # not scored, still accumulating


def test_thick_window_is_scored():
    class _Eng:
        theta = 0.15
    d = SimpleNamespace(engine=_Eng(), tuner=None, _tune_tick=0, _tune_every=10,
                        _tune_shots=TUNE_MIN_SHOTS, _tune_profit=8.0, _applied=[])
    d._apply_tuning = lambda k: d._applied.append(k)
    d.tuner = SimpleNamespace(
        observe=lambda s: None,
        candidate=None,
        propose=lambda: d._applied.append("proposed"),
    )
    EngineDaemon._maybe_tune(d, 40, 40)
    assert d._tune_tick == 40 and d._tune_shots == 0


def test_odds_bounds_use_odds_space():
    v = FieldValidator()
    # min: hp 1.1-2.6, rtp 0.78 -> odds window ~0.70..10.0
    assert v.check(_msg(tank=[{"fid": 1, "cls": "min", "odds": 2.0, "x": 1, "y": 1}]))["ok"]
    assert not v.check(_msg(tank=[{"fid": 1, "cls": "min", "odds": 0.2, "x": 1, "y": 1}]))["ok"]


def test_bucket_decay_expires_to_neutral():
    m = FieldMemory()
    k = "s1d0b0:armed"
    for _ in range(200):
        m.note(k, 1.0, 0.2, now=1000.0)
    assert m.known(k, now=1000.0)
    assert m.mult(k, now=1000.0) < 0.85
    assert not m.known(k, now=1000.0 + dm.HALF_LIFE_S * 6)
    assert m.mult(k, now=1000.0 + dm.HALF_LIFE_S * 8) == 1.0


def test_losing_bucket_mult_below_veto():
    # Net-ROI shrinkage: a bucket that returns nothing on 160 wagered must read
    # as known-bad (mult < 0.85), not neutral. Gross-ratio math could not.
    m = FieldMemory()
    k = "s1d0b0:armed"
    for _ in range(160):
        m.note(k, 1.0, 0.0)
    assert m.known(k)
    assert m.mult(k) < 0.85


def test_field_state_carries_veto_rate():
    d = SimpleNamespace(
        fieldmem=FieldMemory(), tuner=None,
        _veto_hist=deque([1, 0, 0, 0], maxlen=200), _veto_enforce=True,
    )
    fs = EngineDaemon._field_state(d)
    assert fs["veto"] == 1
    assert fs["vetoRate"] == 0.25
    assert fs["vetoEnforced"] is True


def test_daemon_veto_is_advisory_by_default():
    d = EngineDaemon()
    assert d._veto_enforce is False
    assert len(d._veto_hist) == 0


def test_veto_enforcement_nulls_shot(tmp_path):
    # Advisory by default: a firing tick fires. With vetoFields on and a
    # known-bad bucket, the same tick's shot is nulled and vetoed reports True.
    from agent.detector_sim import SimDetector
    from agent.tick import make_weapons
    from engine.profiles import bet_for

    def make():
        d = EngineDaemon()
        d.state_dir = str(tmp_path)
        d.cmd_reset({})
        return d

    det = SimDetector(seed=3)
    adv = make()
    fire_msg = None
    for tick in range(50):
        tank, _o, _f, _k = det.sample(tick)
        msg = {
            "tick": tick, "chips": det.chips(), "bet": bet_for(det.chips()),
            "seatCount": 6,
            "tank": [{"fid": f.fid, "cls": f.cls, "odds": f.odds, "x": f.x, "y": f.y, "mu": f.mu}
                     for f in tank],
            "weapons": [{"name": w.name, "mult": w.mult, "cooldown": w.cooldown}
                        for w in make_weapons()],
        }
        if adv.cmd_step(msg)["shot"] is not None:
            fire_msg = msg
            break
    assert fire_msg is not None

    enf = make()
    enf.fieldmem.mult = lambda k: 0.5
    r = enf.cmd_step(dict(fire_msg, vetoFields=True))
    assert r["shot"] is None and r["vetoed"] is True
    assert r["fieldState"]["vetoEnforced"] is True


def test_stalled_attribution_ages_out():
    d = SimpleNamespace(_pending_attr=("k", 1, 100, 10), _pending_stall=0)
    for _ in range(30):
        EngineDaemon._attribute(d, 500, 10)
    assert d._pending_attr is not None
    EngineDaemon._attribute(d, 500, 10)
    assert d._pending_attr is None
