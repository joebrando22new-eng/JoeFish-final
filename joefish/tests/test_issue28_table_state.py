"""Issue 28: table-condition gate (PLAY/THROTTLE/LEAVE) + fire wiring."""
from pathlib import Path

from table_state import TableState

ROOT = Path(__file__).resolve().parent.parent


def _eval(ts, **over):
    kw = dict(
        seats=4,
        others_flashes=0.1,
        fish_count=8,
        boss_count=1,
        own_hit_rate=0.9,
        z=0.0,
        rtp=0.9,
        n=100,
        jackpot_ratio=0.5,
        contested_frac=0.1,
    )
    kw.update(over)
    return ts.evaluate(**kw)


def test_leave_when_seats_below_min():
    d = _eval(TableState(min_seats=2), seats=1)
    assert d.action == "LEAVE" and d.stake_mult == 0.0
    # Default min_seats=1: single-seat tables still play.
    assert _eval(TableState(), seats=1).action == "PLAY"


def test_leave_when_no_fish_and_throttle_when_sparse():
    assert _eval(TableState(), fish_count=0).action == "LEAVE"
    d = _eval(TableState(), fish_count=2)
    assert d.action == "THROTTLE" and any("depleted" in r for r in d.reasons)


def test_leave_when_z_below_leave_floor():
    d = _eval(TableState(), z=-3.5, n=50)
    assert d.action == "LEAVE"


def test_throttle_on_contention():
    d = _eval(TableState(), others_flashes=0.9)
    assert d.action == "THROTTLE" and d.stake_mult == 0.5


def test_throttle_on_cold_streak_and_reset_on_win():
    ts = TableState(cold_shots=3)
    for _ in range(3):
        ts.note_shot(False)
    assert _eval(ts).action == "THROTTLE"
    ts.note_shot(True)
    assert ts.cold_run == 0
    assert _eval(ts).action == "PLAY"


def test_play_when_table_is_healthy():
    d = _eval(TableState())
    assert d.action == "PLAY" and d.stake_mult == 1.0 and d.score > 0


def test_engine_wires_table_gate_pending_skip_and_wager_cap():
    src = (ROOT / "src" / "engine.py").read_text(encoding="utf-8")
    assert "table_state.evaluate" in src
    assert 'self.status["table"] = td.action' in src
    assert "pending_skip" in src
    assert '"pending", "unresolved fish"' in src
    assert '"wager_cap", "per-minute wager cap"' in src
    assert "_stake_mult" in src
