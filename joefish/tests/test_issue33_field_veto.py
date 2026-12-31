"""Issue 33: field-memory veto demotes PLAY on known-bad buckets."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import engine as engine_mod
from fieldmem import FieldMemory, state_key
from table_state import TableDecision


def _td(action="PLAY"):
    return TableDecision(action, 1.0, ("ok",), 0.9)


def test_veto_demotes_play_on_known_bad_bucket():
    out = engine_mod.apply_field_veto(_td(), 0.50)
    assert out.action == "THROTTLE"
    assert out.stake_mult == 0.5
    assert any(str(r).startswith("field roi") for r in out.reasons)


def test_veto_leaves_good_bucket_play():
    td = _td()
    assert engine_mod.apply_field_veto(td, 0.95) is td
    assert engine_mod.apply_field_veto(td, engine_mod.FIELD_VETO) is td


def test_veto_leaves_non_play_alone():
    for action in ("THROTTLE", "LEAVE"):
        td = _td(action)
        assert engine_mod.apply_field_veto(td, 0.0) is td


def test_unknown_bucket_is_neutral_not_vetoed():
    m = FieldMemory()
    k = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")
    assert m.mult(k) == 1.0
    td = _td()
    assert engine_mod.apply_field_veto(td, m.mult(k)) is td


def test_known_bad_bucket_actually_vetoes():
    m = FieldMemory()
    k = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")
    for _ in range(160):
        m.note(k, 1.0, 0.0)          # 160 wagered, nothing returned: ROI -1 shrunk
    assert m.known(k)
    assert m.mult(k) < engine_mod.FIELD_VETO
    assert engine_mod.apply_field_veto(_td(), m.mult(k)).action == "THROTTLE"
