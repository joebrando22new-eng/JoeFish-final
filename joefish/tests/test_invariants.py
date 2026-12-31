"""Issue 18 Tier-1 invariant suite: one strict test per safety/gating invariant."""
from copy import deepcopy
from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from aim import Aimer
from budget import Budget
from ceiling import Ceiling
from config_valid import DEFAULTS, ensure_valid_config, validate_config, with_defaults
from contend import Contention
from detect import Track
from duty import Duty
from engine import Engine
from exam import Exam
from habits import HabitBook
from learn import Model
from ledger import Ledger
from observe import Observer
import panel
from readverify import Read, Verifier
from status_gate import check_status


def _base_cfg():
    cfg = deepcopy(DEFAULTS)
    cfg["ev_floor"] = 0.0  # unless test explicitly lowers/raises EV
    return cfg


def _harness(
    tmp_path,
    cfg=None,
    prof=None,
    bal=200.0,
    start_bal=100.0,
    track_val=40.0,
    hits=(9.5, 9.7, 9.9),
    now=10.0,
    arm=True,
):
    cfg = cfg or _base_cfg()
    prof = prof or {"status": "live", "min_seats": 1, "stake_ladder": [0.10, 0.20]}
    eng = Engine(base_dir=tmp_path)
    eng.observer = Observer((168, 575), 1366, 625)
    eng.ceiling = Ceiling(500.0, 2, 500.0)
    eng.contention = Contention()
    for t_hit in hits:
        eng.contention.note(1, t_hit)
    eng.duty = Duty(cfg["ev_floor"], cfg["min_gap_ms"], cfg["max_per_sec"])

    ex = Exam()
    if arm:
        ex.set_anchor(start_bal, 0.10, profile={"status": "live"})
        ex.on_read(Read(True, start_bal - 0.10, "delta"), now - 0.05, 0.10)
        assert ex.state == "Armed"
    eng.exam = ex
    eng.status["balance"] = bal

    vals = {"mid": (float(track_val), 1, "exact")}
    model = Model(str(tmp_path / "m"))
    book = HabitBook(str(tmp_path / "h.json"))
    budget = Budget(cfg, start_bal, prof)
    aimer = Aimer(cfg, vals, model, eng.observer, budget.wager, (168, 575), 1366, 625, book, [20, 60])
    led = Ledger("dragonfury.club", 0.95, vals, 1, path=str(tmp_path / "ret.jsonl"))
    tracks = [Track(1, "mid", (300, 200, 360, 240), last_seen=now, field_value=track_val, field_provenance="measured")]
    params = {"allow": ["mid"], "priority": {}}
    return eng, cfg, prof, budget, aimer, led, tracks, params


def test_no_shot_without_confirmed_read(tmp_path):
    cfg = _base_cfg()
    cfg["freshness_ms"] = 1000
    eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, cfg=cfg, arm=False)

    # Idle refuses
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "exam", "exam idle")

    # Anchored (even after anchor match) still refuses until delta arrives
    eng.exam.set_anchor(100.0, 0.10)
    eng.exam.on_read(Read(True, 100.0, "anchor"), 9.9, 0.10)
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "exam", "exam anchored awaiting delta")

    # Confirmed delta inside freshness window -> allows firing
    eng.exam.on_read(Read(True, 99.9, "delta"), 9.9, 0.10)
    ok, stage, _, _ = eng.evaluate_fire_gates(tracks, params, 10.2, cfg, prof, budget, aimer, led, 100.0)
    assert ok is True and stage == "ok"

    # Past freshness window -> refuses and drops to Anchored
    tracks[0].last_seen = 11.6
    eng.contention.note(1, 11.4)
    eng.contention.note(1, 11.5)
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 11.6, cfg, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "exam", "stale confirmed read")
    assert eng.exam.state == "Anchored"


def test_no_shot_without_duty(tmp_path):
    cfg = _base_cfg()
    cfg["ev_floor"] = 1000.0  # unattainable with track value 40 -> EV < floor
    eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, cfg=cfg)
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert ok is False and stage == "duty" and reason.startswith("ev ")

    # Min gap enforcement
    cfg["ev_floor"] = 0.0
    eng2, cfg2, prof, budget, aimer, led, tracks, params = _harness(tmp_path, cfg=cfg, now=10.05)
    eng2.duty.note_press(10.0)
    ok, stage, reason, _ = eng2.evaluate_fire_gates(tracks, params, 10.05, cfg2, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "duty", "gap")

    # Max shots/sec enforcement
    cfg2["min_gap_ms"] = 0
    eng3, cfg3, prof, budget, aimer, led, tracks, params = _harness(tmp_path, cfg=cfg2, now=10.5)
    for k in range(cfg3["max_per_sec"]):
        eng3.duty.note_press(10.0 + k * 0.05)
    ok, stage, reason, _ = eng3.evaluate_fire_gates(tracks, params, 10.5, cfg3, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "duty", "rate")


def test_no_shot_under_min_seats(tmp_path):
    prof = {"status": "live", "min_seats": 3, "stake_ladder": [0.10, 0.20]}
    eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, prof=prof)
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "occupancy", "seats 1/3")

    # Add 2 active foreign seats -> 1 + 2 == 3 >= min_seats
    eng.observer._register_anchor(1200, 40, seat="tr")
    tr_id = eng.observer._register_anchor(1200, 560, seat="br")
    eng.observer.active[tr_id - 1] = 10.0
    eng.observer.active[tr_id] = 10.0
    ok, stage, _, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert ok is True and stage == "ok"


def test_no_shot_outside_band(tmp_path):
    for bad_val in (19.0, 61.0):
        eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, track_val=bad_val)
        ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
        assert ok is False and stage == "band" and reason.startswith("outside band")

    for good_val in (20.0, 60.0):
        eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, track_val=good_val)
        ok, stage, _, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
        assert ok is True and stage == "ok"


def test_no_arm_below_min_stake(tmp_path):
    prof = {"status": "live", "min_seats": 1, "stake_ladder": [0.50, 1.00]}
    cfg = _base_cfg()
    b = Budget(cfg, 10.0, prof)
    assert b.can_arm(0.49) == (False, "below minimum stake")
    assert b.wager(0.01) == 0.50

    ex = Exam()
    assert ex.set_anchor(0.49, min_stake=0.50) == (False, "below minimum stake")

    eng, cfg, prof, budget, aimer, led, tracks, params = _harness(
        tmp_path, cfg=cfg, prof=prof, bal=0.49, start_bal=10.0
    )
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 10.0)
    assert (ok, stage, reason) == (False, "budget", "below minimum stake")
    assert eng.exam.state == "Anchored"


def test_no_shot_on_uncontested_or_expired_lifetime(tmp_path):
    eng_u, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, hits=())
    ok, stage, reason, _ = eng_u.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert (ok, stage, reason) == (False, "contention", "uncontested")

    # 2 hits across 2s -> rate = 1/s -> remaining lifetime = 1000ms > 150 + 250 = 400ms
    eng_s, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, hits=(8.0, 10.0))
    ok, stage, reason, _ = eng_s.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert ok is False and stage == "contention" and reason == "lifetime 1000ms > 400ms"


def test_no_live_arm_on_non_live_status(tmp_path):
    ex = Exam()
    for status in ("avoid", "shadow", "unprofiled"):
        prof = {"status": status, "min_seats": 1, "stake_ladder": [0.10]}
        st_ok, st_reason = check_status(prof, allow_unprofiled=True, arm=True)
        assert st_ok is False and st_reason == f"status {status}"

        ex_ok, ex_reason = ex.set_anchor(100.0, 0.10, profile=prof, allow_unprofiled=True)
        assert ex_ok is False and ex_reason == f"status {status}"

        cfg = _base_cfg()
        cfg["allow_unprofiled"] = True
        eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, cfg=cfg, prof=prof)
        ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
        assert (ok, stage, reason) == (False, "status", f"status {status}")


def test_no_shot_above_redemption_ceiling(tmp_path):
    # 1. 24h cap exceeded
    eng, cfg, prof, budget, aimer, led, tracks, params = _harness(
        tmp_path, bal=250.0, start_bal=100.0
    )
    eng.ceiling = Ceiling(per_24h=100.0, slots=2, session_reset=None)
    ok, stage, reason, _ = eng.evaluate_fire_gates(
        tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0, wall_now=1000.0
    )
    assert ok is False and stage == "ceiling" and reason == "ceiling 0.00/100.00"
    assert eng.exam.state == "Anchored"

    # 2. Slots exhausted
    eng2, cfg, prof, budget, aimer, led, tracks, params = _harness(
        tmp_path, bal=110.0, start_bal=100.0
    )
    eng2.ceiling = Ceiling(per_24h=500.0, slots=1, session_reset=None)
    eng2.ceiling.record(10.0, 950.0)
    ok, stage, reason, _ = eng2.evaluate_fire_gates(
        tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0, wall_now=1000.0
    )
    assert (ok, stage, reason) == (False, "ceiling", "slots used")

    # 3. Session reset threshold reached
    eng3, cfg, prof, budget, aimer, led, tracks, params = _harness(
        tmp_path, bal=150.0, start_bal=100.0
    )
    eng3.ceiling = Ceiling(per_24h=500.0, slots=2, session_reset=50.0)
    ok, stage, reason, _ = eng3.evaluate_fire_gates(
        tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0, wall_now=1000.0
    )
    assert (ok, stage, reason) == (False, "ceiling", "session reset")


def test_refusal_always_carries_plain_words_reason(tmp_path):
    r = Verifier([0.10]).read(np.zeros((16, 16, 3), np.uint8), [], 10.0, None, 0.10)
    assert not r.confirmed and r.reason.strip()

    for ok, reason in (
        Duty(1.0, 100, 5).allow(1.0, 0.1),
        Ceiling(10, slots=1).can_redeem(20, 100.0),
        Budget(DEFAULTS, 0.0, {"stake_ladder": [0.10]}).can_arm(0.01),
        Exam().can_fire(1.0, 1000.0),
        check_status({"status": "avoid"}, arm=True),
    ):
        assert ok is False and isinstance(reason, str) and reason.strip()

    eng, cfg, prof, budget, aimer, led, tracks, params = _harness(tmp_path, arm=False)
    ok, stage, reason, _ = eng.evaluate_fire_gates(tracks, params, 10.0, cfg, prof, budget, aimer, led, 100.0)
    assert ok is False and stage.strip() and isinstance(reason, str) and reason.strip()


def test_config_validator_fails_closed(tmp_path, monkeypatch):
    repo_cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert ensure_valid_config(deepcopy(DEFAULTS)) == DEFAULTS
    assert ensure_valid_config(repo_cfg) == repo_cfg

    # Empty dict fails closed on missing keys
    assert validate_config({}) != []
    with pytest.raises(ValueError):
        ensure_valid_config({})

    # Invalid values for all new config keys + core invariants must fail closed
    bad_cases = [
        {"ev_floor": -1},
        {"ev_floor": True},
        {"min_gap_ms": -5},
        {"max_per_sec": 0},
        {"latency_budget_ms": -1},
        {"burst_ms": -1},
        {"freshness_ms": 0},
        {"allow_unprofiled": "yes"},
        {"fps": 0},
        {"adapter": "invalid"},
        {"start_balance": -0.01},
        {"viewport": [0, 768]},
        {"budget": {"floor_frac": 0.9, "ceiling_frac": 0.5}},
    ]
    for patch in bad_cases:
        cand = with_defaults(patch)
        with pytest.raises(ValueError):
            ensure_valid_config(cand)

    # PUT /api/config rejects invalid patch with 400 and never mutates config.yaml on disk
    monkeypatch.setattr(panel, "BASE_DIR", tmp_path)
    orig = (ROOT / "config.yaml").read_text(encoding="utf-8")
    (tmp_path / "config.yaml").write_text(orig, encoding="utf-8")
    client = TestClient(panel.app)
    resp = client.put("/api/config", json={"ev_floor": -2})
    assert resp.status_code == 400
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == orig
